"""The cache's key upgrade: every row moved to the key its stored names give today.

`ln_cache` calls `upgrade_keys` inside the one transaction that raises an older cache's
schema version. Each artist row moves to `artist_key(name)`, each album cover and
album-notes row to `album_cover_key(artist, album)`, and each song row to
`song_key(artist, title, album)`. A row is dropped, to be fetched again,
when a name it needs is missing, when another row already holds its new key, or when it
names a file (a photo or a cover), because that file is named after the old key, which a
later fetch for another name may reuse and overwrite. A dropped row's file stays on disk,
named by no row: the cache never deletes a file. The move reads the live key of each
stored name, so one pass serves a cache of any older schema.

Entry point assumptions: imported only, by `ln_cache`, inside its transaction.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from typing import Final

import ln_libs  # noqa: F401 - keeps the import order uniform across modules
import ln_names

#: The column of each upgraded table that names a file made from the row's key; the
#: albums table names none.
_FILE_COLUMNS: Final = {"artists": "photo_file", "covers": "file"}


def _names_a_file(conn: sqlite3.Connection, table: str, key: str) -> bool:
    """Whether the `table` row keyed `key` names a file made from its key."""
    column = _FILE_COLUMNS.get(table)
    if column is None:
        return False
    has_file = f"SELECT 1 FROM {table} WHERE key=? AND {column} IS NOT NULL"  # noqa: S608 - names are code constants
    return conn.execute(has_file, (key,)).fetchone() is not None


def _move_row(conn: sqlite3.Connection, table: str, old: str, new: str | None) -> None:
    """Move the `table` row keyed `old` to `new`; drop it when it cannot move cleanly.

    A row is dropped, to be fetched again, when `new` is None or taken, or when the row
    names a file: that file is named after `old`, which a later fetch for another name
    may reuse and overwrite, so the moved row would end up showing another's file.
    """
    # `table` is one of the table names below, never text from outside, so it is
    # safe in the SQL.
    held = f"SELECT 1 FROM {table} WHERE key=?"  # noqa: S608 - a code constant
    if (
        new is None
        or conn.execute(held, (new,)).fetchone() is not None
        or _names_a_file(conn, table, old)
    ):
        conn.execute(f"DELETE FROM {table} WHERE key=?", (old,))  # noqa: S608 - as above
        return
    conn.execute(f"UPDATE {table} SET key=? WHERE key=?", (new, old))  # noqa: S608 - as above
    if table == "artists":
        conn.execute(
            "UPDATE candidates SET artist_key=? WHERE artist_key=?", (new, old)
        )


def _album_key_now(row: sqlite3.Row) -> str | None:
    """The key an album's stored names give now; None when a name is missing."""
    if not (row["artist"] and row["album"]):
        return None
    return ln_names.album_cover_key(str(row["artist"]), str(row["album"]))


def _song_key_now(row: sqlite3.Row) -> str | None:
    """The key a song's stored names give now; None when its artist or title is missing."""
    if not (row["artist"] and row["title"]):
        return None
    album = str(row["album"]) if row["album"] else None
    return ln_names.song_key(str(row["artist"]), str(row["title"]), album)


def _move_named(
    conn: sqlite3.Connection,
    table: str,
    query: str,
    key_now: Callable[[sqlite3.Row], str | None],
) -> None:
    """Move each row `query` reads from `table` to the key `key_now` gives it."""
    for row in conn.execute(query).fetchall():
        new_key = key_now(row)
        if new_key != row["key"]:
            _move_row(conn, table, str(row["key"]), new_key)


def upgrade_keys(conn: sqlite3.Connection) -> None:
    """Move every artist, album-cover, album-notes and song row to its current key."""
    # The candidates follow their artist inside the transaction, so the foreign key is
    # checked at the commit, once both sides have moved.
    conn.execute("PRAGMA defer_foreign_keys=ON")
    for row in conn.execute("SELECT key, name FROM artists").fetchall():
        new = ln_names.artist_key(str(row["name"]))
        if new != row["key"]:
            _move_row(conn, "artists", str(row["key"]), new or None)
    covers = "SELECT key, artist, album FROM covers WHERE key LIKE 'album-%'"
    _move_named(conn, "covers", covers, _album_key_now)
    _move_named(conn, "albums", "SELECT key, artist, album FROM albums", _album_key_now)
    songs = "SELECT key, artist, title, album FROM songs"
    _move_named(conn, "songs", songs, _song_key_now)
