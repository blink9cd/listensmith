"""The cache's albums table: one album's notes per row, its state and when to ask again.

An album row is keyed as the album's cover is (`ln_names.album_cover_key`), carries both
names so the key upgrade can move it (`ln_cache_keys`), and holds a state: `sure` with the
release group's MBID, its year, the track titles of one release (a JSON list, and beside it
the same tracks with their recording MBIDs, which song notes match a title against) and the
English Wikipedia summary and page; `review` when more than one release group matched;
`no_match` when none did; or `failed`, with a retry time on `ln_cache`'s clock (a day,
doubling to a week). It also records the artist MBID it was looked up under, so a held
album whose artist's identity changed is looked up again (`ln_album`).

The table arrived with cache schema 6. A cache only ever read since (`status`, the relay)
may still be at schema 5, with no albums table, because only a writer upgrades: every read
here answers as if nothing were held when the table is absent.

Entry point assumptions: imported only; the caller owns the connection, opened by
`ln_cache.open_cache` for writing or `ln_store_read.open_readonly` for reading.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from typing import Final

import ln_cache
import ln_libs  # noqa: F401 - keeps the import order uniform across modules
from ln_names import artist_key
from ln_types import ReleaseTrack

#: The columns `put_album` accepts as keyword fields, so a typo cannot reach SQL.
_ALBUM_FIELDS: Final = (
    "mbid", "artist_mbid", "wikidata", "year", "summary", "page_url", "tracks",
    "recordings", "candidates", "reason", "attempts", "retry_at",
)  # fmt: skip

#: The tables holding notes keyed by an artist's name, the only ones `clear_artist_rows`
#: names in SQL.
_NOTES_TABLES: Final = frozenset({"albums", "songs"})
#: A stored recording is a [title, MBID] pair.
_PAIR: Final = 2

#: Every failed album past its retry time, the longest-waiting first, in the columns of
#: `ln_cache.DUE_FAILURES`, so `status` reads both alike.
DUE_ALBUM_FAILURES: Final = (
    "SELECT 'album' AS kind, key, artist AS name, album, NULL AS catalog_id, "
    "retry_at, reason, fetched_at "
    "FROM albums WHERE state='failed' AND (retry_at IS NULL OR retry_at <= :now) "
    "ORDER BY coalesce(retry_at, 0), key"
)


def has_table(conn: sqlite3.Connection, name: str) -> bool:
    """Whether the cache holds the table `name`."""
    found = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return found is not None


def has_albums(conn: sqlite3.Connection) -> bool:
    """Whether the cache holds the albums table (schema 6 or later)."""
    return has_table(conn, "albums")


def replace_row(
    conn: sqlite3.Connection,
    table: str,
    allowed: Sequence[str],
    names: dict[str, object],
    fields: dict[str, object],
) -> None:
    """Store a notes row in `table`, replacing it; a field not in `fields` is cleared.

    `names` holds the key, the names, the state and the time; `fields` only `allowed`
    columns, so a typo cannot reach SQL. No row depends on a notes row, so a replace is
    the whole upsert.
    """
    for name in fields:
        if name not in allowed:
            raise ValueError(f"unknown cache field {name!r}")
    values: dict[str, object] = dict.fromkeys(allowed)
    values.update({"attempts": 0, **fields, **names})
    columns = ", ".join(values)
    marks = ", ".join("?" for _ in values)
    conn.execute(
        f"INSERT OR REPLACE INTO {table}({columns}) VALUES({marks})",  # noqa: S608 - names are code constants
        tuple(values.values()),
    )


def album_row(conn: sqlite3.Connection, key: str) -> sqlite3.Row | None:
    """The album cached under `key`, or None (also with no albums table)."""
    if not has_albums(conn):
        return None
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM albums WHERE key=?", (key,)
    ).fetchone()
    return row


def put_album(
    conn: sqlite3.Connection,
    *,
    key: str,
    artist: str,
    album: str,
    state: str,
    now: int,
    **fields: object,
) -> None:
    """Store the album, replacing the row; a field not given is cleared."""
    names: dict[str, object] = {
        "key": key, "artist": artist, "album": album, "state": state, "fetched_at": now,
    }  # fmt: skip
    replace_row(conn, "albums", _ALBUM_FIELDS, names, fields)


def mark_album_failed(
    conn: sqlite3.Connection,
    *,
    key: str,
    artist: str,
    album: str,
    reason: str,
    now: int,
) -> None:
    """Record a failed lookup: one more attempt, and the time it may be tried again."""
    row = album_row(conn, key)
    attempts = (0 if row is None else int(row["attempts"])) + 1
    put_album(
        conn, key=key, artist=artist, album=album, state="failed", now=now,
        reason=reason, attempts=attempts, retry_at=ln_cache.retry_at(now, attempts),
    )  # fmt: skip


def album_due(
    conn: sqlite3.Connection, key: str, now: int, *, retry_failed: bool
) -> bool:
    """Whether the album `key` should be looked up in this run, by `ln_cache`'s rule."""
    return ln_cache.row_due(album_row(conn, key), now, retry_failed=retry_failed)


