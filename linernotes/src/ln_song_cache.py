"""The cache's songs table: one song's notes per row, its state and when to ask again.

A song row is keyed by its artist, title and album (`ln_names.song_key`, the album "" when
the listen named none), carries the three names so the key upgrade can move it
(`ln_cache_keys`), and holds a state: `sure` with the recording's MBID, its work's, the
writers, producers and featured names (each a JSON list) and the English Wikipedia summary
and page; `review` when more than one recording matched; `no_match` when none did; or
`failed`, on `ln_cache`'s retry clock. Like an album row it records the artist MBID it was
looked up under (`ln_song`).

The table arrived with cache schema 6; a cache only read since may lack it, and every read
here then answers as if nothing were held, as `ln_album_cache`'s do.

Entry point assumptions: imported only; the caller owns the connection.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from typing import Final

import ln_album_cache
import ln_cache
import ln_libs  # noqa: F401 - keeps the import order uniform across modules

_TABLE: Final = "songs"
#: The columns `put_song` accepts as keyword fields, so a typo cannot reach SQL.
_SONG_FIELDS: Final = (
    "mbid", "artist_mbid", "work", "wikidata", "writers", "producers", "featuring",
    "summary", "page_url", "candidates", "reason", "attempts", "retry_at",
)  # fmt: skip

#: Every failed song past its retry time, the longest-waiting first, in the columns of
#: `ln_cache.DUE_FAILURES` plus the title, so `status` reads them alike.
DUE_SONG_FAILURES: Final = (
    "SELECT 'song' AS kind, key, artist AS name, album, NULL AS catalog_id, "
    "retry_at, reason, fetched_at, title "
    "FROM songs WHERE state='failed' AND (retry_at IS NULL OR retry_at <= :now) "
    "ORDER BY coalesce(retry_at, 0), key"
)


def _held(conn: sqlite3.Connection) -> bool:
    return ln_album_cache.has_table(conn, _TABLE)


def song_row(conn: sqlite3.Connection, key: str) -> sqlite3.Row | None:
    """The song cached under `key`, or None (also with no songs table)."""
    if not _held(conn):
        return None
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM songs WHERE key=?", (key,)
    ).fetchone()
    return row


def put_song(
    conn: sqlite3.Connection,
    *,
    key: str,
    artist: str,
    title: str,
    album: str | None,
    state: str,
    now: int,
    **fields: object,
) -> None:
    """Store the song, replacing the row; a field not given is cleared."""
    names: dict[str, object] = {
        "key": key, "artist": artist, "title": title, "album": album, "state": state,
        "fetched_at": now,
    }  # fmt: skip
    ln_album_cache.replace_row(conn, _TABLE, _SONG_FIELDS, names, fields)


def mark_song_failed(
    conn: sqlite3.Connection,
    *,
    key: str,
    artist: str,
    title: str,
    album: str | None,
    reason: str,
    now: int,
) -> None:
    """Record a failed lookup: one more attempt, and the time it may be tried again."""
    row = song_row(conn, key)
    attempts = (0 if row is None else int(row["attempts"])) + 1
    put_song(
        conn, key=key, artist=artist, title=title, album=album, state="failed",
        now=now, reason=reason, attempts=attempts,
        retry_at=ln_cache.retry_at(now, attempts),
    )  # fmt: skip


def song_due(
    conn: sqlite3.Connection, key: str, now: int, *, retry_failed: bool
) -> bool:
    """Whether the song `key` should be looked up in this run, by `ln_cache`'s rule."""
    return ln_cache.row_due(song_row(conn, key), now, retry_failed=retry_failed)


def clear_song(conn: sqlite3.Connection, key: str) -> None:
    """Forget the song, so the next run looks it up again."""
    conn.execute("DELETE FROM songs WHERE key=?", (key,))


def due_rows(conn: sqlite3.Connection, now: int) -> list[sqlite3.Row]:
    """The rows of `DUE_SONG_FAILURES`; none with no songs table."""
    if not _held(conn):
        return []
    return list(conn.execute(DUE_SONG_FAILURES, {"now": now}).fetchall())


def due_failures(conn: sqlite3.Connection, now: int) -> list[ln_cache.DueFailure]:
    """Every failed song whose retry time has come, the longest-waiting first."""
    return [
        ln_cache.DueFailure(
            "song", row["key"], row["name"], row["album"], None, row["title"]
        )
        for row in due_rows(conn, now)
    ]


def state_counts(conn: sqlite3.Connection) -> dict[str, int]:
    """Song rows per state; empty with no songs table."""
    if not _held(conn):
        return {}
    query = "SELECT state, count(*) FROM songs GROUP BY state"
    return {str(state): int(count) for state, count in conn.execute(query)}


def names_text(names: Sequence[str]) -> str:
    """A credit list as the JSON list stored."""
    return json.dumps(list(names), ensure_ascii=False)


def names_of(text: object) -> tuple[str, ...]:
    """A stored credit list; a missing or damaged one is no names."""
    return ln_album_cache.tracks_of(text)
