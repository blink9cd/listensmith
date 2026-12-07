"""Artist seeds read from the tags of an albums folder.

Walks the `Artist/Album` folders with `library_walk.album_dirs`, reads each audio file's
tags with mutagen, and merges the artists found into `ArtistSeed`s. The artist of a track
is its album artist, unless that is blank or "Various Artists", in which case the track's
own artist stands. The MusicBrainz ID goes with the artist chosen: the album artist's ID tag
for an album artist, the artist ID tag for a track artist, and never the other's, since on a
guest's track the artist ID names the guest. A file mutagen cannot read is reported to `on_skip` by file name only
and passed over, so one bad file costs one entry, never the walk.

The same walk hands each titled track to an `on_song` callback, as its artist, title and
album, so `bulk` reads every file's tags once for both.

Only tags are read: nothing is written into an audio file.

Entry point assumptions: imported only; `root` is an existing albums folder.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import ln_libs  # noqa: F401 - puts the shared libraries on sys.path
import ln_musicbrainz
import mutagen
from library_walk import album_dirs
from mutagen.id3 import ID3
from mutagen.mp3 import HeaderNotFoundError

from ln_names import artist_key, song_key
from ln_types import ArtistSeed, SongRequest

AUDIO_SUFFIXES: Final = frozenset({".mp3", ".m4a", ".flac", ".ogg", ".opus", ".aiff"})
#: The tag keys that hold a MusicBrainz artist ID: ID3, MP4 freeform, then Vorbis comment.
MBID_TAG_KEYS: Final = (
    "TXXX:MusicBrainz Artist Id",
    "----:com.apple.iTunes:MusicBrainz Artist Id",
    "musicbrainz_artistid",
)
#: The same three formats' keys for a MusicBrainz album artist ID.
ALBUM_ARTIST_MBID_TAG_KEYS: Final = (
    "TXXX:MusicBrainz Album Artist Id",
    "----:com.apple.iTunes:MusicBrainz Album Artist Id",
    "musicbrainz_albumartistid",
)
#: Where each name field lives per tag format: ID3, MP4, Vorbis comment.
_ARTIST_KEYS: Final = ("TPE1", "\xa9ART", "artist")
_ALBUM_ARTIST_KEYS: Final = ("TPE2", "aART", "albumartist")
_ALBUM_KEYS: Final = ("TALB", "\xa9alb", "album")
_TITLE_KEYS: Final = ("TIT2", "\xa9nam", "title")
#: The album artist that means "no single artist": each track's own artist stands.
_VARIOUS_ARTISTS: Final = "various artists"
_MBID_SEPARATORS: Final = re.compile(r"[;/]")


@dataclass(frozen=True)
class TrackTags:
    """The tags linernotes reads from one audio file."""

    artist: str | None
    album_artist: str | None
    album: str | None
    artist_mbid: str | None  # the first valid lower-case UUID, else None
    all_mbids: tuple[
        str, ...
    ] = ()  # every valid ID the tag holds, so a seed can tell one from many
    album_artist_mbids: tuple[str, ...] = ()  # every valid album artist ID, likewise
    title: str | None = None  # the track's title, for song notes


def _texts(raw: Any) -> list[str]:
    """Every text value of one tag entry: a frame, a list of values, bytes or a string."""
    if hasattr(raw, "text"):
        return _texts(raw.text)
    if isinstance(raw, (list, tuple)):
        return [text for item in raw for text in _texts(item)]
    if isinstance(raw, bytes):
        return [raw.decode("utf-8", errors="replace")]
    return [str(raw)]


def _all_texts(tags: Mapping[str, Any], keys: Iterable[str]) -> list[str]:
    """The stripped, non-blank text values under any of `keys`."""
    found: list[str] = []
    for key in keys:
        if key in tags:
            found += [text.strip() for text in _texts(tags[key])]
    return [text for text in found if text]


def _first_text(tags: Mapping[str, Any], keys: Iterable[str]) -> str | None:
    """The first non-blank text value under any of `keys`, else None."""
    texts = _all_texts(tags, keys)
    return texts[0] if texts else None


def _mbids(tags: Mapping[str, Any], keys: Iterable[str]) -> tuple[str, ...]:
    """Every valid lower-case UUID the tags under `keys` hold, in order, without repeats."""
    ids: list[str] = []
    for text in _all_texts(tags, keys):
        for part in _MBID_SEPARATORS.split(text):
            candidate = part.strip().lower()
            if ln_musicbrainz.valid_mbid(candidate) and candidate not in ids:
                ids.append(candidate)
    return tuple(ids)


def _open_tags(path: Path) -> Mapping[str, Any] | None:
    """The tag mapping of `path`, `{}` when it has none, None when it cannot be read."""
    try:
        try:
            audio = mutagen.File(path, easy=False)
        except HeaderNotFoundError:
            # An MP3 with ID3 tags and no audio frames: the tags are still there to read.
            return dict(ID3(path))
    except Exception:  # noqa: BLE001 - mutagen raises many types on a malformed file
        return None
    if audio is None:
        return None
    return audio.tags or {}


def read_track(path: Path) -> TrackTags | None:
    """The tags of `path`, or None when mutagen cannot read it."""
    tags = _open_tags(path)
    if tags is None:
        return None
    ids = _mbids(tags, MBID_TAG_KEYS)
    return TrackTags(
        artist=_first_text(tags, _ARTIST_KEYS),
        album_artist=_first_text(tags, _ALBUM_ARTIST_KEYS),
        album=_first_text(tags, _ALBUM_KEYS),
        artist_mbid=ids[0] if ids else None,
        all_mbids=ids,
        album_artist_mbids=_mbids(tags, ALBUM_ARTIST_MBID_TAG_KEYS),
        title=_first_text(tags, _TITLE_KEYS),
    )


def _track_artist(tags: TrackTags) -> tuple[str | None, tuple[str, ...]]:
    """The artist a track counts toward (album artist, else track artist) and its IDs."""
    album_artist = tags.album_artist
    if album_artist and artist_key(album_artist) != _VARIOUS_ARTISTS:
        return album_artist, tags.album_artist_mbids
    return tags.artist, tags.all_mbids


@dataclass
class _Entry:
    """One artist's seed under construction."""

    name: str
    albums: set[str]
    mbids: set[str]


