"""Podcast episode notes, show descriptions, and timed transcripts (`POST /1/now-playing-supplement`).

Validates authenticated supplement payloads keyed by `play_id`, merges them into a
resolved track when the base record lacks those fields, and keeps at most one active
and one pre-posted pending supplement in memory so memory stays bounded.

Entry point assumptions: imported only, with `src/` on `sys.path` through `rl_libs`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from http import HTTPStatus
from typing import TYPE_CHECKING, Final

import rl_libs  # noqa: F401 - puts linernotes' src/ on sys.path before ln_read
import rl_notes
import rl_record
from ln_read import ArtistInfo
from ln_song_read import SongInfo
from rl_types import Line, Lyrics, TimedLyrics, UntimedLyrics, Word

if TYPE_CHECKING:  # pragma: no cover - typing only
    from rl_server import RelayHandler
    from rl_tracks import Resolved

#: Maximum HTTP request body accepted by `POST /1/now-playing-supplement` (2 MiB).
MAX_SUPPLEMENT_BYTES: Final = 2 * 1024 * 1024
#: Maximum UTF-8 byte length for trimmed `episode_notes` (32 KiB).
MAX_EPISODE_NOTES_BYTES: Final = 32 * 1024
#: Maximum UTF-8 byte length for trimmed `show_notes` (16 KiB).
MAX_SHOW_NOTES_BYTES: Final = 16 * 1024
#: Maximum UTF-8 byte length for untimed transcript text (256 KiB).
MAX_UNTIMED_BYTES: Final = 256 * 1024
#: Maximum number of timed lines accepted in one transcript.
MAX_TIMED_LINES: Final = 10_000
#: Maximum timestamp in milliseconds (24 days, matching contract `duration_ms` max).
MAX_TIMESTAMP_MS: Final = 2_073_600_000

_UUID_RE: Final = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)
_ALLOWED_KEYS: Final = frozenset({"play_id", "episode_notes", "show_notes", "lyrics"})


class SupplementError(ValueError):
    """Raised when a supplement request body fails JSON or schema validation."""


@dataclass(frozen=True)
class Supplement:
    """Validated episode notes, show notes, and transcript payload for one play."""

    play_id: str
    episode_notes: str | None = None
    show_notes: str | None = None
    lyrics: Lyrics = None
    clear_lyrics: bool = False


class SupplementSlot:
    """Bounded in-memory holder for at most one active and one pending supplement."""

    def __init__(self) -> None:
        """Start with neither an active nor a pending supplement."""
        self.active: Supplement | None = None
        self.pending: Supplement | None = None

    def clear(self) -> None:
        """Drop both active and pending supplements."""
        self.active = None
        self.pending = None

    def activate(self, supplement: Supplement) -> None:
        """Record `supplement` as the active play's latest supplement."""
        self.active = supplement

    def record_pending(self, supplement: Supplement) -> None:
        """Keep `supplement` as the single pre-posted pending entry."""
        self.pending = supplement

    def on_new_play(self, play_id: str | None) -> Supplement | None:
        """Promote a matching pending supplement for `play_id` and evict stale entries."""
        if (
            play_id is not None
            and self.pending is not None
            and self.pending.play_id == play_id
        ):
            self.active = self.pending
            self.pending = None
            return self.active
        self.active = None
        self.pending = None
        return None


def _encode_utf8(text: str, field: str) -> bytes:
    """Encode `text` as UTF-8, rejecting lone UTF-16 surrogates as `SupplementError`."""
    try:
        return text.encode("utf-8")
    except UnicodeEncodeError as error:
        raise SupplementError(f"{field} contains invalid Unicode") from error


def _timestamp_ms(value: object, field: str) -> int:
    """Return `value` as an int in `0..MAX_TIMESTAMP_MS` (rejecting booleans)."""
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or value < 0
        or value > MAX_TIMESTAMP_MS
    ):
        raise SupplementError(
            f"{field} must be an integer between 0 and {MAX_TIMESTAMP_MS}"
        )
    return value


