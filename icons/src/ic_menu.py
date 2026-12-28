"""The unbadged apps' menu icons: each app icon's crossed hammer and subject as a line glyph.

A tray-style glyph in the one ink of a template image (the system reads only its alpha):
the hammer leaning left in front, the app's subject leaning right behind it, crossed at
the app icon's angle (`ic_art.TILT_DEG`). lyricsmith crosses the original hammer with its
ribbon microphone; tagsmith (symmetric tag with hole and two ridges) and albumsmith
(symmetric slender sideways vinyl with solid label) use the balanced symmetric hammer so
both tools cross cleanly through their midpoints. Where the hammer crosses the subject,
the subject is cut back by a clear gap mask.

Entry point assumptions: imported, with this folder on ``sys.path``.
"""

from __future__ import annotations

import math
from typing import Final

import ic_art

#: The one dark ink a template image is drawn in, and the line width every part shares:
#: about 1 pixel at 16 pixels and 2 at 32 and 36, in a frame about 130 units square.
MENU_INK: Final = "#000"
MENU_LINE: Final = 7.5
#: The clear gap either side of the hammer's handle where it crosses the stem, and the
#: clear margin around the whole glyph, both in glyph units.
MENU_GAP: Final = 4
#: Slightly wider separation gap used by the symmetric-X glyphs (tagsmith, albumsmith).
SYMMETRIC_GAP: Final = 5.0
MENU_PAD: Final = 2

#: The original hammer (used by lyricsmith): flat face at left tapering to peen at right.
HEAD_LEFT: Final = -21
HEAD_RIGHT: Final = 25
HEAD_TOP: Final = -57
HEAD_BOTTOM: Final = -40
HEAD_FACE_ROUND: Final = 2
HEAD_TAPER_X: Final = 5
HEAD_PEEN_INSET: Final = 5
HANDLE_TOP: Final = -40
HANDLE_BOTTOM: Final = 26

#: The balanced symmetric hammer (used by tagsmith and albumsmith): longer handle so the
#: head sits clear above the crossing and both tools cross at their geometric midpoints.
SYM_HEAD_LEFT: Final = -20.0
SYM_HEAD_RIGHT: Final = 24.0
SYM_HEAD_TOP: Final = -52.0
SYM_HEAD_BOTTOM: Final = -36.0
SYM_HEAD_TAPER_X: Final = 5.0
SYM_HEAD_PEEN_INSET: Final = 4.5
SYM_HANDLE_TOP: Final = -36.0
SYM_HANDLE_BOTTOM: Final = 48.0

#: The microphone (lyricsmith), upright, its stem through the origin.
GRILLE_WIDTH: Final = 19
GRILLE_TOP: Final = -68
GRILLE_BOTTOM: Final = -36
YOKE_CLEAR: Final = 4
YOKE_TOP: Final = -44
YOKE_FOOT: Final = -26
YOKE_BEND: Final = 8
STEM_BOTTOM: Final = 24

#: The symmetric price tag (tagsmith TS3), upright, centered on the 50/50 X origin:
#: outline, solid hole near the point, and two clean ridges in the lower half.
TAG_TOP: Final = -52.0
TAG_SHOULDER: Final = -37.0
TAG_HALF: Final = 15.5
TAG_FOOT: Final = 48.0
TAG_FOOT_ROUND: Final = 5.0
TAG_HOLE_Y: Final = -31.0
TAG_HOLE_RADIUS: Final = 4.0
TAG_RIDGE_HALF: Final = 6.0
TAG_RIDGE_YS: Final = (23.0, 34.0)
TAG_RIDGE_STROKE: Final = 5.5

#: The symmetric slender sideways vinyl (albumsmith X1), upright, centered on the origin.
VINYL_RX: Final = 15.0
VINYL_RY: Final = 52.0
VINYL_LABEL_RX: Final = 5.5
VINYL_LABEL_RY: Final = 17.0

#: The file this module's SVG note sends its reader to, and the gap mask's id.
_SOURCE: Final = "ic_menu.py"
_GAP_MASK: Final = "handle-gap"


