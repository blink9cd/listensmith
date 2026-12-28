"""Pure analytics engine for `listensmith recap`.

Computes identity-matched track/album/artist rankings, streaks, intro/closing tracks, Top Artist
cards, monthly movement/eras, day/hour listening rhythm, album completions, Listening
Persona, and multi-year Time Machine history.

Entry point assumptions: imported only, with `src/` on `sys.path` via `rc_libs`.
"""

from __future__ import annotations

import datetime
import os
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Literal

import rc_libs  # noqa: F401 - puts linernotes modules on sys.path
import ln_names
from rc_devices import (
    DEVICE_TYPE_LABELS as DEVICE_TYPE_LABELS,
)
from rc_devices import (
    SOURCE_LABELS as SOURCE_LABELS,
)
from rc_devices import (
    DeviceSummary as DeviceSummary,
)
from rc_devices import (
    SourceSummary as SourceSummary,
)
from rc_devices import (
    device_label as device_label,
)
from rc_devices import (
    device_summaries,
    source_summaries,
)
from rc_devices import (
    source_label as source_label,
)
from rc_read import Listen

RankBy = Literal["count", "time"]
DAY_NAMES: Final = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
NIGHT_HOURS: Final = frozenset({22, 23, 0, 1, 2, 3})


@dataclass(frozen=True)
class TrackMoment:
    """One notable listen (intro or closing track of the period)."""

    date: str
    artist: str
    track: str
    album: str | None


@dataclass(frozen=True)
class ArtistCard:
    """One Top Artist trading card."""

    artist: str
    listens: int
    seconds: int
    distinct_days: int
    first_heard_date: str | None
    top_track: str
    monthly_counts: tuple[tuple[str, int], ...]


@dataclass(frozen=True)
class AlbumEntry:
    """One ranked album entry."""

    album: str
    artist: str
    listens: int
    seconds: int
    distinct_tracks: int


@dataclass(frozen=True)
class TrackEntry:
    """One ranked track entry."""

    track: str
    artist: str
    album: str | None
    listens: int
    seconds: int


@dataclass(frozen=True)
class MonthEra:
    """Listening summary for one YYYY-MM month."""

    month: str
    listens: int
    seconds: int
    top_artist: str
    top_track: str


@dataclass(frozen=True)
class YearSummary:
    """One year's totals for the multi-year Time Machine."""

    year: int
    listens: int
    seconds: int
    top_artist: str


@dataclass(frozen=True)
class Persona:
    """Deterministic, transparent listening persona backed by exact metrics."""

    name: str
    reason: str


@dataclass(frozen=True)
class RecapReport:
    """Complete recap summary for one period."""

    period: str
    rank_by: RankBy
    total_listens: int
    total_seconds: int
    distinct_artists: int
    distinct_albums: int
    distinct_tracks: int
    active_days: int
    longest_streak_days: int
    busiest_day: tuple[str, int] | None
    intro_track: TrackMoment | None
    closing_track: TrackMoment | None
    persona: Persona
    top_artists: tuple[ArtistCard, ...]
    top_albums: tuple[AlbumEntry, ...]
    top_tracks: tuple[TrackEntry, ...]
    most_complete_albums: tuple[AlbumEntry, ...]
    monthly: tuple[MonthEra, ...]
    by_weekday: tuple[tuple[str, int], ...]
    by_hour: tuple[tuple[int, int], ...]
    new_artists: int
    returning_artists: int
    yearly_history: tuple[YearSummary, ...]
    sources: tuple[SourceSummary, ...] = ()
    devices: tuple[DeviceSummary, ...] = ()


def track_identity(listen: Listen) -> tuple[str, ...]:
    """Track identity: file path, else MusicBrainz recording ID, else normalized names."""
    if listen.file_path is not None:
        return ("file", listen.file_path)
    if listen.recording_mbid is not None:
        return ("mbid", listen.recording_mbid.lower())
    return ("names", ln_names.name_key(listen.artist), ln_names.name_key(listen.track))


