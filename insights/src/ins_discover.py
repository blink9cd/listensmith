"""Deep-cut and rediscovery analytics for `listensmith insights`.

Pure, read-only reports over `ins_read.PlayRecord`: `on_this_day`,
`forgotten_favorites`, `album_sessions`, and `skip_analytics`.
Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

import datetime
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, TypeVar

import ins_read
from ins_models import (
    AlbumSessionsReport,
    AlbumSessionSummary,
    ForgottenAlbum,
    ForgottenArtist,
    ForgottenReport,
    OnThisDayReport,
    OnThisDayYear,
    RankedCount,
    RankedTrack,
    SkippedArtist,
    SkippedTrack,
    SkipReport,
)

__all__ = [
    "ALBUM_LISTENER_THRESHOLD",
    "BALANCED_LISTENER_THRESHOLD",
    "MS_PER_SECOND",
    "SECONDS_PER_MINUTE",
    "AlbumSessionSummary",
    "AlbumSessionsReport",
    "ForgottenAlbum",
    "ForgottenArtist",
    "ForgottenReport",
    "OnThisDayReport",
    "OnThisDayYear",
    "RankedCount",
    "RankedTrack",
    "SkipReport",
    "SkippedArtist",
    "SkippedTrack",
    "album_sessions",
    "forgotten_favorites",
    "on_this_day",
    "skip_analytics",
]

SECONDS_PER_MINUTE: Final = 60
MS_PER_SECOND: Final = 1000.0
ALBUM_LISTENER_THRESHOLD: Final = 0.45
BALANCED_LISTENER_THRESHOLD: Final = 0.20
_UNIX_EPOCH: Final = datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)

_K = TypeVar("_K")
_L = TypeVar("_L", str, tuple[str, str])
_Pair = tuple[str, str]
_LabelMap = dict[_K, dict[_L, int]]


@dataclass
class _HistoryBucket:
    """Mutable per-entity play-count and last-played-date accumulator."""

    count: int = 0
    last: datetime.date = datetime.date.min

    def record(self, play_date: datetime.date) -> None:
        """Increment count and advance `last` to `play_date` if newer."""
        self.count += 1
        self.last = max(self.last, play_date)


@dataclass
class _SkipBucket:
    """Mutable per-entity skip accumulator used internally by `skip_analytics`."""

    attempts: int = 0
    skips: int = 0
    skip_ms: int = 0

    def record(self, heard_ms: int, counted: bool) -> None:
        """Record one measured play attempt and optional skip duration."""
        self.attempts += 1
        if not counted:
            self.skips += 1
            self.skip_ms += heard_ms

    def _stats(self) -> tuple[float, float]:
        return self.skips / self.attempts, (self.skip_ms / self.skips) / MS_PER_SECOND

    def to_track(self, artist: str, track: str) -> SkippedTrack:
        """Build a `SkippedTrack` summary from accumulated counts."""
        return SkippedTrack(artist, track, self.attempts, self.skips, *self._stats())

    def to_artist(self, artist: str) -> SkippedArtist:
        """Build a `SkippedArtist` summary from accumulated counts."""
        return SkippedArtist(artist, self.attempts, self.skips, *self._stats())


def _require_min(name: str, value: int, minimum: int) -> None:
    """Raise `ValueError` when `value` is below `minimum`."""
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {value}")


def _utc_date(timestamp: int) -> datetime.date:
    """Convert a Unix timestamp in seconds to its UTC calendar date."""
    return (_UNIX_EPOCH + datetime.timedelta(seconds=timestamp)).date()


def _clean(text: str) -> str:
    """Trim and collapse internal whitespace while preserving casing."""
    return " ".join(text.strip().split())


def _pick_label(counts: dict[_L, int]) -> _L:
    """Return the most frequent display spelling, breaking ties alphabetically."""
    return min(counts.items(), key=lambda item: (-item[1], item[0]))[0]


def _bump_label(labels: _LabelMap[_K, _L], key: _K, label: _L) -> None:
    """Increment the observed spelling count for `key`."""
    bucket = labels[key]
    bucket[label] = bucket.get(label, 0) + 1


def _pair_sort_key(first: str, second: str) -> tuple[str, str, str, str]:
    """Build a case-insensitive, deterministic ascending sort key for a pair."""
    return (first.casefold(), second.casefold(), first, second)


def _build_on_this_day_year(
    year: int, year_plays: Sequence[ins_read.PlayRecord], *, top: int
) -> OnThisDayYear:
    """Aggregate one year's matching plays into an `OnThisDayYear`."""
    a_counts: dict[str, int] = defaultdict(int)
    a_labels: _LabelMap[str, str] = defaultdict(dict)
    t_counts: dict[_Pair, int] = defaultdict(int)
    t_labels: _LabelMap[_Pair, _Pair] = defaultdict(dict)

    for play in year_plays:
        a_key, a_lbl = ins_read.norm_text(play.artist), _clean(play.artist)
        a_counts[a_key] += 1
        _bump_label(a_labels, a_key, a_lbl)
        t_key = (a_key, ins_read.norm_text(play.track))
        t_counts[t_key] += 1
        _bump_label(t_labels, t_key, (a_lbl, _clean(play.track)))

    top_artists = sorted(
        (RankedCount(_pick_label(a_labels[k]), n) for k, n in a_counts.items()),
        key=lambda x: (-x.plays, x.name.casefold(), x.name),
    )[:top]
    top_tracks = sorted(
        (RankedTrack(*_pick_label(t_labels[k]), n) for k, n in t_counts.items()),
        key=lambda x: (-x.plays, *_pair_sort_key(x.artist, x.track)),
    )[:top]
    return OnThisDayYear(year, len(year_plays), tuple(top_artists), tuple(top_tracks))


