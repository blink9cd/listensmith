"""Shared immutable data types for `listensmith compare` and its visual renderers.

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

TASTE_CARD_FORMAT: Final = "listensmith.taste-card.v1"


@dataclass(frozen=True)
class CardArtist:
    """One ranked artist entry in a privacy-safe taste card."""

    artist: str
    plays: int


@dataclass(frozen=True)
class CardAlbum:
    """One ranked album entry in a privacy-safe taste card."""

    artist: str
    album: str
    plays: int


@dataclass(frozen=True)
class CardTrack:
    """One ranked track entry in a privacy-safe taste card."""

    artist: str
    track: str
    plays: int


@dataclass(frozen=True)
class TasteCard:
    """Privacy-safe listening summary (counts only; no timestamps, paths, or devices)."""

    label: str
    total_plays: int
    artists: tuple[CardArtist, ...]
    albums: tuple[CardAlbum, ...]
    tracks: tuple[CardTrack, ...]

    def to_dict(self) -> dict[str, object]:
        """Serialize this taste card to a JSON-compatible dictionary."""
        return {
            "format": TASTE_CARD_FORMAT,
            "label": self.label,
            "total_plays": self.total_plays,
            "artists": [{"artist": a.artist, "plays": a.plays} for a in self.artists],
            "albums": [
                {"artist": a.artist, "album": a.album, "plays": a.plays}
                for a in self.albums
            ],
            "tracks": [
                {"artist": t.artist, "track": t.track, "plays": t.plays}
                for t in self.tracks
            ],
        }


@dataclass(frozen=True)
class SharedArtist:
    """An artist present in both taste cards."""

    artist: str
    left_plays: int
    right_plays: int


@dataclass(frozen=True)
class CompareReport:
    """Result of comparing two taste cards."""

    left_label: str
    right_label: str
    compatibility_pct: float
    tier: str
    shared_count: int
    shared_artists: tuple[SharedArtist, ...]
    recommended_for_left: tuple[CardArtist, ...]
    recommended_for_right: tuple[CardArtist, ...]

    def to_dict(self) -> dict[str, object]:
        """Serialize this comparison report to a JSON-compatible dictionary."""
        return {
            "left_label": self.left_label,
            "right_label": self.right_label,
            "compatibility_pct": self.compatibility_pct,
            "tier": self.tier,
            "shared_count": self.shared_count,
            "shared_artists": [
                {
                    "artist": s.artist,
                    "left_plays": s.left_plays,
                    "right_plays": s.right_plays,
                }
                for s in self.shared_artists
            ],
            "recommended_for_left": [
                {"artist": a.artist, "plays": a.plays}
                for a in self.recommended_for_left
            ],
            "recommended_for_right": [
                {"artist": a.artist, "plays": a.plays}
                for a in self.recommended_for_right
            ],
        }
