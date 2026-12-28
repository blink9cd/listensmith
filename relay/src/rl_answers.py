"""The JSON round two's keyed reads answer: `/album/`, `/song/`, and `/track-facts/<key>`.

Each builder is pure and turns one value into the object its route sends; `relay.md`
("What each read answers") gives each shape, which item 28's round-two plan settled.
`rl_resources` keeps round one's builders, and `/status`'s answer is `rl_health`'s.

Entry point assumptions: imported only, with `src/` on `sys.path` through `rl_libs`;
pure, with no side effects.
"""

from __future__ import annotations

from typing import Final, TypedDict

import rl_libs  # noqa: F401 - puts linernotes' src/ on sys.path before ln_read
from ln_read import AlbumInfo
from ln_song_read import SongInfo
from rl_facts import Facts

#: The version each answer carries, which a page checks before reading one.
FORMAT: Final = 1


class _AlbumBase(TypedDict):
    format: int
    artist: str
    album: str
    tracks: list[str]


class AlbumJson(_AlbumBase, total=False):
    """The `/album/<key>` answer; `year`, `summary` and `page_url` only when held."""

    year: int
    summary: str
    page_url: str


class _SongBase(TypedDict):
    format: int
    artist: str
    title: str
    writers: list[str]
    producers: list[str]
    featuring: list[str]


class SongJson(_SongBase, total=False):
    """The `/song/<key>` answer; `summary` and `page_url` only when held."""

    summary: str
    page_url: str


class FactsJson(TypedDict):
    """The `/track-facts/<key>` answer: counted plays, monthly trend, and album track counts."""

    format: int
    track: int
    album: int | None
    artist: int
    first_played: int | None
    monthly: list[int]
    album_tracks: dict[str, int]


def album_json(album: AlbumInfo) -> AlbumJson:
    """`album`'s notes as `/album/<key>` sends them; a part not held is left out."""
    answer: AlbumJson = {
        "format": FORMAT,
        "artist": album.artist,
        "album": album.album,
        "tracks": list(album.tracks),
    }
    if album.year is not None:
        answer["year"] = album.year
    if album.summary is not None:
        answer["summary"] = album.summary
    if album.page_url is not None:
        answer["page_url"] = album.page_url
    return answer


def song_json(song: SongInfo) -> SongJson:
    """`song`'s notes as `/song/<key>` sends them; each credit list always, in order."""
    answer: SongJson = {
        "format": FORMAT,
        "artist": song.artist,
        "title": song.title,
        "writers": list(song.writers),
        "producers": list(song.producers),
        "featuring": list(song.featuring),
    }
    if song.summary is not None:
        answer["summary"] = song.summary
    if song.page_url is not None:
        answer["page_url"] = song.page_url
    return answer


def facts_json(facts: Facts) -> FactsJson:
    """`facts` as `/track-facts/<key>` sends them; an absent count or time is `null`."""
    return {
        "format": FORMAT,
        "track": facts.track,
        "album": facts.album,
        "artist": facts.artist,
        "first_played": facts.first_played,
        "monthly": list(facts.monthly),
        "album_tracks": dict(facts.album_tracks),
    }
