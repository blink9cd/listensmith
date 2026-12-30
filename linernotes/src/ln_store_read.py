"""New rows of the store's `listens` table past a cursor, and the read-only opener.

`open_readonly` is the store's one read-only opener (`store_db`), named here because every
linernotes read opens a database through it, the cache or the store: a `mode=ro` URI that
waits up to the caller's timeout for a writer's lock, so a status check can clamp that wait
to its budget.

The watch pass asks this module what the listener has listened to since it last looked: the
artists (with the album names heard for each), the albums whose covers to find, the
albums whose notes to find (every listen naming an artist and an album), and the songs
whose notes to find (every listen naming an artist and a track, with its album when it
names one), so each can be fetched. It never raises on a stored body it cannot read: a damaged body costs that
row's cover, never the artist and never the pass.

Corrections are ignored by the watch pass: a misspelled artist later corrected costs one
review entry at worst. `recent_albums`, which the relay serves to the live page's cover wall,
reads them instead, through the store's own read-time functions (`store_correct`, as
`store_count` applies them): an ignored play is not counted, and an amended one reads as
amended. A damaged correction row (an amend that is not JSON, not an object, or whose
`additional_info` is not one) is skipped, as a damaged body is: it costs that play its
correction, never the read.
A catalog listen names an Apple album by `ls_catalog_id`, read from the stored body (the
contract requires one). Any other listen with an artist and an album (`release_name`) asks
for that album's cover by name, under the `album-<hash>` key; one with
no album gives an artist but no cover.

Entry point assumptions: imported only; `database` is the store's `listens.sqlite3`.
"""

from __future__ import annotations

import itertools
import os
import sqlite3
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

import ln_cover
import ln_libs  # noqa: F401 - puts the store's modules on sys.path
import ln_names
import store_correct
from ln_types import AlbumRequest, ArtistSeed, CoverRequest, SongRequest
from store_db import SCHEMA_VERSION, StoreError, info_of, open_readonly, payload_of

Track = Mapping[str, object]

#: The leading columns of a `_NEW_ROWS` row that a cover request reads.
_COVER_COLUMNS: Final = 6
#: The most rows one read returns; the caller reads again while a read came back full.
BATCH: Final = 1000
#: How long a store read waits for a writer's lock unless told otherwise: `sqlite3`'s own
#: default, which these reads used before they took a timeout.
STORE_TIMEOUT_S: Final = 5.0
#: `ls_source` of a listen that names a streaming catalog track.
CATALOG_SOURCE: Final = "catalog"
#: `ls_source` of a listen played from a local audio file.
LOCAL_FILE_SOURCE: Final = "local_file"

_NEW_ROWS: Final = (
    "SELECT id, artist_name, release_name, source, submission_id, payload_index, "
    "track_name FROM listens WHERE id > ? ORDER BY id LIMIT ?"
)


#: Each artist name and album heard, once; filtered by artist key in Python, because the
#: key is `ln_names.artist_key`, which SQL cannot compute.
_HEARD_ALBUMS: Final = (
    "SELECT DISTINCT artist_name, release_name FROM listens "
    "WHERE release_name IS NOT NULL AND release_name != ''"
)

#: The active corrections, their columns in `store_correct.correction_of`'s row order.
_ACTIVE_CORRECTIONS: Final = (
    "SELECT id, submission_client, play_id, kind, amend, made_at, undone_at "
    "FROM corrections WHERE undone_at IS NULL"
)

#: Every listen, newest first; `recent_albums` stops reading once it has found its albums,
#: so the `listened_at` index bounds the work by how recently they were heard.
_NEWEST_FIRST: Final = (
    "SELECT submission_id, payload_index, submission_client, play_id, listened_at, "
    "artist_name, track_name, release_name, media_type FROM listens "
    "ORDER BY listened_at DESC, id DESC"
)


@dataclass(frozen=True)
class RecentAlbum:
    """One album from the store's newest listens, newest first."""

    artist: str
    album: str
    catalog_id: str | None  # ls_catalog_id from the newest listen's stored body
    file_path: str | None  # ls_file_path from the newest listen's stored body
    last_listened_at: int  # unix seconds, the album's newest listen
    last_title: str  # that listen's track name
    catalog_provider: str | None = None  # ls_catalog_provider from the stored body
    media_type: str = "music"  # ls_media_type / listens.media_type, default "music"


@dataclass(frozen=True)
class NewRows:
    """What one read found."""

    seeds: list[ArtistSeed]  # one per artist key, albums from release_name
    covers: list[CoverRequest]  # one per cover key
    last_id: int  # the highest listens.id read, or the cursor unchanged
    count: int = 0  # how many rows were read; a full BATCH means more may wait
    #: One per album key, for album notes: every listen with an artist and an album.
    albums: list[AlbumRequest] = field(default_factory=list)
    #: One per song key, for song notes: every listen with an artist and a track name.
    songs: list[SongRequest] = field(default_factory=list)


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