def _optional_timestamp_ms(raw: dict[str, object], key: str, field: str) -> int | None:
    """Return `raw[key]` as a bounded timestamp int or None when absent/null."""
    value = raw.get(key)
    if value is None:
        return None
    return _timestamp_ms(value, field)


def _optional_text(raw: dict[str, object], key: str, max_bytes: int) -> str | None:
    """Return trimmed non-blank UTF-8 text within `max_bytes`, or None when absent/blank."""
    value = raw.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise SupplementError(f"{key} must be a string")
    trimmed = value.strip()
    if not trimmed:
        return None
    if len(_encode_utf8(trimmed, key)) > max_bytes:
        raise SupplementError(f"{key} exceeds maximum size")
    return trimmed


def _parse_word(raw: object) -> Word:
    """Validate and parse one timed transcript word object."""
    if not isinstance(raw, dict):
        raise SupplementError("word must be a JSON object")
    ms = _timestamp_ms(raw.get("ms"), "word.ms")
    text = raw.get("text")
    if not isinstance(text, str) or not text:
        raise SupplementError("word.text must be a non-empty string")
    _encode_utf8(text, "word.text")
    end = _optional_timestamp_ms(raw, "end", "word.end")
    if end is not None and end < ms:
        raise SupplementError("word.end must be >= word.ms")
    space_raw = raw.get("space")
    if space_raw is None:
        space = True
    elif isinstance(space_raw, bool):
        space = space_raw
    else:
        raise SupplementError("word.space must be a boolean")
    return Word(ms=ms, text=text, end=end, space=space)


def _parse_line(raw: object) -> Line:
    """Validate and parse one timed transcript line object."""
    if not isinstance(raw, dict):
        raise SupplementError("line must be a JSON object")
    ms = _timestamp_ms(raw.get("ms"), "line.ms")
    text = raw.get("text")
    if not isinstance(text, str) or not text.strip():
        raise SupplementError("line.text must be a non-empty string")
    _encode_utf8(text, "line.text")
    end = _optional_timestamp_ms(raw, "end", "line.end")
    if end is not None and end < ms:
        raise SupplementError("line.end must be >= line.ms")
    words_raw = raw.get("words")
    if words_raw is None:
        words: tuple[Word, ...] = ()
    elif isinstance(words_raw, list):
        parsed_words: list[Word] = []
        prev_ms = -1
        for item in words_raw:
            word = _parse_word(item)
            if word.ms < prev_ms:
                raise SupplementError("word.ms must be non-decreasing")
            prev_ms = word.ms
            parsed_words.append(word)
        words = tuple(parsed_words)
    else:
        raise SupplementError("line.words must be a list")
    return Line(ms=ms, text=text, words=words, end=end)


def _parse_lyrics(raw: object) -> tuple[Lyrics, bool]:
    """Validate and parse an optional timed, untimed, or none lyrics object."""
    if raw is None:
        return None, False
    if not isinstance(raw, dict):
        raise SupplementError("lyrics must be a JSON object")
    kind = raw.get("kind")
    if kind == "none":
        return None, True
    if kind == "untimed":
        text = _optional_text(raw, "text", MAX_UNTIMED_BYTES)
        if text is None:
            raise SupplementError("untimed lyrics require non-blank text")
        return UntimedLyrics(text=text), False
    if kind == "timed":
        lines_raw = raw.get("lines")
        if not isinstance(lines_raw, list) or not lines_raw:
            raise SupplementError("timed lyrics require a non-empty lines list")
        if len(lines_raw) > MAX_TIMED_LINES:
            raise SupplementError("timed lyrics exceed maximum line count")
        parsed_lines: list[Line] = []
        prev_ms = -1
        for item in lines_raw:
            line = _parse_line(item)
            if line.ms < prev_ms:
                raise SupplementError("line.ms must be non-decreasing")
            prev_ms = line.ms
            parsed_lines.append(line)
        return TimedLyrics(lines=tuple(parsed_lines)), False
    raise SupplementError("lyrics.kind must be 'timed', 'untimed', or 'none'")


