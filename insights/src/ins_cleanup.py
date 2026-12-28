"""Smart metadata cleanup engine for `listensmith insights`.

Detects cross-player near-duplicate plays and common metadata noise (remaster/edition
suffixes on tracks and albums, trailing featured-artist clauses matching an existing
catalog artist) and optionally persists approved suggestions through `store_correct`.

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

import contextlib
import re
import time
import uuid
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import ins_libs  # noqa: F401 - bootstraps store, contract, and shared utilities
import contract
import ins_read
import store_correct
import store_db

DEFAULT_DUPLICATE_WINDOW_S: Final = 120
IMPORT_CLIENT_PREFIX: Final = "listensmith_import_"

_RULE_REMASTER_TRACK: Final = "remaster_track"
_RULE_REMASTER_ALBUM: Final = "remaster_album"
_RULE_FEATURED_ARTIST: Final = "featured_artist"
_RULE_CROSS_PLAYER_DUPLICATE: Final = "cross_player_duplicate"

_EDITION_INNER_RE: Final = re.compile(
    r"(?:"
    r"(?:\d{4}\s+)?(?:digital\s+)?remaster(?:ed)?(?:\s+\d{4})?(?:\s+(?:edition|version))?"
    r"|(?:super\s+)?deluxe(?:\s+(?:edition|version))?"
    r"|expanded(?:\s+(?:edition|version))?"
    r"|bonus\s+tracks?(?:\s+(?:edition|version))?"
    r"|(?:\d+(?:st|nd|rd|th)\s+)?anniversary(?:\s+(?:edition|version|remaster(?:ed)?))?"
    r"|(?:special|limited|collector(?:'s)?)\s+edition"
    r")",
    re.IGNORECASE,
)

_DASH_EDITION_RE: Final = re.compile(r"(?<!\s)\s+[-–—]\s+([^-–—]+)$")

_FEAT_KEYWORD: Final = r"(?:feat\.?|ft\.?|featuring)"
_FEAT_BRACKET_RE: Final = re.compile(
    rf"{_FEAT_KEYWORD}\s+.*", re.IGNORECASE | re.DOTALL
)
_FEAT_TAIL_RE: Final = re.compile(rf"(?<!\s)\s+{_FEAT_KEYWORD}\s+.+$", re.IGNORECASE)


@dataclass(frozen=True)
class CleanupSuggestion:
    """One proposed `ignore` or `amend` correction for a single play."""

    rule: str
    kind: str
    submission_client: str
    play_id: str
    listened_at: int
    artist: str
    track: str
    album: str | None
    amend: Mapping[str, str] | None
    reason: str


@dataclass(frozen=True)
class CleanupReport:
    """Summary of cleanup suggestions across counted plays."""

    total_plays: int
    suggestions: tuple[CleanupSuggestion, ...]
    counts_by_rule: Mapping[str, int]


@dataclass(frozen=True)
class ApplyResult:
    """Outcome of applying a batch of cleanup suggestions to the store."""

    applied: int
    applied_ids: tuple[str, ...]
    failed: tuple[str, ...]


def _split_trailing_brackets(text: str) -> tuple[str, str] | None:
    """Split a trailing `(...)` or `[...]` group in O(n) time, or return None."""
    if text.endswith(")"):
        open_char = "("
    elif text.endswith("]"):
        open_char = "["
    else:
        return None
    open_idx = text.rfind(open_char)
    if open_idx < 0:
        return None
    inner = text[open_idx + 1 : -1]
    if text[-1] in inner:
        return None
    return text[:open_idx].rstrip(), inner


def _strip_one_edition_suffix(text: str) -> str | None:
    """Remove one trailing edition or remaster suffix from `text`, or return None."""
    bracketed = _split_trailing_brackets(text)
    if bracketed is not None and _EDITION_INNER_RE.fullmatch(bracketed[1].strip()):
        return bracketed[0]
    match = _DASH_EDITION_RE.search(text)
    if match and _EDITION_INNER_RE.fullmatch(match.group(1).strip()):
        return text[: match.start()].rstrip()
    return None


# fuzz-target
def strip_edition_suffix(title: str) -> str:
    """Strip trailing edition/remaster tags; keep `title.strip()` if stripping empties it."""
    original = title.strip()
    current = original
    while current:
        trimmed = _strip_one_edition_suffix(current)
        if trimmed is None:
            break
        current = trimmed
    return current or original


def _strip_one_featured_clause(text: str) -> str | None:
    """Remove one trailing featured-artist clause from `text`, or return None."""
    bracketed = _split_trailing_brackets(text)
    if bracketed is not None and _FEAT_BRACKET_RE.fullmatch(bracketed[1].lstrip()):
        return bracketed[0]
    match = _FEAT_TAIL_RE.search(text)
    if match:
        return text[: match.start()].rstrip()
    return None


# fuzz-target
def strip_featured_artist(artist: str) -> str:
    """Strip trailing featured-artist clauses; keep `artist.strip()` if stripping empties it."""
    original = artist.strip()
    current = original
    while current:
        trimmed = _strip_one_featured_clause(current)
        if trimmed is None:
            break
        current = trimmed
    return current or original


def _keeper_priority(play: ins_read.PlayRecord) -> tuple[bool, int, str, str]:
    """Sort key picking the keeper among near-duplicate cross-player plays."""
    return (
        play.submission_client.startswith(IMPORT_CLIENT_PREFIX),
        play.listened_at,
        play.submission_client,
        play.play_id,
    )


def _find_duplicate_keeper(
    play: ins_read.PlayRecord,
    kept: Sequence[ins_read.PlayRecord],
    window_seconds: int,
) -> ins_read.PlayRecord | None:
    """Return the first kept play from a different client within `window_seconds`."""
    for keeper in kept:
        if (
            keeper.submission_client != play.submission_client
            and abs(play.listened_at - keeper.listened_at) <= window_seconds
        ):
            return keeper
    return None


def _find_cross_player_duplicates(
    counted: Sequence[ins_read.PlayRecord],
    window_seconds: int,
) -> tuple[list[CleanupSuggestion], set[tuple[str, str]]]:
    """Propose `ignore` suggestions for cross-player plays of the same track within window."""
    groups: dict[tuple[str, str], list[ins_read.PlayRecord]] = defaultdict(list)
    for play in counted:
        key = (
            ins_read.norm_text(strip_featured_artist(play.artist)),
            ins_read.norm_text(strip_edition_suffix(play.track)),
        )
        groups[key].append(play)

    suggestions: list[CleanupSuggestion] = []
    ignored_keys: set[tuple[str, str]] = set()
    for group in groups.values():
        kept: list[ins_read.PlayRecord] = []
        for play in sorted(group, key=_keeper_priority):
            keeper = _find_duplicate_keeper(play, kept, window_seconds)
            if keeper is not None:
                ignored_keys.add((play.submission_client, play.play_id))
                delta = abs(play.listened_at - keeper.listened_at)
                suggestions.append(
                    CleanupSuggestion(
                        rule=_RULE_CROSS_PLAYER_DUPLICATE,
                        kind=store_correct.IGNORE,
                        submission_client=play.submission_client,
                        play_id=play.play_id,
                        listened_at=play.listened_at,
                        artist=play.artist,
                        track=play.track,
                        album=play.album,
                        amend=None,
                        reason=(
                            f"cross-player duplicate within {delta}s of "
                            f"{keeper.submission_client}/{keeper.play_id}"
                        ),
                    )
                )
            else:
                kept.append(play)
    return suggestions, ignored_keys


def _amend_suggestion_for_play(
    play: ins_read.PlayRecord,
    exact_artists: frozenset[str],
) -> CleanupSuggestion | None:
    """Build one combined `amend` suggestion for `play`, or None when already clean."""
    amend: dict[str, str] = {}
    reasons: list[str] = []

    clean_track = strip_edition_suffix(play.track)
    if clean_track != play.track and ins_read.norm_text(
        clean_track
    ) != ins_read.norm_text(play.track):
        amend["track_name"] = clean_track
        reasons.append("strip edition/remaster suffix from track")

    if play.album is not None:
        clean_album = strip_edition_suffix(play.album)
        if clean_album != play.album and ins_read.norm_text(
            clean_album
        ) != ins_read.norm_text(play.album):
            amend["release_name"] = clean_album
            reasons.append("strip edition/remaster suffix from album")

    clean_artist = strip_featured_artist(play.artist)
    clean_artist_norm = ins_read.norm_text(clean_artist)
    if (
        clean_artist != play.artist
        and clean_artist_norm != ins_read.norm_text(play.artist)
        and clean_artist_norm in exact_artists
    ):
        amend["artist_name"] = clean_artist
        reasons.append("strip featured artist matching known catalog artist")

    if not amend:
        return None

    if "artist_name" in amend:
        rule = _RULE_FEATURED_ARTIST
    elif "track_name" in amend:
        rule = _RULE_REMASTER_TRACK
    else:
        rule = _RULE_REMASTER_ALBUM

    return CleanupSuggestion(
        rule=rule,
        kind=store_correct.AMEND,
        submission_client=play.submission_client,
        play_id=play.play_id,
        listened_at=play.listened_at,
        artist=play.artist,
        track=play.track,
        album=play.album,
        amend=amend,
        reason="; ".join(reasons),
    )


def suggest_cleanups(
    plays: Sequence[ins_read.PlayRecord],
    *,
    window_seconds: int = DEFAULT_DUPLICATE_WINDOW_S,
) -> CleanupReport:
    """Analyze counted plays and return deduplication and metadata amend suggestions."""
    if window_seconds < 0:
        raise ValueError("window_seconds must be non-negative")

    counted = tuple(play for play in plays if play.counted)
    exact_artists = frozenset(
        ins_read.norm_text(play.artist) for play in plays if play.artist
    )

    suggestions, ignored_keys = _find_cross_player_duplicates(counted, window_seconds)
    for play in counted:
        if (play.submission_client, play.play_id) in ignored_keys:
            continue
        amend_suggestion = _amend_suggestion_for_play(play, exact_artists)
        if amend_suggestion is not None:
            suggestions.append(amend_suggestion)

    suggestions.sort(
        key=lambda item: (
            item.listened_at,
            item.submission_client,
            item.play_id,
            item.rule,
        )
    )
    counts: dict[str, int] = {}
    for item in suggestions:
        counts[item.rule] = counts.get(item.rule, 0) + 1

    return CleanupReport(
        total_plays=len(counted),
        suggestions=tuple(suggestions),
        counts_by_rule=counts,
    )


def apply_suggestions(
    db_path: Path,
    suggestions: Sequence[CleanupSuggestion],
    *,
    now: int | None = None,
) -> ApplyResult:
    """Persist cleanup suggestions as store corrections, continuing on per-item errors."""
    if not suggestions:
        return ApplyResult(0, (), ())
    timestamp = int(time.time()) if now is None else now
    registry = contract.load_registry()
    applied_ids: list[str] = []
    failed: list[str] = []

    with contextlib.closing(store_db.open_store(db_path)) as conn:
        for item in suggestions:
            correction_id = str(uuid.uuid4())
            try:
                store_correct.make_correction(
                    conn,
                    client=item.submission_client,
                    play_id=item.play_id,
                    kind=item.kind,
                    amend=item.amend,
                    now=timestamp,
                    new_id=correction_id,
                    registry=registry,
                )
            except store_correct.CorrectionError as exc:
                failed.append(f"{item.submission_client}/{item.play_id}: {exc}")
            else:
                applied_ids.append(correction_id)

    return ApplyResult(
        applied=len(applied_ids),
        applied_ids=tuple(applied_ids),
        failed=tuple(failed),
    )