def _audio_files(album: Path) -> list[Path]:
    """The audio files of one album folder, disc subfolders included, in sorted order."""
    return sorted(
        path
        for path in album.rglob("*")
        if path.suffix.lower() in AUDIO_SUFFIXES and path.is_file()
    )


def _ignore_song(_song: SongRequest) -> None:
    """Drop a song met on the walk: the caller wants the artists alone."""


def _song_of(name: str, tags: TrackTags, album: Path) -> SongRequest | None:
    """The song a titled track is, as its artist, title and album; None untitled."""
    if tags.title is None:
        return None
    record = tags.album or album.name
    return SongRequest(song_key(name, tags.title, record), name, tags.title, record)


def seeds_from_folder(
    root: Path,
    *,
    on_skip: Callable[[str], None],
    on_song: Callable[[SongRequest], None] = _ignore_song,
) -> list[ArtistSeed]:
    """One seed per artist found in the tags under `root`, sorted by artist key.

    Each titled track is handed to `on_song` as it is read, so one walk, reading each
    file's tags once, gives `bulk` both its artists and its songs.
    """
    entries: dict[str, _Entry] = {}
    for album in album_dirs(root, on_skip):
        for path in _audio_files(album):
            tags = read_track(path)
            if tags is None:
                on_skip(path.name)
                continue
            name, mbids = _track_artist(tags)
            if name is None:
                continue
            entry = entries.setdefault(artist_key(name), _Entry(name, set(), set()))
            entry.albums.add(tags.album or album.name)
            entry.mbids.update(mbids)
            song = _song_of(name, tags, album)
            if song is not None:
                on_song(song)
    return [
        ArtistSeed(
            entry.name,
            frozenset(entry.albums),
            next(iter(entry.mbids)) if len(entry.mbids) == 1 else None,
        )
        for _, entry in sorted(entries.items())
    ]


class SongSet:
    """The songs met on a walk, each key once (the first met kept), read sorted by key."""

    def __init__(self) -> None:
        """An empty set."""
        self._found: dict[str, SongRequest] = {}

    def add(self, song: SongRequest) -> None:
        """Keep `song` unless a song of its key is already kept."""
        self._found.setdefault(song.key, song)

    def sorted(self) -> list[SongRequest]:
        """Every kept song, sorted by key."""
        return [self._found[key] for key in sorted(self._found)]
