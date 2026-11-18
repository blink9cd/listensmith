"""linernotes' SQLite cache: what was found per artist and per cover, and when to ask again.

The cache is a record of lookups, not a source of truth: deleting it costs only the time
to fetch again. Per artist it holds a state (`sure`, `review`, `no_match` or `failed`) with
the facts found; per cover the same with `held`, `review` or `failed`; and one cursor that
remembers how far into the store the last run read. A failed row carries a retry time that
doubles from a day to a cap of a week; a `sure`, `review` or `no_match` row is held and never
asked again until an override clears it.

Schemas 2 to 5 changed the artist and album keys (`ln_names`); opening an older cache
moves each row to the key its stored names now give, in one transaction, and drops a row
whose names are missing, whose new key another row already holds, or that names a photo or
cover file (named after the old key, which another name may now fetch under), so that one
is fetched again. The dropped row's file stays on disk, named by no row: the cache never
deletes a file. A row whose key does not change keeps everything. The move reads the live
key of each stored name, so one pass serves a cache of any older schema.

Entry point assumptions: imported only. The caller names the database file; the folder is
made owner-only and the file owner-only, with `store_config`'s modes, before SQLite creates
its sidecars.
"""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import ln_libs  # noqa: F401 - keeps the import order uniform across modules
import ln_names
import store_config
from ln_types import Verdict

#: 2: the artist and album keys keep every script's letters and the qualifiers.
#: 3: they delete variation selectors, so an emoji drawn two ways is one name.
#: 4: they compose again what casefold splits off a letter, so a key keys to itself.
#: 5: a name the folds erase ("\u02bc" alone) keys by its own text, no longer as "".
SCHEMA_VERSION: Final = 5
RETRY_FIRST_S: Final = 86_400
RETRY_CAP_S: Final = 7 * 86_400
BUSY_TIMEOUT_MS: Final = 10_000
MS_PER_SECOND: Final = 1000
#: The cursor row that remembers how far into the store the last run read.
CURSOR_NAME: Final = "store_listen_id"
#: The `meta` keys the watch loop writes and `status` reads: the epoch seconds of the
#: last good pass, and of the last failed one with its exception's type name (never its
#: message, which may hold a path).
PASS_OK_AT: Final = "last_pass_ok_at"
PASS_FAILED_AT: Final = "last_pass_failed_at"
PASS_FAILED_REASON: Final = "last_pass_failed_reason"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS artists(
  key TEXT PRIMARY KEY, name TEXT NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('sure','review','no_match','failed')),
  mbid TEXT, wikidata TEXT, summary TEXT, page_url TEXT,
  photo_file TEXT, photo_license TEXT, photo_author TEXT, photo_source TEXT,
  photo_nonfree INTEGER, reason TEXT,
  fetched_at INTEGER NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, retry_at INTEGER);
CREATE TABLE IF NOT EXISTS candidates(
  artist_key TEXT NOT NULL REFERENCES artists(key) ON DELETE CASCADE,
  mbid TEXT NOT NULL, name TEXT NOT NULL, disambiguation TEXT NOT NULL,
  matched_albums TEXT NOT NULL,
  PRIMARY KEY (artist_key, mbid));
CREATE TABLE IF NOT EXISTS covers(
  key TEXT PRIMARY KEY, artist TEXT, album TEXT, catalog_id TEXT,
  state TEXT NOT NULL CHECK (state IN ('held','review','failed')),
  file TEXT, source_url TEXT, reason TEXT,
  fetched_at INTEGER NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, retry_at INTEGER);