def rounded_rect_path(
    left: float, top: float, width: float, height: float, radius: float
) -> str:
    """A rounded rectangle as one closed subpath, its radius clamped to a full round end."""
    num = ic_art.num
    r = min(radius, width / 2, height / 2)
    right, bottom = left + width, top + height
    arc = f"A{num(r)} {num(r)} 0 0 1"
    return (
        f"M{num(left + r)} {num(top)} H{num(right - r)} {arc} {num(right)} {num(top + r)} "
        f"V{num(bottom - r)} {arc} {num(right - r)} {num(bottom)} H{num(left + r)} "
        f"{arc} {num(left)} {num(bottom - r)} V{num(top + r)} {arc} {num(left + r)} {num(top)} Z"
    )


def _line_attributes() -> str:
    """The stroke every part of the glyph shares: one ink, one width, round ends."""
    return (
        f'fill="none" stroke="{MENU_INK}" stroke-width="{MENU_LINE}" '
        'stroke-linecap="round" stroke-linejoin="round"'
    )


def _head_path() -> str:
    """The original hammer head's outline: flat face with rounded corners, tapered peen."""
    r, taper = HEAD_FACE_ROUND, HEAD_TAPER_X
    return (
        f"M{HEAD_LEFT + r} {HEAD_TOP} H{taper} L{HEAD_RIGHT} {HEAD_TOP + HEAD_PEEN_INSET} "
        f"V{HEAD_BOTTOM - HEAD_PEEN_INSET} L{taper} {HEAD_BOTTOM} H{HEAD_LEFT + r} "
        f"Q{HEAD_LEFT} {HEAD_BOTTOM} {HEAD_LEFT} {HEAD_BOTTOM - r} V{HEAD_TOP + r} "
        f"Q{HEAD_LEFT} {HEAD_TOP} {HEAD_LEFT + r} {HEAD_TOP} Z"
    )


def _sym_head_path() -> str:
    """The symmetric hammer head's outline, positioned clear above the 50/50 crossing."""
    num = ic_art.num
    r, taper = HEAD_FACE_ROUND, SYM_HEAD_TAPER_X
    return (
        f"M{num(SYM_HEAD_LEFT + r)} {num(SYM_HEAD_TOP)} H{num(taper)} "
        f"L{num(SYM_HEAD_RIGHT)} {num(SYM_HEAD_TOP + SYM_HEAD_PEEN_INSET)} "
        f"V{num(SYM_HEAD_BOTTOM - SYM_HEAD_PEEN_INSET)} L{num(taper)} {num(SYM_HEAD_BOTTOM)} "
        f"H{num(SYM_HEAD_LEFT + r)} Q{num(SYM_HEAD_LEFT)} {num(SYM_HEAD_BOTTOM)} "
        f"{num(SYM_HEAD_LEFT)} {num(SYM_HEAD_BOTTOM - r)} V{num(SYM_HEAD_TOP + r)} "
        f"Q{num(SYM_HEAD_LEFT)} {num(SYM_HEAD_TOP)} {num(SYM_HEAD_LEFT + r)} {num(SYM_HEAD_TOP)} Z"
    )


def _hammer(*, symmetric: bool = False) -> str:
    """The hammer, upright: the head's outline over the handle's single line."""
    if symmetric:
        num = ic_art.num
        return (
            f'<g class="hammer" {_line_attributes()}>'
            f'<path class="head" d="{_sym_head_path()}"/>'
            f'<path class="handle" d="M0 {num(SYM_HANDLE_TOP)} V{num(SYM_HANDLE_BOTTOM)}"/></g>'
        )
    return (
        f'<g class="hammer" {_line_attributes()}><path class="head" d="{_head_path()}"/>'
        f'<path class="handle" d="M0 {HANDLE_TOP} V{HANDLE_BOTTOM}"/></g>'
    )


def _yoke_path() -> str:
    """The yoke: a U whose arms stand `YOKE_CLEAR` outside the grille's outer edge."""
    num = ic_art.num
    arm = GRILLE_WIDTH / 2 + MENU_LINE + YOKE_CLEAR
    bend = YOKE_FOOT - YOKE_BEND
    return (
        f"M{num(-arm)} {YOKE_TOP} V{bend} Q{num(-arm)} {YOKE_FOOT} "
        f"{num(-arm + YOKE_BEND)} {YOKE_FOOT} H{num(arm - YOKE_BEND)} "
        f"Q{num(arm)} {YOKE_FOOT} {num(arm)} {bend} V{YOKE_TOP}"
    )