def _catalog_info(
    conn: sqlite3.Connection, submission_id: int, index: int
) -> tuple[str | None, str | None, str | None] | None:
    """`(catalog_id, provider, artwork_url)` of one stored listen, or None if unreadable."""
    row = conn.execute(
        "SELECT body FROM submissions WHERE id = ?", (submission_id,)
    ).fetchone()
    if row is None:
        return None
    try:
        info = info_of(payload_of(row[0])[index])
    # A body that is not JSON, lacks a payload, or holds a different shape than the contract
    # promised must not stop the pass: this row's cover is skipped instead.
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        return None
    return (
        _text(info.get("ls_catalog_id")),
        _text(info.get("ls_catalog_provider")),
        _text(info.get("ls_artwork_url")),
    )


def _cover_request(
    conn: sqlite3.Connection, row: sqlite3.Row | tuple[object, ...]
) -> CoverRequest | None:
    """The cover to find for a listen row, or None when it names none it can use.

    A local-file listen uses its `(artist, album)` key directly. Any other listen reads
    its stored metadata so catalog IDs, providers, and direct artwork URLs are preserved,
    falling back to `(artist, album)` when both names are present.
    """
    _, artist, album, source, submission_id, index = tuple(row)[:_COVER_COLUMNS]
    artist_text = str(artist) if artist else None
    album_text = str(album) if album else None
    if source == LOCAL_FILE_SOURCE:
        return ln_cover.cover_request_for(artist=artist_text, album=album_text)
    info = _catalog_info(conn, int(str(submission_id)), int(str(index)))
    if info is None:
        return None
    catalog_id, provider, raw_art = info
    request = ln_cover.cover_request_for(
        catalog_provider=provider,
        catalog_id=catalog_id,
        artist=artist_text,
        album=album_text,
        artwork_url=raw_art,
    )
    if request is None:
        return None
    if (
        source == CATALOG_SOURCE
        and catalog_id is None
        and provider in (None, "apple_music")
        and request.artwork_url is None
    ):
        return None
    return request


def _album_request(artist: str, album: str) -> AlbumRequest:
    """The album-notes request for `album` by `artist`, keyed as its cover is."""
    return AlbumRequest(ln_names.album_cover_key(artist, album), artist, album)


def _song_request(artist: str, title: str, album: str | None) -> SongRequest:
    """The song-notes request for `title` by `artist`, on `album` when the listen named one."""
    return SongRequest(ln_names.song_key(artist, title, album), artist, title, album)