def album_identity(listen: Listen) -> tuple[str, ...] | None:
    """Album identity collapsing compilations by folder or catalog ID."""
    if listen.album is None:
        return None
    if listen.file_path is not None:
        return (
            "file",
            os.path.dirname(listen.file_path),
            ln_names.name_key(listen.album),
        )
    if listen.catalog_id is not None and listen.catalog_provider in (
        None,
        "apple_music",
    ):
        return ("catalog", listen.catalog_id)
    return ("names", ln_names.name_key(listen.artist), ln_names.name_key(listen.album))


def filter_listens(
    listens: Sequence[Listen],
    *,
    start: datetime.date | None = None,
    end: datetime.date | None = None,
    tz: datetime.tzinfo | None = None,
) -> tuple[Listen, ...]:
    """Keep listens whose local date falls within inclusive `[start, end]`."""
    out: list[Listen] = []
    for listen in listens:
        day = datetime.datetime.fromtimestamp(listen.effective_ts, tz=tz).date()
        if start is not None and day < start:
            continue
        if end is not None and day > end:
            continue
        out.append(listen)
    return tuple(out)


def _longest_streak(days: Sequence[datetime.date]) -> int:
    """Length in days of the longest consecutive listening streak."""
    ordered = sorted(set(days))
    if not ordered:
        return 0
    best = 1
    run = 1
    for prev, curr in zip(ordered, ordered[1:], strict=False):
        if (curr - prev).days == 1:
            run += 1
            best = max(best, run)
        else:
            run = 1
    return best


def _sort_key(
    rank_by: RankBy, listens: int, seconds: int, label: str
) -> tuple[int, int, str]:
    """Primary descending count/time key with deterministic tie-breaking."""
    if rank_by == "time":
        return (-seconds, -listens, label.casefold())
    return (-listens, -seconds, label.casefold())


def _pick_persona(
    listens: Sequence[Listen],
    by_hour: Counter[int],
    top_tracks: Sequence[TrackEntry],
    albums: Sequence[AlbumEntry],
) -> Persona:
    """Choose one transparent Persona label backed by exact observed ratios."""
    total = len(listens)
    if by_hour:
        night_plays = sum(by_hour[h] for h in NIGHT_HOURS)
        if night_plays / total >= 0.35:
            pct = round(100 * night_plays / total)
            return Persona(
                "Night Owl", f"{pct}% of your listens happened between 10 PM and 4 AM."
            )
    top5_plays = sum(t.listens for t in top_tracks[:5])
    if total >= 5 and top_tracks[0].listens >= 2 and top5_plays / total >= 0.50:
        pct = round(100 * top5_plays / total)
        return Persona(
            "Repeat Devotee", f"Your top 5 tracks accounted for {pct}% of all plays."
        )
    if albums and max(a.distinct_tracks for a in albums) >= 6:
        best = max(albums, key=lambda a: a.distinct_tracks)
        return Persona(
            "Album Listener",
            f"You played {best.distinct_tracks} distinct tracks from {best.album}.",
        )
    unique_tracks = len({track_identity(r) for r in listens})
    pct = round(100 * unique_tracks / total)
    return Persona("Explorer", f"{pct}% of your listens were unique tracks.")


def _yearly_history(
    all_listens: Sequence[Listen], tz: datetime.tzinfo | None
) -> tuple[YearSummary, ...]:
    """Per-year totals for the Time Machine when the store spans more than one year."""
    by_year: dict[int, list[Listen]] = defaultdict(list)
    for item in all_listens:
        year = datetime.datetime.fromtimestamp(item.effective_ts, tz=tz).year
        by_year[year].append(item)
    if len(by_year) < 2:
        return ()
    summaries: list[YearSummary] = []
    for year in sorted(by_year):
        items = by_year[year]
        artist_counts = Counter(r.artist for r in items)
        top_artist = sorted(
            artist_counts.items(), key=lambda kv: (-kv[1], kv[0].casefold())
        )[0][0]
        summaries.append(
            YearSummary(
                year=year,
                listens=len(items),
                seconds=sum(r.duration_seconds for r in items),
                top_artist=top_artist,
            )
        )
    return tuple(summaries)