def _microphone() -> str:
    """The microphone, upright: the grille's outline in its yoke, on the stem's line."""
    grille = rounded_rect_path(
        -GRILLE_WIDTH / 2,
        GRILLE_TOP,
        GRILLE_WIDTH,
        GRILLE_BOTTOM - GRILLE_TOP,
        GRILLE_WIDTH / 2,
    )
    return (
        f'<g class="mic" {_line_attributes()}><path class="grille" d="{grille}"/>'
        f'<path class="yoke" d="{_yoke_path()}"/>'
        f'<path class="stem" d="M0 {YOKE_FOOT} V{STEM_BOTTOM}"/></g>'
    )


def _tag_outline_path() -> str:
    """The symmetric tag's outline: point, straight sides, and rounded foot."""
    num = ic_art.num
    half, r = TAG_HALF, TAG_FOOT_ROUND
    return (
        f"M0 {num(TAG_TOP)} L{num(half)} {num(TAG_SHOULDER)} V{num(TAG_FOOT - r)} "
        f"Q{num(half)} {num(TAG_FOOT)} {num(half - r)} {num(TAG_FOOT)} H{num(r - half)} "
        f"Q{num(-half)} {num(TAG_FOOT)} {num(-half)} {num(TAG_FOOT - r)} "
        f"V{num(TAG_SHOULDER)} Z"
    )


def _tag() -> str:
    """The symmetric tag (TS3), upright: outline, solid hole, and two lower ridges."""
    num = ic_art.num
    ridges = " ".join(
        f"M{num(-TAG_RIDGE_HALF)} {num(y)} H{num(TAG_RIDGE_HALF)}" for y in TAG_RIDGE_YS
    )
    return (
        f'<g class="tag"><path class="outline" d="{_tag_outline_path()}" '
        f'{_line_attributes()}/><circle class="hole" cx="0" cy="{num(TAG_HOLE_Y)}" '
        f'r="{num(TAG_HOLE_RADIUS)}" fill="{MENU_INK}"/>'
        f'<path class="ridges" d="{ridges}" fill="none" stroke="{MENU_INK}" '
        f'stroke-width="{num(TAG_RIDGE_STROKE)}" stroke-linecap="round"/></g>'
    )


def _vinyl() -> str:
    """The symmetric slender sideways vinyl (X1), upright: outline plus solid center label."""
    num = ic_art.num
    return (
        f'<g class="vinyl"><ellipse class="outline" cx="0" cy="0" '
        f'rx="{num(VINYL_RX)}" ry="{num(VINYL_RY)}" {_line_attributes()}/>'
        f'<ellipse class="label" cx="0" cy="0" rx="{num(VINYL_LABEL_RX)}" '
        f'ry="{num(VINYL_LABEL_RY)}" fill="{MENU_INK}"/></g>'
    )


def _gap_mask(view_box: str, *, symmetric: bool = False) -> str:
    """A mask clearing the hammer's crossing over the whole frame."""
    left, top, side, _ = view_box.split()
    num = ic_art.num
    if symmetric:
        gap = MENU_LINE + 2 * SYMMETRIC_GAP
        cut = (
            f'<path d="M0 {num(SYM_HANDLE_TOP)} V{num(SYM_HANDLE_BOTTOM)}" '
            f'stroke="#000" stroke-width="{num(gap)}" stroke-linecap="round"/>'
            f'<path d="{_sym_head_path()}" fill="#000" stroke="#000" '
            f'stroke-width="{num(gap)}" stroke-linejoin="round"/>'
        )
    else:
        gap = MENU_LINE + 2 * MENU_GAP
        cut = (
            f'<path d="M0 {HANDLE_TOP} V{HANDLE_BOTTOM}" stroke="#000" '
            f'stroke-width="{num(gap)}" stroke-linecap="round"/>'
        )
    return (
        f'<defs><mask id="{_GAP_MASK}" maskUnits="userSpaceOnUse" x="{left}" '
        f'y="{top}" width="{side}" height="{side}">'
        f'<rect x="{left}" y="{top}" width="{side}" height="{side}" fill="#fff"/>'
        f'<g transform="rotate({-ic_art.TILT_DEG})">{cut}</g></mask></defs>'
    )


