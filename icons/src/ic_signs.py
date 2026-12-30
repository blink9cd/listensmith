"""The corner-badge signs for the badged listensmith apps.

Each sign is drawn in the tile's `channel` color, centered at the origin, to sit inside
the badge disc `ic_art.badge` places in the lower-right corner.

Entry point assumptions: imported by `ic_art`, with this folder on ``sys.path``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Final, Literal

#: The listensmith family's apps, each wearing a corner badge with its own sign.
Badged = Literal["apple-music", "monitor", "relay", "launcher", "podcasts", "tray"]
BADGED_APPS: Final[tuple[Badged, ...]] = (
    "apple-music",
    "monitor",
    "relay",
    "launcher",
    "podcasts",
    "tray",
)

#: The launcher badge's gear sign: 8 teeth around an open hub, drawn in the channel color.
GEAR_TEETH: Final = 8
GEAR_TOOTH_WIDTH: Final = 22
GEAR_TOOTH_RADIUS: Final = 5
GEAR_TOOTH_INNER: Final = 48
GEAR_TOOTH_OUTER: Final = 76
GEAR_HUB_RADIUS: Final = 40
GEAR_HUB_STROKE: Final = 32


def num(value: float) -> str:
    """A coordinate written compactly: two decimals at most, no trailing zeros."""
    return f"{value:.2f}".rstrip("0").rstrip(".")


def _gear_sign(channel: str) -> str:
    """An eight-tooth gear with an open hub, in `channel` around the badge's center."""
    left = num(-GEAR_TOOTH_WIDTH / 2)
    height = GEAR_TOOTH_OUTER - GEAR_TOOTH_INNER
    teeth = "".join(
        f'<rect x="{left}" y="{-GEAR_TOOTH_OUTER}" width="{GEAR_TOOTH_WIDTH}" '
        f'height="{height}" rx="{GEAR_TOOTH_RADIUS}" '
        f'transform="rotate({num(360 / GEAR_TEETH * index)})"/>'
        for index in range(GEAR_TEETH)
    )
    return (
        f'<g fill="{channel}">{teeth}</g>'
        f'<circle r="{GEAR_HUB_RADIUS}" fill="none" stroke="{channel}" '
        f'stroke-width="{GEAR_HUB_STROKE}"/>'
    )


def _monitor_sign(channel: str) -> str:
    """A ring around a dot, in `channel`."""
    return (
        f'<circle r="56" fill="none" stroke="{channel}" stroke-width="20"/>'
        f'<circle r="20" fill="{channel}"/>'
    )


def _relay_sign(channel: str) -> str:
    """A dot sending out two arcs each way, in `channel`."""
    return (
        f'<circle r="18" fill="{channel}"/>'
        f'<g fill="none" stroke="{channel}" stroke-width="18" stroke-linecap="round">'
        '<path d="M40 -42 A58 58 0 0 1 40 42"/><path d="M-40 -42 A58 58 0 0 0 -40 42"/>'
        '<path d="M74 -70 A100 100 0 0 1 74 70"/><path d="M-74 -70 A100 100 0 0 0 -74 70"/></g>'
    )


def _podcasts_sign(channel: str) -> str:
    """The Apple Podcasts broadcast tower, in `channel` around the badge's center."""
    return (
        f'<circle cx="0" cy="-10" r="18" fill="{channel}"/>'
        f'<path d="M-11 22 L-19 72 Q0 80 19 72 L11 22 Q0 16 -11 22 Z" fill="{channel}"/>'
        f'<g fill="none" stroke="{channel}" stroke-width="14" stroke-linecap="round">'
        '<path d="M-34.4 14.1 A42 42 0 1 1 34.4 14.1"/>'
        '<path d="M-59.0 31.3 A72 72 0 1 1 59.0 31.3"/></g>'
    )


def _apple_music_sign(channel: str) -> str:
    """Beamed eighth notes for the Apple Music adapter, in `channel`."""
    return (
        f'<g fill="{channel}">'
        '<path d="M-24 -52 L54 -68 L54 -36 L-24 -20 Z"/>'
        '<rect x="-24" y="-52" width="16" height="92" rx="4"/>'
        '<rect x="38" y="-68" width="16" height="92" rx="4"/>'
        '<ellipse cx="-32" cy="42" rx="24" ry="18" transform="rotate(-18 -32 42)"/>'
        '<ellipse cx="30" cy="26" rx="24" ry="18" transform="rotate(-18 30 26)"/></g>'
    )


_SIGNS: Final[dict[Badged, Callable[[str], str]]] = {
    "apple-music": _apple_music_sign,
    "monitor": _monitor_sign,
    "relay": _relay_sign,
    "launcher": _gear_sign,
    "podcasts": _podcasts_sign,
    "tray": _monitor_sign,
}


def sign(app: Badged, channel: str) -> str:
    """The app's sign, drawn in `channel` around the badge's center."""
    return _SIGNS[app](channel)