def clear_album(conn: sqlite3.Connection, key: str) -> None:
    """Forget the album, so the next run looks it up again."""
    conn.execute("DELETE FROM albums WHERE key=?", (key,))


def clear_artist_rows(conn: sqlite3.Connection, table: str, key: str) -> None:
    """Forget every row of `table` (`albums` or `songs`) whose artist keys as `key`.

    The artist's key folds case and spacing, so it is compared here rather than in SQL.
    """
    if table not in _NOTES_TABLES:
        raise ValueError("not a notes table")
    rows = conn.execute(f"SELECT key, artist FROM {table}").fetchall()
    gone = [(row["key"],) for row in rows if artist_key(str(row["artist"])) == key]
    conn.executemany(f"DELETE FROM {table} WHERE key=?", gone)


def due_failures(conn: sqlite3.Connection, now: int) -> list[ln_cache.DueFailure]:
    """Every failed album whose retry time has come, the longest-waiting first."""
    if not has_albums(conn):
        return []
    return [
        ln_cache.DueFailure("album", row["key"], row["name"], row["album"], None)
        for row in conn.execute(DUE_ALBUM_FAILURES, {"now": now})
    ]


def due_rows(conn: sqlite3.Connection, now: int) -> list[sqlite3.Row]:
    """The rows of `DUE_ALBUM_FAILURES`, as `status` reads them; none with no table."""
    if not has_albums(conn):
        return []
    return list(conn.execute(DUE_ALBUM_FAILURES, {"now": now}).fetchall())


def state_counts(conn: sqlite3.Connection) -> dict[str, int]:
    """Album rows per state; empty with no albums table."""
    if not has_albums(conn):
        return {}
    query = "SELECT state, count(*) FROM albums GROUP BY state"
    return {str(state): int(count) for state, count in conn.execute(query)}


def recordings_text(tracks: Sequence[ReleaseTrack]) -> str:
    """A release's tracks as the JSON list of [title, recording MBID] pairs stored."""
    return json.dumps([[t.title, t.recording] for t in tracks], ensure_ascii=False)


def _recording(item: object) -> ReleaseTrack | None:
    """One stored [title, recording] pair, or None when damaged."""
    if not (isinstance(item, list) and len(item) == _PAIR):
        return None
    title, mbid = item
    if not isinstance(title, str) or not (mbid is None or isinstance(mbid, str)):
        return None
    return ReleaseTrack(title, mbid)


def recordings_of(text: object) -> tuple[ReleaseTrack, ...]:
    """The stored tracks with their recordings; a missing or damaged list is none."""
    found = map(_recording, _json_list(text))
    return tuple(track for track in found if track is not None)


def candidates_text(candidates: Sequence[tuple[str, str]]) -> str:
    """Candidate (mbid, label) pairs as the JSON list stored in `candidates`."""
    return json.dumps([[mbid, label] for mbid, label in candidates], ensure_ascii=False)


def candidates_of(text: object) -> tuple[tuple[str, str], ...]:
    """The stored (mbid, label) candidate pairs; a missing or damaged list is none."""
    found: list[tuple[str, str]] = []
    for item in _json_list(text):
        if isinstance(item, list) and len(item) == _PAIR:
            mbid, label = item
            if isinstance(mbid, str) and isinstance(label, str):
                found.append((mbid, label))
    return tuple(found)


def tracks_text(titles: Sequence[str]) -> str:
    """Track titles as the JSON list the `tracks` column holds."""
    return json.dumps(list(titles), ensure_ascii=False)


def _json_list(text: object) -> list[object]:
    """The JSON list stored as `text`; a missing or damaged one is empty."""
    if not isinstance(text, str):
        return []
    try:
        value = json.loads(text)
    except ValueError:
        return []
    return value if isinstance(value, list) else []


def tracks_of(text: object) -> tuple[str, ...]:
    """The stored track titles (or names); a missing or damaged list is none."""
    return tuple(item for item in _json_list(text) if isinstance(item, str))
