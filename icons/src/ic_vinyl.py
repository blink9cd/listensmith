"""albumsmith's sideways copper vinyl record: the subject its app icon crosses behind the hammer.

Drawn upright in the guitar's frame on `ic_art`'s 1024 grid as a foreshortened 3/4 ellipse
with a machined 3D rim, partial top and bottom groove arcs, a recessed center label cut in
the ground's ink, an inner copper label ring (full detail only), and a copper spindle hole.
Kept apart from `ic_art`, which imports it, so `ic_art` stays under the file-length cap;
it imports nothing of this tool's.

Entry point assumptions: imported, with this folder on ``sys.path``.
"""

from __future__ import annotations

import math
from typing import Final

#: Vertical center and radii of the foreshortened vinyl platter on the 1024 grid.
VINYL_CY: Final = -16.0
VINYL_RX: Final = 106.0
VINYL_RY: Final = 384.0
#: Machined 3D edge behind the right rim: offset shadow disc and darker copper bevel.
RIM_BEVEL_COLOR: Final = "#8a4220"
RIM_BEVEL_OFFSET: Final = (22.0, 6.0)
RIM_SHADOW_OFFSET: Final = (9.0, 2.0)
RIM_SHADOW_OPACITY: Final = ".74"
#: Specular highlight arc along the upper-left rim (full detail only).
SHEEN_COLOR: Final = "#fff"
SHEEN_STROKE: Final = 6
SHEEN_OPACITY: Final = ".28"
#: Center label ellipse radii (full, small) and opacity, cut in the ground's ink.
LABEL_RX: Final = (44, 45)
LABEL_RY: Final = (146, 150)
LABEL_OPACITY: Final = ".95"
#: Inner copper ring inside the center label (full detail only).
INNER_RING_RX: Final = 31
INNER_RING_RY: Final = 108
INNER_RING_STROKE: Final = 9
INNER_RING_OPACITY: Final = ".82"
#: Copper spindle hole radii in the center of the label.
SPINDLE_RX: Final = 12
SPINDLE_RY: Final = 38
#: Full-detail partial groove arcs: (rx, ry, start_deg, end_deg, stroke_width, opacity).
FULL_GROOVES: Final[tuple[tuple[float, float, float, float, int, str], ...]] = (
    (84.0, 330.0, 204.0, 336.0, 11, ".64"),
    (84.0, 330.0, 24.0, 156.0, 11, ".64"),
    (64.0, 266.0, 214.0, 326.0, 9, ".52"),
    (64.0, 266.0, 34.0, 146.0, 9, ".52"),
)
#: Small-detail bolder groove arcs so grooves stay legible at 32 pixels.
SMALL_GROOVES: Final[tuple[tuple[float, float, float, float, int, str], ...]] = (
    (78.0, 296.0, 210.0, 330.0, 14, ".6"),
    (78.0, 296.0, 30.0, 150.0, 14, ".6"),
)


def ellipse_arc_path(
    cx: float, cy: float, rx: float, ry: float, deg_start: float, deg_end: float
) -> str:
    """SVG path for an elliptical arc from *deg_start* to *deg_end* clockwise."""
    a1 = math.radians(deg_start)
    a2 = math.radians(deg_end)
    x1 = cx + rx * math.cos(a1)
    y1 = cy + ry * math.sin(a1)
    x2 = cx + rx * math.cos(a2)
    y2 = cy + ry * math.sin(a2)
    large = 1 if (deg_end - deg_start) % 360 > 180 else 0
    return f"M{x1:.1f} {y1:.1f} A{rx:.1f} {ry:.1f} 0 {large} 1 {x2:.1f} {y2:.1f}"


def sideways_vinyl(ink: str, *, small: bool) -> str:
    """The foreshortened copper vinyl record, upright, its grooves and label cut in *ink*."""
    cy = VINYL_CY
    rx = VINYL_RX
    ry = VINYL_RY
    rim = (
        f'<ellipse cx="{RIM_BEVEL_OFFSET[0]:.0f}" cy="{cy + RIM_BEVEL_OFFSET[1]:.0f}" '
        f'rx="{rx:.0f}" ry="{ry:.0f}" fill="{RIM_BEVEL_COLOR}"/>'
        f'<ellipse cx="{RIM_SHADOW_OFFSET[0]:.0f}" cy="{cy + RIM_SHADOW_OFFSET[1]:.0f}" '
        f'rx="{rx:.0f}" ry="{ry:.0f}" fill="{ink}" opacity="{RIM_SHADOW_OPACITY}"/>'
    )
    groove_spec = SMALL_GROOVES if small else FULL_GROOVES
    grooves = "".join(
        f'<path class="groove" d="{ellipse_arc_path(0.0, cy, grx, gry, start, end)}" '
        f'fill="none" stroke="{ink}" stroke-width="{width}" '
        f'stroke-linecap="round" opacity="{opacity}"/>'
        for grx, gry, start, end, width, opacity in groove_spec
    )
    sheen = (
        ""
        if small
        else (
            f'<path class="sheen" d="{ellipse_arc_path(0.0, cy, 98.0, 368.0, 220.0, 294.0)}" '
            f'fill="none" stroke="{SHEEN_COLOR}" stroke-width="{SHEEN_STROKE}" '
            f'stroke-linecap="round" opacity="{SHEEN_OPACITY}"/>'
        )
    )
    inner_ring = (
        ""
        if small
        else (
            f'<ellipse class="label-ring" cx="0" cy="{cy:.0f}" rx="{INNER_RING_RX}" '
            f'ry="{INNER_RING_RY}" fill="none" stroke="url(#copper)" '
            f'stroke-width="{INNER_RING_STROKE}" opacity="{INNER_RING_OPACITY}"/>'
        )
    )
    return (
        f'<g class="vinyl">{rim}'
        f'<ellipse cx="0" cy="{cy:.0f}" rx="{rx:.0f}" ry="{ry:.0f}" fill="url(#copper)"/>'
        f"{grooves}{sheen}"
        f'<ellipse class="label" cx="0" cy="{cy:.0f}" rx="{LABEL_RX[int(small)]}" '
        f'ry="{LABEL_RY[int(small)]}" fill="{ink}" opacity="{LABEL_OPACITY}"/>'
        f"{inner_ring}"
        f'<ellipse class="spindle" cx="0" cy="{cy:.0f}" rx="{SPINDLE_RX}" '
        f'ry="{SPINDLE_RY}" fill="url(#copper)"/></g>'
    )
