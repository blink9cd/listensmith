"""The value types linernotes passes between its modules.

Every type is a frozen dataclass: a decision is made once and carried, never edited in
place. The module holds data only; behavior lives in the modules that produce and read it.

Entry point assumptions: imported only.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from ln_http import Fetcher


@dataclass(frozen=True)
class ArtistSeed:
    """An artist to look up."""

    name: str  # as tagged or as listened
    albums: frozenset[str]  # album titles seen for this artist
    mbid: str | None = None  # a tagged MusicBrainz artist ID, lower-case UUID


@dataclass(frozen=True)
class Candidate:
    """One MusicBrainz artist that might be the seed."""

    mbid: str
    name: str
    disambiguation: str  # "" when MusicBrainz gives none
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class ReleaseGroup:
    """One album-like release group of a candidate."""

    title: str
    year: int | None
    mbid: str | None = None  # the group's own MBID, lower-case UUID, when well formed
    primary_type: str | None = None  # MusicBrainz's "Album", "Single", "EP" and so on


@dataclass(frozen=True)
class ReleaseTrack:
    """One track of a release, or one recording a search found: its title and recording."""

    title: str
    recording: str | None  # the recording's MBID, lower-case UUID, when well formed


@dataclass(frozen=True)
class Verdict:
    """A candidate and the listener's albums it was matched on."""

    candidate: Candidate
    matched_albums: tuple[str, ...]  # the listener's titles pick_album matched


@dataclass(frozen=True)
class MatchResult:
    """The outcome of matching one seed against its candidates."""

    state: Literal["sure", "review"]
    mbid: str | None  # set only when sure
    verdicts: tuple[Verdict, ...]  # every candidate considered, for the review list


@dataclass(frozen=True)
class PageInfo:
    """What a Wikipedia page says about an artist."""

    title: str
    extract: str
    page_url: str
    image_file: str | None  # "Example.jpg", no "File:" prefix
    disambiguation: bool


@dataclass(frozen=True)
class Credit:
    """The license and attribution of one Commons image."""

    # LicenseShortName; else "non-free" when NonFree is set, else "unknown".
    license: str
    author: str  # plain text, HTML stripped, capped at 500 characters
    source_url: str  # the file description page
    nonfree: bool
    image_url: str  # the 1200-pixel thumbnail URL, else the original


@dataclass(frozen=True)
class CoverRequest:
    """One album cover to find."""

    key: str
    artist: str | None
    album: str | None
    catalog_id: str | None
    catalog_provider: str | None = None
    artwork_url: str | None = None


@dataclass(frozen=True)
class AlbumRequest:
    """One album whose notes to find: keyed as its cover is, by both names."""

    key: str  # ln_names.album_cover_key(artist, album)
    artist: str
    album: str


@dataclass(frozen=True)
class SongRequest:
    """One song whose notes to find: keyed by its artist, title and album."""

    key: str  # ln_names.song_key(artist, title, album)
    artist: str
    title: str
    album: str | None  # None when the listen named no album


@dataclass(frozen=True)
class ArtistOverride:
    """The listener's ruling on one artist."""

    name: str
    mbid: str | None = None
    no_match: bool = False
    summary: str | None = None
    photo: str | None = None  # a file name inside overrides/
    photo_credit: str | None = None


@dataclass(frozen=True)
class AlbumOverride:
    """The listener's ruling on one album's notes."""

    key: str  # ln_names.album_cover_key(artist, album)
    artist: str = ""
    album: str = ""
    mbid: str | None = None
    no_match: bool = False
    summary: str | None = None


@dataclass(frozen=True)
class SongOverride:
    """The listener's ruling on one song's notes."""

    key: str  # ln_names.song_key(artist, title, album)
    artist: str = ""
    title: str = ""
    album: str | None = None
    mbid: str | None = None
    no_match: bool = False
    summary: str | None = None


@dataclass(frozen=True)
class Overrides:
    """Every ruling the listener has made."""

    artists: Mapping[str, ArtistOverride]  # keyed by ln_names.artist_key(name)
    covers: Mapping[str, str]  # cover key -> file name inside overrides/
    albums: Mapping[str, AlbumOverride] = field(default_factory=dict)
    songs: Mapping[str, SongOverride] = field(default_factory=dict)


@dataclass(frozen=True)
class Paths:
    """Every place linernotes reads or writes under the data folder."""

    root: Path  # <data_dir>/linernotes
    cache_db: Path  # root / "linernotes.sqlite3"
    photos: Path  # root / "photos"
    covers: Path  # root / "covers"
    overrides_file: Path  # root / "overrides.toml"
    overrides_dir: Path  # root / "overrides"
    lock: Path  # root / "run.lock"
    pace: Path  # root / "musicbrainz.last", the last MusicBrainz send time
    store_db: Path  # the store's listens.sqlite3


@dataclass(frozen=True)
class Context:
    """The seams and state one run is built on."""

    fetch: Fetcher
    cache: sqlite3.Connection
    paths: Paths
    overrides: Overrides
    now: Callable[[], int]  # epoch seconds


@dataclass(frozen=True)
class Outcome:
    """What happened to one artist or cover."""

    key: str  # artist key or cover key
    label: str  # artist name, or "artist / album" for a cover
    state: str  # "sure", "review", "no_match", "held", "failed", "skipped"
    detail: str  # one line, no secrets, no paths outside the data folder
