"""The song notes the relay reads: a track's credits and its Wikipedia summary.

The Song view's contract: a
recording's writers, producers and featured performers from MusicBrainz, and the
English Wikipedia summary when the song has a page, as `ln_song` fetched them. It reads the
cache read-only, as `ln_read.album_info` does, waiting up to `ln_read.READ_TIMEOUT_S`, never
creates it, applies any song override from `overrides.toml`, and answers None when nothing is
held (a cache from before song notes holds none).

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

import ln_libs  # noqa: F401 - keeps the import order uniform across modules
import ln_overrides
import ln_read
import ln_song_cache
import ln_store_read
from ln_names import song_key
from ln_types import Paths, SongOverride


@dataclass(frozen=True)
class SongInfo:
    """What is held for one song.

    The three name lists are in MusicBrainz's order, each `()` when unknown. `page_url`
    is the summary's Wikipedia page, its credit.
    """

    artist: str
    title: str
    album: str | None
    state: str
    mbid: str | None
    writers: tuple[str, ...]
    producers: tuple[str, ...]
    featuring: tuple[str, ...]
    summary: str | None
    page_url: str | None


def _song_state(row: sqlite3.Row | None, override: SongOverride | None) -> str:
    """The song's state: a no-match ruling wins, then the row's, else pending."""
    if override is not None and override.no_match:
        return "no_match"
    return ln_read.PENDING if row is None else str(row["state"])


def _merge_song(
    row: sqlite3.Row | None,
    override: SongOverride | None,
    artist: str,
    title: str,
    album: str | None,
) -> SongInfo:
    """A cached song row with any override laid over it; at least one is given."""
    state = _song_state(row, override)
    held = row if state == "sure" else None
    names = ln_song_cache.names_of
    mbid = held["mbid"] if held is not None else None
    writers = names(held["writers"]) if held is not None else ()
    producers = names(held["producers"]) if held is not None else ()
    featuring = names(held["featuring"]) if held is not None else ()
    summary = held["summary"] if held is not None else None
    page = held["page_url"] if held is not None else None
    shown_artist = str(row["artist"]) if row is not None else ""
    shown_title = str(row["title"]) if row is not None else ""
    shown_album = (
        (None if row["album"] is None else str(row["album"]))
        if row is not None
        else album
    )
    if override is not None:
        shown_artist = shown_artist or override.artist or artist
        shown_title = shown_title or override.title or title
        if row is None and override.album is not None:
            shown_album = override.album
        if state != "no_match" and override.mbid is not None:
            mbid = override.mbid
        if override.summary is not None:
            summary, page = override.summary, None
    return SongInfo(
        artist=shown_artist,
        title=shown_title,
        album=shown_album,
        state=state,
        mbid=mbid,
        writers=writers,
        producers=producers,
        featuring=featuring,
        summary=summary,
        page_url=page,
    )


def song_info(
    paths: Paths, artist: str, title: str, album: str | None
) -> SongInfo | None:
    """What is held for the song `title` by `artist`, overrides applied; None when none.

    The song is keyed by all three names, so the same title on another album, or with
    no album, is another song.
    """
    key = song_key(artist, title, album)
    override = ln_overrides.load(paths).songs.get(key)
    conn = ln_store_read.open_readonly(paths.cache_db, timeout=ln_read.READ_TIMEOUT_S)
    row = None
    if conn is not None:
        try:
            row = ln_song_cache.song_row(conn, key)
        finally:
            conn.close()
    if row is None and override is None:
        return None
    return _merge_song(row, override, artist, title, album)