CREATE TABLE IF NOT EXISTS cursor(name TEXT PRIMARY KEY, value INTEGER NOT NULL);
"""

#: Every failed row past its retry time, both tables, the longest-waiting first, with what a
#: retry needs and what `status` reports (the reason and when it was recorded).
DUE_FAILURES: Final = (
    "SELECT * FROM (SELECT 'artist' AS kind, key, name, NULL AS album, NULL AS catalog_id, "
    "retry_at, reason, fetched_at "
    "FROM artists WHERE state='failed' AND (retry_at IS NULL OR retry_at <= :now) "
    "UNION ALL SELECT 'cover', key, artist, album, catalog_id, retry_at, reason, fetched_at "
    "FROM covers WHERE state='failed' AND (retry_at IS NULL OR retry_at <= :now)) "
    "ORDER BY coalesce(retry_at, 0), kind, key"
)

#: The columns `put_artist` / `put_cover` accept as keyword fields: the names above, so a
#: typo cannot reach SQL.
_ARTIST_FIELDS: Final = (
    "mbid", "wikidata", "summary", "page_url", "photo_file", "photo_license",
    "photo_author", "photo_source", "photo_nonfree", "reason", "attempts", "retry_at",
)  # fmt: skip
_COVER_FIELDS: Final = (
    "artist", "album", "catalog_id", "file", "source_url", "reason", "attempts", "retry_at",
)  # fmt: skip


class CacheError(RuntimeError):
    """The cache file cannot be used by this version."""


@dataclass(frozen=True)
class DueFailure:
    """A failed artist or cover whose retry time has come, with what a retry needs."""

    kind: str  # "artist" or "cover"
    key: str
    name: str | None  # the artist's name, or the cover's artist
    album: str | None  # covers only
    catalog_id: str | None  # covers only


@dataclass(frozen=True)
class CandidateRow:
    """One kept candidate of an artist waiting for review."""

    mbid: str
    name: str
    disambiguation: str
    matched_albums: tuple[str, ...]


def retry_at(now: int, attempts: int) -> int:
    """When a request that has failed `attempts` times may be tried again."""
    return now + min(RETRY_FIRST_S * 2 ** (attempts - 1), RETRY_CAP_S)


def _connect(path: Path) -> sqlite3.Connection:
    """Open `path` with WAL, foreign keys and a busy timeout; owner-only from the start."""
    store_config.make_private_folder(path.parent)
    os.close(os.open(path, os.O_CREAT | os.O_RDWR, store_config.FILE_MODE))
    # os.open's mode is cut by the umask and ignored for a file already there.
    path.chmod(store_config.FILE_MODE)
    conn = sqlite3.connect(
        path, timeout=BUSY_TIMEOUT_MS / MS_PER_SECOND, isolation_level=None
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[None]:
    """One atomic unit: committed on success, rolled back on any exception.

    Outside a transaction it opens an immediate one. Inside the caller's own it opens a
    savepoint instead, so a helper such as `put_candidates` is atomic alone and joins
    its caller's unit when there is one.
    """
    nested = conn.in_transaction
    conn.execute("SAVEPOINT ln_unit" if nested else "BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK TO ln_unit" if nested else "ROLLBACK")
        if nested:
            conn.execute("RELEASE ln_unit")
        raise
    conn.execute("RELEASE ln_unit" if nested else "COMMIT")


def _check_version(stored: str) -> int:
    """The stored schema version; CacheError when not an integer, or newer than this one."""
    try:
        version = int(stored)
    except ValueError:
        raise CacheError("the cache's schema version is not a version number") from None
    if version > SCHEMA_VERSION:
        raise CacheError(
            f"cache schema {version} is newer than this listensmith ({SCHEMA_VERSION})"
        )
    return version


#: The column of each upgraded table that names a file made from the row's key.
_FILE_COLUMNS: Final = {"artists": "photo_file", "covers": "file"}


def _move_row(conn: sqlite3.Connection, table: str, old: str, new: str | None) -> None:
    """Move the `table` row keyed `old` to `new`; drop it when it cannot move cleanly.

    A row is dropped, to be fetched again, when `new` is None or taken, or when the row
    names a file: that file is named after `old`, which a later fetch for another name
    may reuse and overwrite, so the moved row would end up showing another's file.
    """
    # `table` is "artists" or "covers", never text from outside, so it is safe in the SQL.
    held = f"SELECT 1 FROM {table} WHERE key=?"  # noqa: S608 - a code constant
    column = _FILE_COLUMNS[table]
    has_file = f"SELECT 1 FROM {table} WHERE key=? AND {column} IS NOT NULL"  # noqa: S608 - as above
    if (
        new is None
        or conn.execute(held, (new,)).fetchone() is not None
        or conn.execute(has_file, (old,)).fetchone() is not None
    ):
        conn.execute(f"DELETE FROM {table} WHERE key=?", (old,))  # noqa: S608 - as above
        return
    conn.execute(f"UPDATE {table} SET key=? WHERE key=?", (new, old))  # noqa: S608 - as above
    if table == "artists":
        conn.execute(
            "UPDATE candidates SET artist_key=? WHERE artist_key=?", (new, old)
        )


def _cover_key_now(row: sqlite3.Row) -> str | None:
    """The key an album cover's stored names give now; None when a name is missing."""
    if not (row["artist"] and row["album"]):
        return None
    return ln_names.album_cover_key(str(row["artist"]), str(row["album"]))