# fuzz-target
def parse_supplement(body: bytes) -> Supplement:
    """Parse and validate a `POST /1/now-playing-supplement` JSON body."""
    doc = rl_record.decode(body)
    if not isinstance(doc, dict):
        raise SupplementError("supplement body must be a JSON object")
    if set(doc) - _ALLOWED_KEYS:
        raise SupplementError("unknown supplement field")
    play_id = doc.get("play_id")
    if not isinstance(play_id, str) or _UUID_RE.fullmatch(play_id) is None:
        raise SupplementError("play_id must be a lowercase UUID")
    episode_notes = _optional_text(doc, "episode_notes", MAX_EPISODE_NOTES_BYTES)
    show_notes = _optional_text(doc, "show_notes", MAX_SHOW_NOTES_BYTES)
    lyrics, clear_lyrics = _parse_lyrics(doc.get("lyrics"))
    if (
        episode_notes is None
        and show_notes is None
        and lyrics is None
        and not clear_lyrics
    ):
        raise SupplementError(
            "supplement must include episode_notes, show_notes, or lyrics"
        )
    return Supplement(
        play_id=play_id,
        episode_notes=episode_notes,
        show_notes=show_notes,
        lyrics=lyrics,
        clear_lyrics=clear_lyrics,
    )


def merge_supplement(
    resolved: Resolved,
    supplement: Supplement,
    artist_name: str,
    track_name: str,
) -> Resolved:
    """Populate missing artist, song, and lyrics fields on `resolved` from `supplement`."""
    artist = resolved.artist
    if supplement.show_notes is not None and not rl_notes.has_panel(artist):
        artist = ArtistInfo(
            name=artist_name,
            state="sure",
            mbid=None,
            summary=supplement.show_notes,
            page_url=None,
            photo=None,
            credit=None,
        )
    song = resolved.song
    if supplement.episode_notes is not None and not rl_notes.has_song_notes(song):
        song = SongInfo(
            artist=artist_name,
            title=track_name,
            album=None,
            state="sure",
            mbid=None,
            writers=(),
            producers=(),
            featuring=(),
            summary=supplement.episode_notes,
            page_url=None,
        )
    if supplement.clear_lyrics:
        lyrics = (
            None
            if resolved.lyrics_from_supplement and resolved.lyrics is not None
            else resolved.lyrics
        )
    else:
        can_replace_lyrics = resolved.lyrics is None or resolved.lyrics_from_supplement
        lyrics = (
            supplement.lyrics
            if supplement.lyrics is not None and can_replace_lyrics
            else resolved.lyrics
        )
    lyrics_changed = lyrics != resolved.lyrics
    if artist is resolved.artist and song is resolved.song and not lyrics_changed:
        return resolved
    return replace(
        resolved,
        artist=artist,
        song=song,
        lyrics=lyrics,
        lyrics_from_supplement=(
            lyrics is not None if lyrics_changed else resolved.lyrics_from_supplement
        ),
        lyrics_cached=False if lyrics_changed else resolved.lyrics_cached,
        lyrics_rev=resolved.lyrics_rev + 1 if lyrics_changed else resolved.lyrics_rev,
    )


def serve_supplement(handler: RelayHandler) -> None:
    """Handle `POST /1/now-playing-supplement` (loopback, token, and 2 MiB guarded)."""
    body = handler.guarded_body(MAX_SUPPLEMENT_BYTES)
    if body is None:
        return
    try:
        supplement = parse_supplement(body)
    except SupplementError as error:
        handler.answer_error(HTTPStatus.BAD_REQUEST, str(error))
        return
    handler.relay_server().relay.accept_supplement(supplement)
    handler.send_json(HTTPStatus.OK, {"status": "ok"})