def _artist_cards(
    listens: Sequence[Listen],
    dates: Sequence[datetime.date],
    rank_by: RankBy,
    top_n: int,
) -> tuple[ArtistCard, ...]:
    """Build Top Artist trading cards."""
    grouped: dict[str, list[tuple[Listen, datetime.date]]] = defaultdict(list)
    for item, day in zip(listens, dates, strict=True):
        grouped[ln_names.artist_key(item.artist)].append((item, day))
    cards: list[ArtistCard] = []
    for rows in grouped.values():
        display = Counter(r.artist for r, _ in rows).most_common(1)[0][0]
        track_counts = Counter(r.track for r, _ in rows)
        top_track = sorted(
            track_counts.items(), key=lambda kv: (-kv[1], kv[0].casefold())
        )[0][0]
        months = Counter(f"{d.year:04d}-{d.month:02d}" for _, d in rows)
        timed_days = [d for r, d in rows if r.timed and r.listened_at is not None]
        cards.append(
            ArtistCard(
                artist=display,
                listens=len(rows),
                seconds=sum(r.duration_seconds for r, _ in rows),
                distinct_days=len(set(timed_days)),
                first_heard_date=min(timed_days).isoformat() if timed_days else None,
                top_track=top_track,
                monthly_counts=tuple(sorted(months.items())),
            )
        )
    cards.sort(key=lambda c: _sort_key(rank_by, c.listens, c.seconds, c.artist))
    return tuple(cards[:top_n])


def _album_entries(
    listens: Sequence[Listen], rank_by: RankBy
) -> tuple[AlbumEntry, ...]:
    """Aggregate all albums using compilation-aware `album_identity`."""
    grouped: dict[tuple[str, ...], list[Listen]] = defaultdict(list)
    for item in listens:
        key = album_identity(item)
        if key is not None:
            grouped[key].append(item)
    entries: list[AlbumEntry] = []
    for rows in grouped.values():
        album_name = Counter(r.album for r in rows if r.album is not None).most_common(
            1
        )[0][0]
        artists = {ln_names.artist_key(r.artist): r.artist for r in rows}
        artist_label = (
            "Various Artists"
            if len(artists) > 2
            else Counter(r.artist for r in rows).most_common(1)[0][0]
        )
        entries.append(
            AlbumEntry(
                album=album_name,
                artist=artist_label,
                listens=len(rows),
                seconds=sum(r.duration_seconds for r in rows),
                distinct_tracks=len({track_identity(r) for r in rows}),
            )
        )
    entries.sort(key=lambda a: _sort_key(rank_by, a.listens, a.seconds, a.album))
    return tuple(entries)


def _track_entries(
    listens: Sequence[Listen], rank_by: RankBy, top_n: int
) -> tuple[TrackEntry, ...]:
    """Aggregate tracks using `track_identity`."""
    grouped: dict[tuple[str, ...], list[Listen]] = defaultdict(list)
    for item in listens:
        grouped[track_identity(item)].append(item)
    entries: list[TrackEntry] = []
    for rows in grouped.values():
        newest = rows[-1]
        entries.append(
            TrackEntry(
                track=newest.track,
                artist=newest.artist,
                album=newest.album,
                listens=len(rows),
                seconds=sum(r.duration_seconds for r in rows),
            )
        )
    entries.sort(key=lambda t: _sort_key(rank_by, t.listens, t.seconds, t.track))
    return tuple(entries[:top_n])


