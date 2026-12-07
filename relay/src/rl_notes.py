"""What linernotes holds for a shown track, and whether a page has anything to show of it.

The predicates behind a `now` event's `artist`, `album`, and `song` flags, and `Notes`,
the parts a held track's notes recheck read again and fills in (`rl_tracks.Tracks.resolve`).

Entry point assumptions: imported only, with `src/` on `sys.path` through `rl_libs`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TypeGuard

import rl_libs  # noqa: F401 - puts linernotes' src/ on sys.path before ln_read
from ln_read import AlbumInfo, ArtistInfo
from ln_song_read import SongInfo


def has_panel(artist: ArtistInfo | None) -> bool:
    """Whether `artist` holds anything a panel shows: a summary, a page link or a photo."""
    if artist is None:
        return False
    return any(
        part is not None for part in (artist.summary, artist.page_url, artist.photo)
    )


def has_album_notes(album: AlbumInfo | None) -> TypeGuard[AlbumInfo]:
    """Whether `album` holds anything the page shows: a year, summary, link, or tracks."""
    if album is None:
        return False
    return bool(album.tracks) or any(
        part is not None for part in (album.year, album.summary, album.page_url)
    )


def has_song_notes(song: SongInfo | None) -> TypeGuard[SongInfo]:
    """Whether `song` holds anything the page shows: credits, a summary, or a link."""
    if song is None:
        return False
    return bool(song.writers or song.producers or song.featuring) or any(
        part is not None for part in (song.summary, song.page_url)
    )


@dataclass(frozen=True)
class Notes:
    """What a notes recheck found: each part read again, or None when not read or none."""

    artist: ArtistInfo | None = None
    album: AlbumInfo | None = None
    song: SongInfo | None = None

    def fill(self, held: Notes) -> Notes:
        """`held`, with each part it still lacks taken from these notes.

        A part `held` already has is kept, so a recheck never clears or replaces what
        another read (`refresh_artist`) set while the recheck's own reads were out.
        """
        # A part read as None, or not read, leaves `held`'s (perhaps empty) part alone.
        album = held.album if has_album_notes(held.album) else self.album or held.album
        song = held.song if has_song_notes(held.song) else self.song or held.song
        artist = self.artist if held.artist is None else held.artist
        return Notes(artist=artist, album=album, song=song)
