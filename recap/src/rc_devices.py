"""Source and device label/summary aggregation for `listensmith recap`.

Groups listens by player source (`submission_client` / reconciled sync source) and by
optional device metadata (`device_type`, `device`) for inclusion in `RecapReport`.

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from rc_read import Listen

SOURCE_LABELS: Final[dict[str, str]] = {
    "scrobbler": "Mac (Apple Music)",
    "iphone_sync": "iPhone (Finder Sync)",
    "listensmith-spotify": "Spotify",
    "listensmith-ytm": "YouTube Music",
    "listensmith-ytm-chrome": "YouTube Music",
    "listensmith-windows": "Windows",
    "podcasts_adapter": "Apple Podcasts",
    "listensmith_import_spotify": "Spotify (Imported)",
    "listensmith_import_lastfm": "Last.fm (Imported)",
    "listensmith_import_apple_music": "Apple Music (Imported)",
    "listensmith_import_ytm": "YouTube Music (Imported)",
}

DEVICE_TYPE_LABELS: Final[dict[str, str]] = {
    "desktop": "Desktop",
    "laptop": "Laptop",
    "phone": "Phone",
    "tablet": "Tablet",
    "other": "Other",
}

UNSPECIFIED_DEVICE_LABEL: Final = "Unspecified"


@dataclass(frozen=True)
class SourceSummary:
    """Listening totals for one player source."""

    source: str
    label: str
    listens: int
    seconds: int


@dataclass(frozen=True)
class DeviceSummary:
    """Listening totals for one `(device_type, device)` pair."""

    device_type: str | None
    device: str | None
    label: str
    listens: int
    seconds: int


def source_label(source: str) -> str:
    """Human-readable label for a listen `source`."""
    return SOURCE_LABELS.get(source, source)


def device_label(device_type: str | None, device: str | None) -> str:
    """Human-readable label for a `(device_type, device)` pair."""
    type_label = (
        DEVICE_TYPE_LABELS.get(device_type, device_type)
        if device_type is not None
        else None
    )
    if device is not None and type_label is not None:
        return f"{device} ({type_label})"
    if type_label is not None:
        return type_label
    if device is not None:
        return device
    return UNSPECIFIED_DEVICE_LABEL


def source_summaries(listens: Sequence[Listen]) -> tuple[SourceSummary, ...]:
    """Aggregate listens and seconds per player source."""
    grouped: dict[str, list[Listen]] = defaultdict(list)
    for item in listens:
        grouped[item.source].append(item)
    summaries = [
        SourceSummary(
            src, source_label(src), len(rows), sum(r.duration_seconds for r in rows)
        )
        for src, rows in grouped.items()
    ]
    summaries.sort(key=lambda s: (-s.listens, -s.seconds, s.label.casefold()))
    return tuple(summaries)


def device_summaries(listens: Sequence[Listen]) -> tuple[DeviceSummary, ...]:
    """Aggregate listens and seconds per device when any listen has device metadata."""
    if not any(r.device is not None or r.device_type is not None for r in listens):
        return ()
    grouped: dict[tuple[str | None, str | None], list[Listen]] = defaultdict(list)
    for item in listens:
        grouped[(item.device_type, item.device)].append(item)
    summaries = [
        DeviceSummary(
            device_type=dtype,
            device=dev,
            label=device_label(dtype, dev),
            listens=len(rows),
            seconds=sum(r.duration_seconds for r in rows),
        )
        for (dtype, dev), rows in grouped.items()
    ]
    summaries.sort(key=lambda d: (-d.listens, -d.seconds, d.label.casefold()))
    return tuple(summaries)
