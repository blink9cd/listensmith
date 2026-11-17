"""New rows of the store's `listens` table past a cursor, and the read-only opener.

`open_readonly` is the store's one read-only opener (`store_db`), named here because every
linernotes read opens a database through it, the cache or the store: a `mode=ro` URI that
waits up to the caller's timeout for a writer's lock, so a status check can clamp that wait
to its budget.

The watch pass asks this module what the listener has listened to since it last looked: the
artists (with the album names heard for each) and the albums whose covers to find, so each
can be fetched. It never raises on a stored body it cannot read: a damaged body costs that
row's cover, never the artist and never the pass.

Corrections are ignored: a misspelled artist later corrected costs one review entry at worst.
A catalog listen names an Apple album by `ls_catalog_id`, read from the stored body (the
contract requires one). Any other listen with an artist and an album (`release_name`) asks
for that album's cover by name, under the `album-<hash>` key; one with
no album gives an artist but no cover.

Entry point assumptions: imported only; `database` is the store's `listens.sqlite3`.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import ln_libs  # noqa: F401 - puts the store's modules on sys.path
import ln_names
from ln_types import ArtistSeed, CoverRequest
from store_db import SCHEMA_VERSION, StoreError, info_of, open_readonly, payload_of

#: The most rows one read returns; the caller reads again while a read came back full.
BATCH: Final = 1000
#: How long a store read waits for a writer's lock unless told otherwise: `sqlite3`'s own
#: default, which these reads used before they took a timeout.
STORE_TIMEOUT_S: Final = 5.0
#: `ls_source` of a listen that names an Apple catalog album.
CATALOG_SOURCE: Final = "catalog"

_NEW_ROWS: Final = (
    "SELECT id, artist_name, release_name, source, submission_id, payload_index "
    "FROM listens WHERE id > ? ORDER BY id LIMIT ?"
)


#: Each artist name and album heard, once; filtered by artist key in Python, because the
#: key is `ln_names.artist_key`, which SQL cannot compute.
_HEARD_ALBUMS: Final = (
    "SELECT DISTINCT artist_name, release_name FROM listens "
    "WHERE release_name IS NOT NULL AND release_name != ''"
)


@dataclass(frozen=True)
class NewRows:
    """What one read found."""

    seeds: list[ArtistSeed]  # one per artist key, albums from release_name
    covers: list[CoverRequest]  # one per cover key
    last_id: int  # the highest listens.id read, or the cursor unchanged
    count: int = 0  # how many rows were read; a full BATCH means more may wait


def _open_store(database: Path, timeout: float) -> sqlite3.Connection | None:
    """The store, read-only, or None with no file; another schema is a `StoreError`.

    The store's own `migrate` refuses a newer schema, and an older one's tables may not
    mean the same, so a store of any version but this listensmith's is not read.
    """
    conn = open_readonly(database, timeout=timeout)
    if conn is None:
        return None
    try:
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if version != SCHEMA_VERSION:
            raise StoreError(
                f"store schema {version} is not the one this listensmith reads "
                f"({SCHEMA_VERSION})"
            )
    except BaseException:
        conn.close()
        raise
    return conn


def _catalog_id(conn: sqlite3.Connection, submission_id: int, index: int) -> str | None:
    """The `ls_catalog_id` of one stored listen, or None when the body cannot say."""
    row = conn.execute(
        "SELECT body FROM submissions WHERE id = ?", (submission_id,)
    ).fetchone()
    if row is None:
        return None
    try:
        value = info_of(payload_of(row[0])[index]).get("ls_catalog_id")
    # A body that is not JSON, lacks a payload, or holds a different shape than the contract
    # promised must not stop the pass: this row's cover is skipped instead.
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        return None
    return value if isinstance(value, str) else None


def _cover_request(
    conn: sqlite3.Connection, row: sqlite3.Row | tuple[object, ...]
) -> CoverRequest | None:
    """The cover to find for a listen row, or None when it names none it can use.

    A catalog listen asks by its catalog ID, and an unusable one costs the cover; any other
    listen asks by its artist and album names.
    """
    _, artist, album, source, submission_id, index = row
    if source != CATALOG_SOURCE:
        if not (artist and album):
            return None
        names = (str(artist), str(album))
        return CoverRequest(ln_names.album_cover_key(*names), *names, None)
    catalog_id = _catalog_id(conn, int(str(submission_id)), int(str(index)))
    if catalog_id is None:
        return None
    try:
        key = ln_names.catalog_cover_key(catalog_id)
    except ValueError:
        return None
    return CoverRequest(
        key, str(artist), None if album is None else str(album), catalog_id
    )


def read_new(
    database: Path, cursor: int, *, timeout: float = STORE_TIMEOUT_S
) -> NewRows:
    """The artists and covers of up to `BATCH` rows past `cursor`.

    A catalog listen's cover is asked for by its catalog ID, any other's by album name.
    """
    conn = _open_store(database, timeout)
    if conn is None:
        return NewRows([], [], cursor)
    try:
        rows = conn.execute(_NEW_ROWS, (cursor, BATCH)).fetchall()
        albums: dict[str, set[str]] = {}
        names: dict[str, str] = {}
        covers: dict[str, CoverRequest] = {}
        for row in rows:
            _, artist, album, _, _, _ = row
            key = ln_names.artist_key(artist)
            names.setdefault(key, artist)
            albums.setdefault(key, set())
            if album:
                albums[key].add(album)
            request = _cover_request(conn, row)
            if request is not None:
                covers.setdefault(request.key, request)
    finally:
        conn.close()
    seeds = [ArtistSeed(names[key], frozenset(albums[key])) for key in sorted(names)]
    last_id = int(rows[-1][0]) if rows else cursor
    return NewRows(seeds, list(covers.values()), last_id, len(rows))


def albums_for(
    database: Path, keys: set[str], *, timeout: float = STORE_TIMEOUT_S
) -> dict[str, frozenset[str]]:
    """The release names heard for each artist key in `keys` that has any, read-only."""
    conn = _open_store(database, timeout) if keys else None
    if conn is None:
        return {}
    try:
        found: dict[str, set[str]] = {}
        for artist, album in conn.execute(_HEARD_ALBUMS):
            key = ln_names.artist_key(artist)
            if key in keys:
                found.setdefault(key, set()).add(album)
    finally:
        conn.close()
    return {key: frozenset(albums) for key, albums in found.items()}
