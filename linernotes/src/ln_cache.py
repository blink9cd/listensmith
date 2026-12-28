"""linernotes' SQLite cache: artist, cover, album, and song lookups plus retry clocks.

Rebuildable record of lookups: per artist/album/song (`sure`, `review`, `no_match`,
`failed`), per cover (`held`, `review`, `failed`), plus the listen-store cursor. Failed
rows double their retry wait from a day up to a week; held rows wait for an override.
Older schemas migrate in one transaction (`ln_cache_keys`).

Entry point assumptions: imported only; folder and file are made owner-only before SQLite
creates its sidecars.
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

import ln_cache_keys
import ln_libs  # noqa: F401 - keeps the import order uniform across modules
import store_config
from ln_types import Verdict

#: Schema history: 2-5 key normalization; 6 albums/songs; 7 candidates; 8 cover provider/url.
SCHEMA_VERSION: Final = 8
RETRY_FIRST_S: Final = 86_400
RETRY_CAP_S: Final = 7 * 86_400
BUSY_TIMEOUT_MS: Final = 30_000
MS_PER_SECOND: Final = 1000
CURSOR_NAME: Final = "store_listen_id"
#: Watch-loop pass timestamps and failure type name (never message) read by `status`.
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
  catalog_provider TEXT, artwork_url TEXT,
  state TEXT NOT NULL CHECK (state IN ('held','review','failed')),
  file TEXT, source_url TEXT, reason TEXT,
  fetched_at INTEGER NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, retry_at INTEGER);
CREATE TABLE IF NOT EXISTS cursor(name TEXT PRIMARY KEY, value INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS albums(
  key TEXT PRIMARY KEY, artist TEXT NOT NULL, album TEXT NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('sure','review','no_match','failed')),
  mbid TEXT, artist_mbid TEXT, wikidata TEXT, year INTEGER, summary TEXT, page_url TEXT,
  tracks TEXT, recordings TEXT, candidates TEXT, reason TEXT,
  fetched_at INTEGER NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, retry_at INTEGER);
CREATE TABLE IF NOT EXISTS songs(
  key TEXT PRIMARY KEY, artist TEXT NOT NULL, title TEXT NOT NULL, album TEXT,
  state TEXT NOT NULL CHECK (state IN ('sure','review','no_match','failed')),
  mbid TEXT, artist_mbid TEXT, work TEXT, wikidata TEXT, writers TEXT, producers TEXT,
  featuring TEXT, summary TEXT, page_url TEXT, candidates TEXT, reason TEXT,
  fetched_at INTEGER NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, retry_at INTEGER);
"""

#: Every failed row past its retry time, both tables, the longest-waiting first, with what a
#: retry needs and what `status` reports (the reason and when it was recorded).
DUE_FAILURES: Final = (
    "SELECT * FROM (SELECT 'artist' AS kind, key, name, NULL AS album, NULL AS catalog_id, "
    "NULL AS catalog_provider, NULL AS artwork_url, retry_at, reason, fetched_at "
    "FROM artists WHERE state='failed' AND (retry_at IS NULL OR retry_at <= :now) "
    "UNION ALL SELECT 'cover', key, artist, album, catalog_id, catalog_provider, "
    "artwork_url, retry_at, reason, fetched_at "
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
    "artist", "album", "catalog_id", "catalog_provider", "artwork_url",
    "file", "source_url", "reason", "attempts", "retry_at",
)  # fmt: skip


class CacheError(RuntimeError):
    """The cache file cannot be used by this version."""


@dataclass(frozen=True)
class DueFailure:
    """A failed artist, cover, album or song whose retry time has come, and its names."""

    kind: str  # "artist", "cover", "album" or "song"
    key: str
    name: str | None  # the artist's name, or the cover's, album's or song's artist
    album: str | None  # covers, albums and songs
    catalog_id: str | None  # covers only
    title: str | None = None  # songs only
    catalog_provider: str | None = None  # covers only
    artwork_url: str | None = None  # covers only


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
    conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    mode = conn.execute("PRAGMA journal_mode").fetchone()
    if mode is None or str(mode[0]).lower() != "wal":
        conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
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


def _add_column_if_missing(conn: sqlite3.Connection, table: str, column: str) -> None:
    """Add `column TEXT` to `table` when an older schema created it without one."""
    cols = {str(r[1]) for r in conn.execute(f"PRAGMA table_info({table})")}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT")


def _upgrade(conn: sqlite3.Connection) -> None:
    """Bring an older cache up to `SCHEMA_VERSION`, atomically."""
    with transaction(conn):
        ln_cache_keys.upgrade_keys(conn)
        for table, column in (
            ("albums", "candidates"), ("songs", "candidates"),
            ("covers", "catalog_provider"), ("covers", "artwork_url"),
        ):  # fmt: skip
            _add_column_if_missing(conn, table, column)
        set_meta(conn, "schema_version", str(SCHEMA_VERSION))


def _stored_version(conn: sqlite3.Connection) -> str | None:
    """Stored `schema_version` when `meta` already exists, else None (read-only)."""
    has_meta = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'"
    ).fetchone()
    if has_meta is None:
        return None
    row = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
    return None if row is None else str(row["value"])


def open_cache(path: Path) -> sqlite3.Connection:
    """The cache at `path`, created with its schema; a newer schema is a CacheError."""
    conn = _connect(path)
    try:
        stored = _stored_version(conn)
        if stored is not None and _check_version(stored) == SCHEMA_VERSION:
            return conn
        for statement in _SCHEMA.split(";"):
            if statement.strip():
                conn.execute(statement)
        if stored is None:
            conn.execute(
                "INSERT INTO meta(key, value) VALUES('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )
        else:
            _upgrade(conn)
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


def row_due(row: sqlite3.Row | None, now: int, *, retry_failed: bool) -> bool:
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
    return row_due(artist_row(conn, key), now, retry_failed=retry_failed)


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
    return row_due(cover_row(conn, key), now, retry_failed=retry_failed)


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


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    """Whether `conn` holds the table `name`."""
    found = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return found is not None


def review_rows(
    conn: sqlite3.Connection,
) -> tuple[list[sqlite3.Row], list[sqlite3.Row], list[sqlite3.Row], list[sqlite3.Row]]:
    """The artists, covers, albums and songs waiting for the listener's ruling."""
    artists = conn.execute(
        "SELECT * FROM artists WHERE state='review' ORDER BY key"
    ).fetchall()
    covers = conn.execute(
        "SELECT * FROM covers WHERE state='review' ORDER BY key"
    ).fetchall()
    albums = (
        conn.execute(
            "SELECT * FROM albums WHERE state='review' ORDER BY key"
        ).fetchall()
        if _has_table(conn, "albums")
        else []
    )
    songs = (
        conn.execute("SELECT * FROM songs WHERE state='review' ORDER BY key").fetchall()
        if _has_table(conn, "songs")
        else []
    )
    return list(artists), list(covers), list(albums), list(songs)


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
            row["kind"],
            row["key"],
            row["name"],
            row["album"],
            row["catalog_id"],
            catalog_provider=row["catalog_provider"],
            artwork_url=row["artwork_url"],
        )  # fmt: skip
        for row in conn.execute(DUE_FAILURES, {"now": now})
    ]