def on_this_day(
    plays: Sequence[ins_read.PlayRecord],
    *,
    target_date: datetime.date,
    top: int = 5,
    include_target_year: bool = False,
) -> OnThisDayReport:
    """Summarize counted plays whose UTC month/day matches `target_date`."""
    _require_min("top", top, 1)
    max_year = target_date.year if include_target_year else target_date.year - 1
    by_year: dict[int, list[ins_read.PlayRecord]] = defaultdict(list)
    for play in plays:
        if not play.counted:
            continue
        pdate = _utc_date(play.listened_at)
        if (
            pdate.month == target_date.month
            and pdate.day == target_date.day
            and pdate.year <= max_year
        ):
            by_year[pdate.year].append(play)
    years = tuple(
        _build_on_this_day_year(yr, by_year[yr], top=top)
        for yr in sorted(by_year, reverse=True)
    )
    return OnThisDayReport(target_date.month, target_date.day, target_date.year, years)


def forgotten_favorites(
    plays: Sequence[ins_read.PlayRecord],
    *,
    reference_date: datetime.date,
    quiet_days: int = 365,
    min_plays: int = 10,
    top: int = 10,
) -> ForgottenReport:
    """Find counted high-play artists and albums quiet for at least `quiet_days`."""
    _require_min("quiet_days", quiet_days, 1)
    _require_min("min_plays", min_plays, 1)
    _require_min("top", top, 1)
    max_delta = (reference_date - datetime.date.min).days
    if quiet_days > max_delta:
        return ForgottenReport(reference_date, quiet_days, min_plays, (), ())
    cutoff = reference_date - datetime.timedelta(days=quiet_days)
    a_hist: dict[str, _HistoryBucket] = defaultdict(_HistoryBucket)
    a_labels: _LabelMap[str, str] = defaultdict(dict)
    al_hist: dict[_Pair, _HistoryBucket] = defaultdict(_HistoryBucket)
    al_labels: _LabelMap[_Pair, _Pair] = defaultdict(dict)
    for play in plays:
        if not play.counted:
            continue
        pdate = _utc_date(play.listened_at)
        if pdate > reference_date:
            continue
        a_key, a_lbl = ins_read.norm_text(play.artist), _clean(play.artist)
        a_hist[a_key].record(pdate)
        _bump_label(a_labels, a_key, a_lbl)
        if play.album is not None:
            al_key = (a_key, ins_read.norm_text(play.album))
            al_hist[al_key].record(pdate)
            _bump_label(al_labels, al_key, (a_lbl, _clean(play.album)))
    ref = reference_date
    raw_artists = [
        ForgottenArtist(_pick_label(a_labels[k]), b.count, b.last, (ref - b.last).days)
        for k, b in a_hist.items()
        if b.count >= min_plays and b.last <= cutoff
    ]
    raw_artists.sort(
        key=lambda x: (-x.lifetime_plays, -x.days_since, x.artist.casefold(), x.artist)
    )
    raw_albums = [
        ForgottenAlbum(*_pick_label(al_labels[k]), b.count, b.last, (ref - b.last).days)
        for k, b in al_hist.items()
        if b.count >= min_plays and b.last <= cutoff
    ]
    raw_albums.sort(
        key=lambda x: (
            -x.lifetime_plays,
            -x.days_since,
            *_pair_sort_key(x.artist, x.album),
        )
    )
    return ForgottenReport(
        ref, quiet_days, min_plays, tuple(raw_artists[:top]), tuple(raw_albums[:top])
    )


def _classify_style(total_counted_plays: int, session_share: float) -> str:
    """Map album-session share to a deterministic listener-style label."""
    if total_counted_plays == 0:
        return "No Plays"
    if session_share >= ALBUM_LISTENER_THRESHOLD:
        return "Album Listener"
    if session_share >= BALANCED_LISTENER_THRESHOLD:
        return "Balanced Listener"
    return "Track Hopper"