def _upgrade_keys(conn: sqlite3.Connection) -> None:
    """Move every artist and album-cover row to its current key; see the module."""
    # The candidates follow their artist inside the transaction, so the foreign key is
    # checked at the commit, once both sides have moved.
    conn.execute("PRAGMA defer_foreign_keys=ON")
    for row in conn.execute("SELECT key, name FROM artists").fetchall():
        new = ln_names.artist_key(str(row["name"]))
        if new != row["key"]:
            _move_row(conn, "artists", str(row["key"]), new or None)
    albums = "SELECT key, artist, album FROM covers WHERE key LIKE 'album-%'"
    for row in conn.execute(albums).fetchall():
        new_key = _cover_key_now(row)
        if new_key != row["key"]:
            _move_row(conn, "covers", str(row["key"]), new_key)


def _upgrade(conn: sqlite3.Connection, version: int) -> None:
    """Bring a cache at schema `version` up to `SCHEMA_VERSION`, atomically."""
    if version >= SCHEMA_VERSION:
        return
    with transaction(conn):
        _upgrade_keys(conn)
        set_meta(conn, "schema_version", str(SCHEMA_VERSION))


def open_cache(path: Path) -> sqlite3.Connection:
    """The cache at `path`, created with its schema; a newer schema is a CacheError."""
    conn = _connect(path)
    try:
        for statement in _SCHEMA.split(";"):
            if statement.strip():
                conn.execute(statement)
        row = conn.execute(
            "SELECT value FROM meta WHERE key='schema_version'"
        ).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO meta(key, value) VALUES('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )
        else:
            _upgrade(conn, _check_version(str(row["value"])))
    except BaseException:
        conn.close()
        raise
    return conn


def _checked(fields: dict[str, object], allowed: Sequence[str]) -> None:
    """ValueError for the first field name that is not a column."""
    for name in fields:
        if name not in allowed:
            raise ValueError(f"unknown cache field {name!r}")


def _upsert(
    conn: sqlite3.Connection, table: str, values: dict[str, object], key_column: str
) -> None:
    """Insert or fully replace the row keyed by `key_column`, keeping dependent rows."""
    columns = ", ".join(values)
    marks = ", ".join("?" for _ in values)
    updates = ", ".join(f"{c}=excluded.{c}" for c in values if c != key_column)
    conn.execute(
        f"INSERT INTO {table}({columns}) VALUES({marks}) "  # noqa: S608 - names are code constants
        f"ON CONFLICT({key_column}) DO UPDATE SET {updates}",
        tuple(values.values()),
    )


def artist_row(conn: sqlite3.Connection, key: str) -> sqlite3.Row | None:
    """The artist cached under `key`, or None."""
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM artists WHERE key=?", (key,)
    ).fetchone()
    return row


def put_artist(
    conn: sqlite3.Connection,
    *,
    key: str,
    name: str,
    state: str,
    now: int,
    **fields: object,
) -> None:
    """Store the artist, replacing the row; a field not given is cleared."""
    _checked(fields, _ARTIST_FIELDS)
    values: dict[str, object] = dict.fromkeys(_ARTIST_FIELDS)
    values.update({"attempts": 0, **fields})
    values.update(key=key, name=name, state=state, fetched_at=now)
    _upsert(conn, "artists", values, "key")


def put_candidates(
    conn: sqlite3.Connection, key: str, verdicts: Sequence[Verdict]
) -> None:
    """Replace the review list of the artist `key` with `verdicts`."""
    with transaction(conn):
        conn.execute("DELETE FROM candidates WHERE artist_key=?", (key,))
        conn.executemany(
            "INSERT INTO candidates(artist_key, mbid, name, disambiguation, matched_albums) "
            "VALUES(?, ?, ?, ?, ?)",
            [
                (
                    key,
                    v.candidate.mbid,
                    v.candidate.name,
                    v.candidate.disambiguation,
                    json.dumps(list(v.matched_albums)),
                )
                for v in verdicts
            ],
        )


def mark_artist_failed(
    conn: sqlite3.Connection, *, key: str, name: str, reason: str, now: int
) -> None:
    """Record a failed lookup: one more attempt, and the time it may be tried again."""
    row = artist_row(conn, key)
    attempts = (0 if row is None else int(row["attempts"])) + 1
    put_artist(
        conn, key=key, name=name, state="failed", now=now,
        reason=reason, attempts=attempts, retry_at=retry_at(now, attempts),
    )  # fmt: skip


def _due(row: sqlite3.Row | None, now: int, *, retry_failed: bool) -> bool:
    """Absent is due; failed is due when forced or its retry time has come; else held."""
    if row is None:
        return True
    if row["state"] != "failed":
        return False
    # A failed row with no retry time (written by hand or by a future version) is due.
    return retry_failed or row["retry_at"] is None or int(row["retry_at"]) <= now