def read_new(
    database: Path, cursor: int, *, timeout: float = STORE_TIMEOUT_S
) -> NewRows:
    """The artists, covers, albums and songs of up to `BATCH` rows past `cursor`.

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
        notes: dict[str, AlbumRequest] = {}
        songs: dict[str, SongRequest] = {}
        for row in rows:
            artist, album, title = row[1], row[2], row[6]
            if artist and title:
                song = _song_request(
                    str(artist), str(title), str(album) if album else None
                )
                songs.setdefault(song.key, song)
            key = ln_names.artist_key(artist)
            names.setdefault(key, artist)
            albums.setdefault(key, set())
            if album:
                albums[key].add(album)
                wanted = _album_request(str(artist), str(album))
                notes.setdefault(wanted.key, wanted)
            request = _cover_request(conn, row)
            if request is not None:
                covers.setdefault(request.key, request)
    finally:
        conn.close()
    seeds = [ArtistSeed(names[key], frozenset(albums[key])) for key in sorted(names)]
    last_id = int(rows[-1][0]) if rows else cursor
    return NewRows(
        seeds, list(covers.values()), last_id, len(rows), list(notes.values()),
        list(songs.values()),
    )  # fmt: skip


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


def _text(value: object) -> str | None:
    """`value` when it is non-empty text, else None."""
    return value if isinstance(value, str) and value else None


def _stored_metadata(
    conn: sqlite3.Connection, submission_id: int, index: int
) -> Track | None:
    """The `track_metadata` of one stored listen, or None when its body cannot say.

    A `track_metadata` that is not an object, or whose `additional_info` is present but
    not one, is damaged too: an amend's `additional_info` is merged into the stored one,
    which `store_correct.apply_amend` can only do into an object.
    """
    row = conn.execute(
        "SELECT body FROM submissions WHERE id = ?", (submission_id,)
    ).fetchone()
    try:
        metadata = payload_of(row[0])[index]["track_metadata"]
    # A damaged body (or a submission gone, `row` None) costs this album its path and
    # catalog ID, never the read.
    except (ValueError, KeyError, IndexError, TypeError):
        return None
    if not isinstance(metadata, dict):
        return None
    info = metadata.get("additional_info", {})
    return metadata if isinstance(info, dict) else None


def _corrected(track: Track, amend: Track | None) -> Track:
    """`track` read through the play's active amend, by the store's own function."""
    return track if amend is None else store_correct.apply_amend(track, amend)


def _recent_album(
    conn: sqlite3.Connection, row: sqlite3.Row, track: Track, amend: Track | None
) -> RecentAlbum:
    """The album of a newest listen, its path and catalog ID read from the stored body."""
    stored = _stored_metadata(conn, row["submission_id"], row["payload_index"])
    info = {} if stored is None else _corrected(stored, amend).get("additional_info")
    found: Track = info if isinstance(info, dict) else {}
    return RecentAlbum(
        artist=str(track["artist_name"]),
        album=str(track["release_name"]),
        catalog_id=_text(found.get("ls_catalog_id")),
        file_path=_text(found.get("ls_file_path")),
        last_listened_at=int(row["listened_at"]),
        last_title=_text(track.get("track_name")) or "",
        catalog_provider=_text(found.get("ls_catalog_provider")),
        media_type=(
            _text(found.get("ls_media_type")) or _text(row["media_type"]) or "music"
        ),
    )


def _sound_correction(
    row: tuple[str, str, str, str, str | None, int, int | None],
) -> store_correct.Correction | None:
    """The correction `row` holds, or None when its amend is damaged.

    The amend is read once through `store_correct.apply_amend` over an empty track, so a
    shape that function cannot merge is caught here, before any listen is read through it.
    """
    try:
        correction = store_correct.correction_of(row)
        if correction.amend is not None:
            store_correct.apply_amend({}, correction.amend)
    # Not JSON (ValueError), or not an object, or an `additional_info` that is not one
    # (AttributeError from `.items()`): this play reads uncorrected instead.
    except (ValueError, AttributeError, TypeError):
        return None
    return correction


def _active_corrections(
    conn: sqlite3.Connection,
) -> dict[tuple[str, str], store_correct.Correction]:
    """Each corrected play's sound active correction, keyed by (client, play ID)."""
    active = {}
    for row in conn.execute(_ACTIVE_CORRECTIONS):
        correction = _sound_correction(tuple(row))
        if correction is not None:
            active[(correction.submission_client, correction.play_id)] = correction
    return active


def _album_key(album: RecentAlbum) -> tuple[str, ...]:
    """What makes two listens the same album on the cover wall.

    A local file's folder plus album name collapses multi-artist compilations in one
    folder without merging two albums stored in the same folder; an Apple Music catalog ID
    collapses streaming compilations; non-Apple providers and name-only listens group by
    normalized `(artist, album)`.
    """
    if album.file_path is not None:
        return ("file", os.path.dirname(album.file_path), album.album)
    if album.catalog_id is not None and album.catalog_provider in (
        None,
        "apple_music",
    ):
        return ("catalog", album.catalog_id)
    return ("names", ln_names.name_key(album.artist), ln_names.name_key(album.album))


def _newest_albums(conn: sqlite3.Connection) -> Iterator[RecentAlbum]:
    """Each distinct recent album once, from its newest counted listen.

    Names come from the indexed row read through the play's amend, so repeated plays of
    the same (artist, album) skip the body read; distinct artists on the same album still
    collapse when they share a local folder or a catalog ID (compilations).
    """
    active = _active_corrections(conn)
    seen_pairs: set[tuple[str, str]] = set()
    seen_identities: set[tuple[str, ...]] = set()
    for row in conn.execute(_NEWEST_FIRST):
        correction = active.get((row["submission_client"], row["play_id"]))
        if correction is not None and correction.kind == store_correct.IGNORE:
            continue
        amend = None if correction is None else correction.amend
        names = {key: row[key] for key in ("artist_name", "track_name", "release_name")}
        track = _corrected(names, amend)
        key = (_text(track.get("artist_name")), _text(track.get("release_name")))
        if key[0] is None or key[1] is None or (key[0], key[1]) in seen_pairs:
            continue
        seen_pairs.add((key[0], key[1]))
        recent = _recent_album(conn, row, track, amend)
        identity = _album_key(recent)
        if identity in seen_identities:
            continue
        seen_identities.add(identity)
        yield recent


def recent_albums(
    store_db: Path, *, limit: int, timeout_s: float
) -> tuple[RecentAlbum, ...]:
    """The `limit` most recently heard distinct (artist, album) pairs, newest first.

    Corrections apply; a listen with no album is skipped; a `limit` below 1, or no store
    file, gives `()`. Each album's `last_listened_at` is its newest listened piece's time.
    """
    conn = _open_store(store_db, timeout_s) if limit > 0 else None
    if conn is None:
        return ()
    try:
        return tuple(itertools.islice(_newest_albums(conn), limit))
    finally:
        conn.close()