def _inter_track_gap_s(prev: ins_read.PlayRecord, curr: ins_read.PlayRecord) -> int:
    """Return non-negative seconds between `prev` ending and `curr` starting."""
    return max(
        0, curr.listened_at - prev.listened_at - max(0, (prev.length_ms or 0) // 1000)
    )


def album_sessions(
    plays: Sequence[ins_read.PlayRecord],
    *,
    min_tracks: int = 4,
    max_gap_minutes: int = 15,
    top: int = 10,
) -> AlbumSessionsReport:
    """Detect consecutive full-album listening sessions and classify style."""
    _require_min("min_tracks", min_tracks, 2)
    _require_min("max_gap_minutes", max_gap_minutes, 1)
    _require_min("top", top, 1)

    ordered = sorted(
        (p for p in plays if p.counted),
        key=lambda p: (p.listened_at, p.submission_client, p.play_id),
    )
    max_gap_s = max_gap_minutes * SECONDS_PER_MINUTE
    current: list[ins_read.PlayRecord] = []
    cur_key: _Pair | None = None
    qualifying: list[tuple[_Pair, list[ins_read.PlayRecord]]] = []

    def _flush() -> None:
        if (
            cur_key is not None
            and len({ins_read.norm_text(p.track) for p in current}) >= min_tracks
        ):
            qualifying.append((cur_key, list(current)))

    for play in ordered:
        if play.album is None:
            _flush()
            current, cur_key = [], None
            continue
        key = (ins_read.norm_text(play.artist), ins_read.norm_text(play.album))
        if (
            current
            and key == cur_key
            and _inter_track_gap_s(current[-1], play) <= max_gap_s
        ):
            current.append(play)
        else:
            _flush()
            current, cur_key = [play], key
    _flush()

    sess_counts: dict[_Pair, int] = defaultdict(int)
    play_counts: dict[_Pair, int] = defaultdict(int)
    labels: _LabelMap[_Pair, _Pair] = defaultdict(dict)
    session_plays = 0
    for al_key, session in qualifying:
        sess_counts[al_key] += 1
        play_counts[al_key] += len(session)
        session_plays += len(session)
        for play in session:
            assert play.album is not None  # guaranteed by session construction
            _bump_label(labels, al_key, (_clean(play.artist), _clean(play.album)))

    total = len(ordered)
    share = session_plays / total if total > 0 else 0.0
    top_albums = sorted(
        (
            AlbumSessionSummary(*_pick_label(labels[k]), n, play_counts[k])
            for k, n in sess_counts.items()
        ),
        key=lambda x: (-x.sessions, -x.total_plays, *_pair_sort_key(x.artist, x.album)),
    )[:top]
    return AlbumSessionsReport(
        total,
        session_plays,
        share,
        len(qualifying),
        _classify_style(total, share),
        tuple(top_albums),
    )


def skip_analytics(
    plays: Sequence[ins_read.PlayRecord], *, min_attempts: int = 3, top: int = 10
) -> SkipReport:
    """Compute skip rates and average listen-before-skip duration for measured plays."""
    _require_min("min_attempts", min_attempts, 1)
    _require_min("top", top, 1)
    measured, skipped, total_skip_ms = 0, 0, 0
    t_stats: dict[_Pair, _SkipBucket] = defaultdict(_SkipBucket)
    t_labels: _LabelMap[_Pair, _Pair] = defaultdict(dict)
    a_stats: dict[str, _SkipBucket] = defaultdict(_SkipBucket)
    a_labels: _LabelMap[str, str] = defaultdict(dict)
    for play in plays:
        if play.heard_ms is None or (play.length_ms is None and not play.counted):
            continue
        measured += 1
        if not play.counted:
            skipped += 1
            total_skip_ms += play.heard_ms
        a_key, a_lbl = ins_read.norm_text(play.artist), _clean(play.artist)
        t_key = (a_key, ins_read.norm_text(play.track))
        a_stats[a_key].record(play.heard_ms, play.counted)
        _bump_label(a_labels, a_key, a_lbl)
        t_stats[t_key].record(play.heard_ms, play.counted)
        _bump_label(t_labels, t_key, (a_lbl, _clean(play.track)))

    overall_rate = skipped / measured if measured > 0 else 0.0
    avg_sec = (total_skip_ms / skipped) / MS_PER_SECOND if skipped > 0 else 0.0
    top_tracks = sorted(
        (
            b.to_track(*_pick_label(t_labels[k]))
            for k, b in t_stats.items()
            if b.attempts >= min_attempts and b.skips >= 1
        ),
        key=lambda x: (-x.skip_rate, -x.skips, *_pair_sort_key(x.artist, x.track)),
    )
    top_artists = sorted(
        (
            b.to_artist(_pick_label(a_labels[k]))
            for k, b in a_stats.items()
            if b.attempts >= min_attempts and b.skips >= 1
        ),
        key=lambda x: (-x.skip_rate, -x.skips, x.artist.casefold(), x.artist),
    )
    return SkipReport(
        measured,
        skipped,
        overall_rate,
        avg_sec,
        tuple(top_tracks[:top]),
        tuple(top_artists[:top]),
    )
