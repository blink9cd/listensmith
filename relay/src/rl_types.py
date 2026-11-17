"""The relay's value types: a parsed `playing_now`, lyrics, art, and the view a page shows.

Every type is a frozen dataclass, so a record or a view handed to another thread cannot
change under it. `view_json` turns a `View` into the JSON object a `now` event carries;
the samples under `live/fixtures/views/` are that function's output, and the page's tests
read them.

Entry point assumptions: imported only, with `src/` on `sys.path`; no side effects.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, TypeAlias

#: What a page shows for the followed player (`rl_feed`).
ShownState = Literal["playing", "paused", "stale", "idle"]
#: The image types the art route answers with.
ContentType = Literal["image/jpeg", "image/png"]
#: How much lyrics a track has, as a `now` event names it.
LyricsKind = Literal["timed", "untimed", "none"]


@dataclass(frozen=True)
class Word:
    """One word-stamped word of a timed line."""

    ms: int
    text: str


@dataclass(frozen=True)
class Line:
    """One timed line; `words` is empty when the line has no word stamps."""

    ms: int
    text: str
    words: tuple[Word, ...]


@dataclass(frozen=True)
class TimedLyrics:
    """Lyrics with a time per line: at least one line, in time order."""

    lines: tuple[Line, ...]


@dataclass(frozen=True)
class UntimedLyrics:
    """Lyrics as plain text, with no times."""

    text: str


#: A track's lyrics, or None when it has none.
Lyrics: TypeAlias = TimedLyrics | UntimedLyrics | None


@dataclass(frozen=True)
class Art:
    """An image found for a track, as its bytes and their type."""

    data: bytes
    content_type: ContentType


@dataclass(frozen=True)
class PlayerKey:
    """Which player a record came from (H7): `submission_client` and `media_player`.

    `player` is "" when the record names no `media_player`.
    """

    client: str
    player: str


@dataclass(frozen=True)
class NowRecord:
    """The fields of one valid `playing_now` record the relay acts on.

    `state` is the contract's `ls_state`; `rate` is 1.0 when `ls_rate` is absent;
    `duration_s` is `duration_ms` / 1000, or `duration`; `media_type` is "music" when
    `ls_media_type` is absent (C7). `year` is `ls_year` and `favorited` is
    `ls_music_favorited` (Music.app's heart, read when the play started); each is None
    when the record leaves it out, so a `False` favorited is kept apart from an absent one.
    """

    player: PlayerKey
    play_id: str | None
    state: str
    position_s: float
    measured_at: float
    rate: float
    artist: str
    title: str
    album: str | None
    duration_s: float | None
    media_type: str
    file_path: str | None
    catalog_id: str | None
    year: int | None
    favorited: bool | None


@dataclass(frozen=True)
class TrackInfo:
    """What the relay holds for a shown track: its opaque key and which routes answer."""

    key: str
    lyrics: LyricsKind
    art: bool
    artist_panel: bool


@dataclass(frozen=True)
class View:
    """What every page shows.

    `position_s` is already advanced to the send time (`rl_relay`'s clock rebase);
    `record` is None only when idle.
    """

    state: ShownState
    position_s: float
    rate: float
    record: NowRecord | None
    track: TrackInfo | None


def without_none(values: dict[str, object]) -> dict[str, object]:
    """`values` with every key whose value is None left out."""
    return {key: value for key, value in values.items() if value is not None}


def track_json(record: NowRecord) -> dict[str, object]:
    """The `track` object of a `now` event; `year` and `favorited` only when the record has them.

    `without_none` drops only None, so a `False` favorited is still sent.
    """
    return without_none(
        {
            "artist": record.artist,
            "title": record.title,
            "album": record.album,
            "duration_seconds": record.duration_s,
            "media_type": record.media_type,
            "year": record.year,
            "favorited": record.favorited,
        }
    )


def view_json(view: View) -> dict[str, object]:
    """The JSON object a `now` event carries for `view`; an idle view is its state alone.

    Keys whose value is None are omitted, so a view without track info carries no key,
    and one without a record no track.
    """
    if view.state == "idle":
        return {"state": "idle"}
    info, record = view.track, view.record
    return without_none(
        {
            "state": view.state,
            "position_seconds": view.position_s,
            "rate": view.rate,
            "track": None if record is None else track_json(record),
            "key": None if info is None else info.key,
            "lyrics": None if info is None else info.lyrics,
            "art": None if info is None else info.art,
            "artist_panel": None if info is None else info.artist_panel,
        }
    )