def _tilted(
    points: tuple[tuple[float, float], ...], degrees: float
) -> list[tuple[float, float]]:
    """*points* turned *degrees* about the origin, as SVG's ``rotate`` turns them."""
    turn = math.radians(degrees)
    cos, sin = math.cos(turn), math.sin(turn)
    return [(x * cos - y * sin, x * sin + y * cos) for x, y in points]


def _box_corners(
    left: float, top: float, right: float, bottom: float
) -> tuple[tuple[float, float], ...]:
    """The four corners of a box grown by half a line on every side."""
    half = MENU_LINE / 2
    return tuple(
        (x, y) for x in (left - half, right + half) for y in (top - half, bottom + half)
    )


def _uses_symmetric_hammer(app: ic_art.Unbadged) -> bool:
    """Whether *app* uses the 50/50 symmetric hammer (tagsmith and albumsmith)."""
    return app != "lyricsmith"


def _subject_corners(app: ic_art.Unbadged) -> tuple[tuple[float, float], ...]:
    """The upright corners of `app`'s subject's box, line width included."""
    if app == "lyricsmith":
        arm = GRILLE_WIDTH / 2 + MENU_LINE + YOKE_CLEAR
        return _box_corners(-arm, GRILLE_TOP, arm, STEM_BOTTOM)
    if app == "tagsmith":
        return _box_corners(-TAG_HALF, TAG_TOP, TAG_HALF, TAG_FOOT)
    return _box_corners(-VINYL_RX, -VINYL_RY, VINYL_RX, VINYL_RY)


def menu_extent_points(app: ic_art.Unbadged) -> tuple[tuple[float, float], ...]:
    """The corners of each part's box, line width included, tilted as drawn."""
    if _uses_symmetric_hammer(app):
        hammer = _box_corners(
            SYM_HEAD_LEFT, SYM_HEAD_TOP, SYM_HEAD_RIGHT, SYM_HANDLE_BOTTOM
        )
    else:
        hammer = _box_corners(HEAD_LEFT, HEAD_TOP, HEAD_RIGHT, HANDLE_BOTTOM)
    subject = _subject_corners(app)
    return tuple(_tilted(hammer, -ic_art.TILT_DEG) + _tilted(subject, ic_art.TILT_DEG))


def _menu_view_box(app: ic_art.Unbadged) -> str:
    """A square frame centered on the crossed glyph, `MENU_PAD` clear on its long side."""
    num = ic_art.num
    points = menu_extent_points(app)
    xs = [x for x, _ in points]
    ys = [y for _, y in points]
    side = max(max(xs) - min(xs), max(ys) - min(ys)) + 2 * MENU_PAD
    left = (min(xs) + max(xs) - side) / 2
    top = (min(ys) + max(ys) - side) / 2
    return f"{num(left)} {num(top)} {num(side)} {num(side)}"


def _subject_svg(app: ic_art.Unbadged) -> str:
    """The upright subject glyph for *app*."""
    if app == "lyricsmith":
        return _microphone()
    if app == "tagsmith":
        return _tag()
    return _vinyl()


def menu_icon_svg(app: ic_art.Unbadged) -> str:
    """`app`'s menu icon: the hammer crossed with its subject, one ink, clear ground."""
    symmetric = _uses_symmetric_hammer(app)
    view_box = _menu_view_box(app)
    body = (
        _gap_mask(view_box, symmetric=symmetric)
        + f'<g mask="url(#{_GAP_MASK})"><g transform="rotate({ic_art.TILT_DEG})">'
        f"{_subject_svg(app)}</g></g>"
        + f'<g transform="rotate({-ic_art.TILT_DEG})">{_hammer(symmetric=symmetric)}</g>'
    )
    return ic_art.svg_document(view_box, body, source=_SOURCE)