def _monthly_eras(
    listens: Sequence[Listen], dates: Sequence[datetime.date]
) -> tuple[MonthEra, ...]:
    """Monthly breakdown showing #1 artist and #1 track per YYYY-MM."""
    grouped: dict[str, list[Listen]] = defaultdict(list)
    for item, day in zip(listens, dates, strict=True):
        grouped[f"{day.year:04d}-{day.month:02d}"].append(item)
    eras: list[MonthEra] = []
    for month in sorted(grouped):
        rows = grouped[month]
        top_artist = sorted(
            Counter(r.artist for r in rows).items(),
            key=lambda kv: (-kv[1], kv[0].casefold()),
        )[0][0]
        top_track = sorted(
            Counter(r.track for r in rows).items(),
            key=lambda kv: (-kv[1], kv[0].casefold()),
        )[0][0]
        eras.append(
            MonthEra(
                month=month,
                listens=len(rows),
                seconds=sum(r.duration_seconds for r in rows),
                top_artist=top_artist,
                top_track=top_track,
            )
        )
    return tuple(eras)


def _moment(day: datetime.date, listen: Listen) -> TrackMoment:
    """Build a `TrackMoment` from a timed listen and its local date."""
    return TrackMoment(day.isoformat(), listen.artist, listen.track, listen.album)


def build_recap(
    listens: Sequence[Listen],
    *,
    period_label: str,
    all_listens: Sequence[Listen] | None = None,
    rank_by: RankBy = "count",
    top_n: int = 10,
    tz: datetime.tzinfo | None = None,
) -> RecapReport | None:
    """Build a complete `RecapReport` for `listens`, or None when `listens` is empty."""
    if not listens:
        return None
    ordered = sorted(listens, key=lambda r: (r.effective_ts, not r.timed, r.source))
    to_dt = datetime.datetime.fromtimestamp
    dates = [to_dt(r.effective_ts, tz=tz).date() for r in ordered]
    timed = [r for r in ordered if r.timed and r.listened_at is not None]
    timed_stamps = [to_dt(r.effective_ts, tz=tz) for r in timed]
    timed_dates = [dt.date() for dt in timed_stamps]
    day_counts = Counter(d.isoformat() for d in timed_dates)
    busiest = (
        sorted(day_counts.items(), key=lambda kv: (-kv[1], kv[0]))[0]
        if day_counts
        else None
    )
    weekday_counts = Counter(dt.weekday() for dt in timed_stamps)
    hour_counts = Counter(dt.hour for dt in timed_stamps)

    top_artists = _artist_cards(ordered, dates, rank_by, top_n)
    all_albums = _album_entries(ordered, rank_by)
    top_tracks = _track_entries(ordered, rank_by, top_n)
    complete_albums = tuple(
        sorted(
            all_albums,
            key=lambda a: (-a.distinct_tracks, -a.listens, a.album.casefold()),
        )[:top_n]
    )

    first_ts = ordered[0].effective_ts
    prior_artists = {
        ln_names.artist_key(r.artist)
        for r in (all_listens or ())
        if r.effective_ts < first_ts
    }
    period_artists = {ln_names.artist_key(r.artist) for r in ordered}
    returning = len(period_artists & prior_artists)
    new_count = len(period_artists) - returning
    intro = _moment(timed_dates[0], timed[0]) if timed else None
    closing = _moment(timed_dates[-1], timed[-1]) if timed else None

    return RecapReport(
        period=period_label,
        rank_by=rank_by,
        total_listens=len(ordered),
        total_seconds=sum(r.duration_seconds for r in ordered),
        distinct_artists=len(period_artists),
        distinct_albums=len(all_albums),
        distinct_tracks=len({track_identity(r) for r in ordered}),
        active_days=len(day_counts),
        longest_streak_days=_longest_streak(timed_dates),
        busiest_day=busiest,
        intro_track=intro,
        closing_track=closing,
        persona=_pick_persona(ordered, hour_counts, top_tracks, all_albums),
        top_artists=top_artists,
        top_albums=all_albums[:top_n],
        top_tracks=top_tracks,
        most_complete_albums=complete_albums,
        monthly=_monthly_eras(ordered, dates),
        by_weekday=tuple((DAY_NAMES[i], weekday_counts[i]) for i in range(7)),
        by_hour=tuple((h, hour_counts[h]) for h in range(24)),
        new_artists=new_count,
        returning_artists=returning,
        yearly_history=_yearly_history(all_listens or ordered, tz),
        sources=source_summaries(ordered),
        devices=device_summaries(ordered),
    )
