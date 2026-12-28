"""Frozen report dataclasses for `listensmith insights` discovery analytics.

Entry point assumptions: imported only, with `insights/src` on `sys.path`.
"""

from __future__ import annotations

import dataclasses
import datetime
from dataclasses import dataclass


def _serialize(value: object) -> object:
    """Convert dataclasses, dates, and tuples into JSON-compatible primitives."""
    if isinstance(value, datetime.date):
        return value.isoformat()
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {
            f.name: _serialize(getattr(value, f.name))
            for f in dataclasses.fields(value)
        }
    if isinstance(value, tuple):
        return [_serialize(item) for item in value]
    return value


class _JsonRecord:
    """Mixin providing JSON-compatible `to_dict()` for frozen dataclasses."""

    def to_dict(self) -> dict[str, object]:
        """Serialize this record recursively to a JSON-compatible dictionary."""
        assert dataclasses.is_dataclass(self) and not isinstance(self, type)
        return {
            f.name: _serialize(getattr(self, f.name)) for f in dataclasses.fields(self)
        }


@dataclass(frozen=True)
class RankedCount(_JsonRecord):
    """One ranked label and its play count."""

    name: str
    plays: int


@dataclass(frozen=True)
class RankedTrack(_JsonRecord):
    """One ranked artist/track pair and its play count."""

    artist: str
    track: str
    plays: int


@dataclass(frozen=True)
class OnThisDayYear(_JsonRecord):
    """Summary of counted plays on a calendar month/day in one year."""

    year: int
    total_plays: int
    top_artists: tuple[RankedCount, ...]
    top_tracks: tuple[RankedTrack, ...]


@dataclass(frozen=True)
class OnThisDayReport(_JsonRecord):
    """Anniversary report across years for a target calendar date."""

    month: int
    day: int
    target_year: int
    years: tuple[OnThisDayYear, ...]


@dataclass(frozen=True)
class ForgottenArtist(_JsonRecord):
    """A high-play artist that has been quiet past the configured threshold."""

    artist: str
    lifetime_plays: int
    last_played_date: datetime.date
    days_since: int


@dataclass(frozen=True)
class ForgottenAlbum(_JsonRecord):
    """A high-play album that has been quiet past the configured threshold."""

    artist: str
    album: str
    lifetime_plays: int
    last_played_date: datetime.date
    days_since: int


@dataclass(frozen=True)
class ForgottenReport(_JsonRecord):
    """Rediscovery report of forgotten favorite artists and albums."""

    reference_date: datetime.date
    quiet_days: int
    min_plays: int
    artists: tuple[ForgottenArtist, ...]
    albums: tuple[ForgottenAlbum, ...]


@dataclass(frozen=True)
class AlbumSessionSummary(_JsonRecord):
    """Aggregated qualifying full-album sessions for one album."""

    artist: str
    album: str
    sessions: int
    total_plays: int


@dataclass(frozen=True)
class AlbumSessionsReport(_JsonRecord):
    """Album-listening behavior report comparing full sessions to all plays."""

    total_counted_plays: int
    session_plays: int
    session_share: float
    session_count: int
    style_label: str
    top_albums: tuple[AlbumSessionSummary, ...]


@dataclass(frozen=True)
class SkippedTrack(_JsonRecord):
    """Skip-rate summary for one track meeting the minimum attempt threshold."""

    artist: str
    track: str
    attempts: int
    skips: int
    skip_rate: float
    avg_skip_seconds: float


@dataclass(frozen=True)
class SkippedArtist(_JsonRecord):
    """Skip-rate summary for one artist meeting the minimum attempt threshold."""

    artist: str
    attempts: int
    skips: int
    skip_rate: float
    avg_skip_seconds: float


@dataclass(frozen=True)
class SkipReport(_JsonRecord):
    """Overall and per-item skip analytics across locally measured plays."""

    measured_plays: int
    skipped_plays: int
    overall_skip_rate: float
    avg_skip_seconds: float
    top_skipped_tracks: tuple[SkippedTrack, ...]
    top_skipped_artists: tuple[SkippedArtist, ...]
