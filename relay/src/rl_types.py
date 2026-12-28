"""The relay's value types: a parsed `playing_now`, lyrics, art, and the view a page shows.

Every type is a frozen dataclass, so a record or a view handed to another thread cannot
change under it. `view_json` turns a `View` into the JSON object a `now` event carries;
the samples under `live/fixtures/views/` are that function's output, and the page's tests
read them.

Entry point assumptions: imported only, with `src/` on `sys.path`; no side effects.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal, TypeAlias

#: What a page shows for the followed player (`rl_feed`).
ShownState = Literal["playing", "paused", "stale", "idle"]
#: The image types the art route answers with.
ContentType = Literal["image/jpeg", "image/png", "image/webp"]
#: How much lyrics a track has, as a `now` event names it.
LyricsKind = Literal["timed", "untimed", "none"]
#: The furthest either lyrics offset moves the stamps, in ms: an `.lrc`'s `[offset:]`
#: tag and the saved nudge are each clamped to this many either way (item 46).
OFFSET_LIMIT_MS: Final = 60_000


def clamp_offset_ms(ms: int) -> int:
    """`ms` clamped to `-OFFSET_LIMIT_MS`..`OFFSET_LIMIT_MS`."""
    return max(-OFFSET_LIMIT_MS, min(OFFSET_LIMIT_MS, ms))


#: Which side a duet line aligns to; omitted (None) for default/left lines.
DuetSide = Literal["right"]


@dataclass(frozen=True)
class Word:
    """One word-stamped word of a timed line."""

    ms: int
    text: str
    end: int | None = None
    space: bool = True


@dataclass(frozen=True)
class BackgroundLine:
    """One backing-vocal sub-line attached to a main timed line (`ttm:role="x-bg"`)."""

    ms: int
    text: str
    words: tuple[Word, ...] = ()
    end: int | None = None


@dataclass(frozen=True)
class Line:
    """One timed line; `words` is empty when the line has no word stamps."""

    ms: int
    text: str
    words: tuple[Word, ...]
    end: int | None = None
    side: DuetSide | None = None
    bg: BackgroundLine | None = None


@dataclass(frozen=True)
class TimedLyrics:
    """Lyrics with a time per line: at least one line, in time order.

    `lines` hold the stamps as written. `tag_ms` is the `.lrc`'s `[offset:]` tag, already
    clamped, 0 for SYLT or no tag; the stamps are shifted only when served
    (`rl_offsets.shift_lyrics`), so the tag and the saved nudge clamp at 0 together.
    """

    lines: tuple[Line, ...]
    tag_ms: int = 0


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
    """Which player a record came from: `submission_client` and `media_player`.

    `player` is "" when the record names no `media_player`.
    """

    client: str
    player: str


@dataclass(frozen=True)
class NowRecord:
    """The fields of one valid `playing_now` record the relay acts on.

    `state` is the contract's `ls_state`; `rate` is 1.0 when `ls_rate` is absent;
    `duration_s` is `duration_ms` / 1000, or `duration`; `media_type` is "music" when
    `ls_media_type` is absent. `year` is `ls_year` and `favorited` is
    `ls_music_favorited` (Music.app's heart, read when the play started); each is None
    when the record leaves it out, so a `False` favorited is kept apart from an absent one.
    `catalog_provider` (`ls_catalog_provider`) and `artwork_url` (`ls_artwork_url`) carry
    optional streaming-provider metadata for cover resolution and background fetches.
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
    catalog_provider: str | None = None
    artwork_url: str | None = None


@dataclass(frozen=True)
class TrackInfo:
    """What the relay holds for a shown track: its opaque key and which routes answer.

    `artist_panel` is the page's fallback step (no lyrics, and an artist record worth a
    panel); `artist` says only that such a record exists, lyrics or not, which is when
    `/artist/<key>` answers (P13). `lyrics_offset_ms` is the track's saved nudge, 0 when
    none (`rl_offsets`). `album` says linernotes holds album notes worth showing for the
    track's artist and album, which is when `/album/<key>` answers; `song` likewise for
    song notes and `/song/<key>`.
    """

    key: str
    lyrics: LyricsKind
    art: bool
    artist_panel: bool
    artist: bool
    lyrics_offset_ms: int = 0
    album: bool = False
    song: bool = False
    lyrics_cached: bool = False
    lyrics_rev: int = 0


@dataclass(frozen=True)
class TrackNames:
    """The names a shown track was played under: its record's artist, album, and title.

    `album` is None when the record names none. Track facts counts plays by these.
    """

    artist: str
    album: str | None
    title: str


@dataclass(frozen=True)
class View:
    """What every page shows.

    `position_s` is already advanced to the send time (`rl_relay`'s clock rebase);
    `record` is None only when idle. `ended` is the relay's one end signal, which every
    page shows and none computes (`rl_feed.is_ended`); an idle view is never ended.
    """

    state: ShownState
    position_s: float
    rate: float
    record: NowRecord | None
    track: TrackInfo | None
    ended: bool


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

    Every view, idle too, also carries `ended`. Keys whose value is None are omitted, so
    a view without track info carries no key, and one without a record no track.
    `lyrics_offset_ms` is carried only when the track's saved nudge is not 0: a client
    reads a missing one as 0 (item 46), and every view sample stays as it was. `album`
    and `song` are each carried only when true, as the page reads a missing one as false
    (item 28).
    """
    if view.state == "idle":
        return {"state": "idle", "ended": view.ended}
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
            "artist": None if info is None else info.artist,
            "lyrics_offset_ms": None
            if info is None or info.lyrics_offset_ms == 0
            else info.lyrics_offset_ms,
            "album": True if info is not None and info.album else None,
            "song": True if info is not None and info.song else None,
            "lyrics_cached": True if info is not None and info.lyrics_cached else None,
            "lyrics_rev": None
            if info is None or info.lyrics_rev <= 0
            else info.lyrics_rev,
            "ended": view.ended,
        }
    )