def artist_due(
    conn: sqlite3.Connection, key: str, now: int, *, retry_failed: bool
) -> bool:
    """Whether the artist `key` should be looked up in this run."""
    return _due(artist_row(conn, key), now, retry_failed=retry_failed)


def clear_artist(conn: sqlite3.Connection, key: str) -> None:
    """Forget the artist and its candidates, as an override's reset."""
    conn.execute("DELETE FROM artists WHERE key=?", (key,))


def cover_row(conn: sqlite3.Connection, key: str) -> sqlite3.Row | None:
    """The cover cached under `key`, or None."""
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM covers WHERE key=?", (key,)
    ).fetchone()
    return row


def put_cover(
    conn: sqlite3.Connection, *, key: str, state: str, now: int, **fields: object
) -> None:
    """Store the cover, replacing the row; a field not given is cleared."""
    _checked(fields, _COVER_FIELDS)
    values: dict[str, object] = dict.fromkeys(_COVER_FIELDS)
    values.update({"attempts": 0, **fields})
    values.update(key=key, state=state, fetched_at=now)
    _upsert(conn, "covers", values, "key")


def mark_cover_failed(
    conn: sqlite3.Connection, *, key: str, reason: str, now: int, **fields: object
) -> None:
    """Record a failed cover: one more attempt and a retry time; `fields` keep the identity."""
    row = cover_row(conn, key)
    attempts = (0 if row is None else int(row["attempts"])) + 1
    put_cover(
        conn, key=key, state="failed", now=now,
        reason=reason, attempts=attempts, retry_at=retry_at(now, attempts), **fields,
    )  # fmt: skip


def clear_cover(conn: sqlite3.Connection, key: str) -> None:
    """Forget the cover, as an override's reset."""
    conn.execute("DELETE FROM covers WHERE key=?", (key,))


def cover_due(
    conn: sqlite3.Connection, key: str, now: int, *, retry_failed: bool
) -> bool:
    """Whether the cover `key` should be looked up in this run."""
    return _due(cover_row(conn, key), now, retry_failed=retry_failed)


def get_cursor(conn: sqlite3.Connection) -> int:
    """How far into the store the last run read; 0 when unset."""
    row = conn.execute(
        "SELECT value FROM cursor WHERE name=?", (CURSOR_NAME,)
    ).fetchone()
    return 0 if row is None else int(row["value"])


def set_cursor(conn: sqlite3.Connection, value: int) -> None:
    """Remember `value` as how far into the store this run read."""
    conn.execute(
        "INSERT INTO cursor(name, value) VALUES(?, ?) "
        "ON CONFLICT(name) DO UPDATE SET value=excluded.value",
        (CURSOR_NAME, value),
    )


def review_rows(
    conn: sqlite3.Connection,
) -> tuple[list[sqlite3.Row], list[sqlite3.Row]]:
    """The artists and the covers waiting for the listener's ruling."""
    artists = conn.execute(
        "SELECT * FROM artists WHERE state='review' ORDER BY key"
    ).fetchall()
    covers = conn.execute(
        "SELECT * FROM covers WHERE state='review' ORDER BY key"
    ).fetchall()
    return list(artists), list(covers)


def _albums(text: str) -> tuple[str, ...]:
    """The matched albums stored as a JSON list; a damaged entry is no albums."""
    try:
        value = json.loads(text)
    except ValueError:
        return ()
    if not isinstance(value, list):
        return ()
    return tuple(item for item in value if isinstance(item, str))


def candidate_rows(conn: sqlite3.Connection, key: str) -> list[CandidateRow]:
    """The candidates kept for the artist `key`, in MBID order."""
    rows = conn.execute(
        "SELECT mbid, name, disambiguation, matched_albums FROM candidates "
        "WHERE artist_key=? ORDER BY mbid",
        (key,),
    ).fetchall()
    return [
        CandidateRow(
            row["mbid"],
            row["name"],
            row["disambiguation"],
            _albums(row["matched_albums"]),
        )
        for row in rows
    ]


def get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    """The `meta` value under `key`, or None."""
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return None if row is None else str(row["value"])


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    """Store `value` under `key` in `meta`."""
    conn.execute(
        "INSERT INTO meta(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )


def delete_meta(conn: sqlite3.Connection, key: str) -> None:
    """Remove `key` from `meta`; an absent key is fine."""
    conn.execute("DELETE FROM meta WHERE key=?", (key,))


def due_failures(conn: sqlite3.Connection, now: int) -> list[DueFailure]:
    """Every failed artist and cover whose retry time has come, the longest-waiting first."""
    return [
        DueFailure(
            row["kind"], row["key"], row["name"], row["album"], row["catalog_id"]
        )
        for row in conn.execute(DUE_FAILURES, {"now": now})
    ]
