"""The listensmith icon art: the palette and geometry every icon's SVG is drawn from.

Every color and coordinate is a constant below: a 1024 grid, each tool
drawn upright in its own frame with its thin part through the origin and its head on top,
then rotated, the guitar to +42 degrees and the hammer to -42, the hammer in front over a
channel stroke in the ground's dark. The listensmith family's tiles are dark red;
lyricsmith's is deep navy and tagsmith's deep teal, so each tells apart in the Dock.
lyricsmith's mark crosses a ribbon microphone with the hammer in the guitar's place, and
tagsmith's a copper price tag (`ic_tag`); each one's menu icon, the same pair as a line
glyph, is `ic_menu`'s.
Two detail levels: full, and small, which drops what cannot show at 32 pixels and fewer.
Pure functions returning text; `ic_outputs` writes it.

Entry point assumptions: imported, with this folder on ``sys.path``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Final, Literal

import ic_mic
import ic_tag
import ic_vinyl
from ic_mic import (
    MIC_GRILLE,
    MIC_RIB_YS,
    MIC_SMALL_RIB_YS,
    MIC_STEM,
    mic_stem,
    mic_yoke,
    ribbon_mic,
)

__all__ = [
    "MIC_GRILLE",
    "MIC_RIB_YS",
    "MIC_SMALL_RIB_YS",
    "MIC_STEM",
    "mic_stem",
    "mic_yoke",
    "ribbon_mic",
]

#: The listensmith family's apps, each wearing a corner badge with its own sign.
Badged = Literal["scrobbler", "monitor", "relay", "launcher", "podcasts", "tray"]
BADGED_APPS: Final[tuple[Badged, ...]] = (
    "scrobbler",
    "monitor",
    "relay",
    "launcher",
    "podcasts",
    "tray",
)
#: Unbadged apps: lyricsmith (mic), tagsmith (tag), and albumsmith (sideways vinyl).
#: Each has a menu icon of its own (`ic_menu`).
Unbadged = Literal["lyricsmith", "tagsmith", "albumsmith"]
UNBADGED_APPS: Final[tuple[Unbadged, ...]] = ("lyricsmith", "tagsmith", "albumsmith")
#: Every app drawn here.
App = Literal[Badged, Unbadged]
APPS: Final[tuple[App, ...]] = (*BADGED_APPS, *UNBADGED_APPS)


@dataclass(frozen=True)
class Ground:
    """A tile's ground: its gradient's two stops, and the dark its channel strokes take.

    The red and navy channels are their stops' midpoint, so the strokes read as cut into
    the ground; tagsmith's teal takes a darker ink, as the owner's pick drew it.
    """

    top: str
    bottom: str
    channel: str


#: The listensmith family's dark-red ground, worn by every badged app, the favicon and
#: the home icon.
GROUND: Final = Ground(top="#3d1015", bottom="#1a0507", channel="#2a0a0e")
#: lyricsmith's deep navy ground, so its tile tells apart from the red family's in the
#: Dock and the app switcher.
LYRICSMITH_GROUND: Final = Ground(top="#163a6b", bottom="#081a36", channel="#0f2a50")
#: tagsmith's deep teal ground, so its tile tells apart from both the red family's and
#: lyricsmith's navy.
TAGSMITH_GROUND: Final = Ground(top="#12545c", bottom="#062a30", channel="#0a3036")
#: albumsmith's royal plum ground, distinct from red, navy, and teal in the Dock.
ALBUMSMITH_GROUND: Final = Ground(top="#4a1d6b", bottom="#1d082e", channel="#301148")
#: Each unbadged app's ground.
_UNBADGED_GROUNDS: Final[dict[Unbadged, Ground]] = {
    "lyricsmith": LYRICSMITH_GROUND,
    "tagsmith": TAGSMITH_GROUND,
    "albumsmith": ALBUMSMITH_GROUND,
}
TITANIUM: Final = ("#eceef0", "#8d949b")
COPPER: Final = ("#f7b98f", "#b8643a")
#: Luminance-matched amethyst stops for the podcasts adapter's corner badge.
BADGE_AMETHYST: Final = ("#c9a2de", "#7e559c")
HANDLE: Final = ("#7f868d", "#b3b9bf", "#6e757c")
COLLAR: Final = "#a4abb1"
WRAP: Final = "#3f444a"
TILT_DEG: Final = 42
#: The app tile's drop shadow: its blur, how far it falls and how dark it is.
SHADOW_BLUR: Final = 14
SHADOW_DROP: Final = 12
SHADOW_OPACITY: Final = ".35"

#: The mark's outline box (center and longer side) and its ink's horizontal lean, as a
#: share of the box, measured from the settled mockup. Placement centers the outline
#: vertically and the ink horizontally.
MARK_CX: Final = -14.567
MARK_CY: Final = 7.733
MARK_SIDE: Final = 739.096
MARK_INK_LEAN_X: Final = -0.010605
TILE_MARK: Final = 655
CROPPED_MARK: Final = 700
CENTER: Final = 512

#: The fretboard: nut, scale length and the neck's end, all in the guitar's frame.
NUT: Final = -228
SCALE_LEN: Final = 700
NECK_END: Final = 330
#: How many frets the guitar's neck draws: fewer than a real guitar, so each stays
#: legible at small sizes. A visual choice, tuned by eye.
DRAWN_FRETS: Final = 9
DOT_FRETS: Final = (3, 5, 7, 9)

HEAD_PATH: Final = (
    "M-188 -332 H28 Q58 -332 82 -320 L158 -294 Q172 -289 172 -276 Q172 -264 158 -259 "
    "L82 -238 Q58 -226 28 -226 H-188 Q-204 -226 -204 -242 V-316 Q-204 -332 -188 -332 Z"
)
HANDLE_PATH: Final = "M-31 -198 L-40 296 Q0 352 40 296 L31 -198 Z"
HAMMER_THIN: Final = "M0 -198 V320"
#: The channel under the handle: the handle's width plus a gap on each side.
CHANNEL_WIDTH: Final = 72 + 44
HEADSTOCK_PATH: Final = (
    "M-46 -230 L-68 -352 Q-36 -376 0 -362 Q36 -376 68 -352 L46 -230 Z"
)
TUNER_YS: Final = (-334, -294, -254)
WRAP_YS: Final = (60, 100, 140, 180, 220, 260)

#: The launcher badge's gear sign: 8 teeth around an open hub, drawn in the channel color.
GEAR_TEETH: Final = 8
GEAR_TOOTH_WIDTH: Final = 22
GEAR_TOOTH_RADIUS: Final = 5
GEAR_TOOTH_INNER: Final = 48
GEAR_TOOTH_OUTER: Final = 76
GEAR_HUB_RADIUS: Final = 40
GEAR_HUB_STROKE: Final = 32

#: The file a generated SVG's note sends its reader to, to change the drawing.
ART_SOURCE: Final = "ic_art.py"


def num(value: float) -> str:
    """A coordinate written compactly: two decimals at most, no trailing zeros."""
    return f"{value:.2f}".rstrip("0").rstrip(".")


def ground_of(app: App) -> Ground:
    """The ground `app`'s tile is drawn on: its own when unbadged, the family's red else."""
    # Spelled out, not `in UNBADGED_APPS`: mypy narrows `app` to Unbadged only on ==.
    if app == "lyricsmith" or app == "tagsmith" or app == "albumsmith":
        return _UNBADGED_GROUNDS[app]
    return GROUND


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


def _scrobbler_sign(channel: str) -> str:
    """Three ruled lines, a list of plays, in `channel`."""
    return (
        f'<g stroke="{channel}" stroke-width="20" stroke-linecap="round">'
        '<path d="M-62 -48 H62"/><path d="M-62 0 H48"/><path d="M-62 48 H28"/></g>'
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


_SIGNS: Final[dict[Badged, Callable[[str], str]]] = {
    "scrobbler": _scrobbler_sign,
    "monitor": _monitor_sign,
    "relay": _relay_sign,
    "launcher": _gear_sign,
    "podcasts": _podcasts_sign,
    "tray": _monitor_sign,
}


def fret_y(n: int) -> float:
    """Where fret `n` sits, as on a real fretboard: the 12th halfway down the scale."""
    return NUT + SCALE_LEN * (1 - 2 ** (-n / 12))


def sign(app: Badged, channel: str) -> str:
    """The app's sign, drawn in `channel` around the badge's center."""
    return _SIGNS[app](channel)


def defs(ground: Ground, *, include_amethyst: bool = False) -> str:
    """Every gradient, clip, and filter the drawings name; the tile's from `ground`."""
    ground_gradient = (
        '<linearGradient id="ground" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0" stop-color="{ground.top}"/>'
        f'<stop offset="1" stop-color="{ground.bottom}"/>'
        "</linearGradient>"
    )
    metals = "".join(
        f'<linearGradient id="{name}" gradientUnits="userSpaceOnUse" x1="0" y1="-360" x2="0" y2="360">'
        f'<stop offset="0" stop-color="{top}"/><stop offset="1" stop-color="{bottom}"/></linearGradient>'
        for name, (top, bottom) in (("titanium", TITANIUM), ("copper", COPPER))
    )
    badge = (
        '<linearGradient id="badge-copper" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0" stop-color="{COPPER[0]}"/><stop offset="1" stop-color="{COPPER[1]}"/>'
        "</linearGradient>"
    )
    amethyst = (
        '<linearGradient id="badge-amethyst" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0" stop-color="{BADGE_AMETHYST[0]}"/>'
        f'<stop offset="1" stop-color="{BADGE_AMETHYST[1]}"/>'
        "</linearGradient>"
        if include_amethyst
        else ""
    )
    handle = (
        '<linearGradient id="handle" gradientUnits="userSpaceOnUse" x1="-40" y1="0" x2="40" y2="0">'
        f'<stop offset="0" stop-color="{HANDLE[0]}"/><stop offset=".35" stop-color="{HANDLE[1]}"/>'
        f'<stop offset="1" stop-color="{HANDLE[2]}"/></linearGradient>'
    )
    clips = (
        f'<clipPath id="head-clip"><path d="{HEAD_PATH}"/></clipPath>'
        f'<clipPath id="handle-clip"><path d="{HANDLE_PATH}"/></clipPath>'
    )
    # SVG 1.1 primitives only: Inkscape, which renders the PNG and every .icns image,
    # draws nothing at all for an element whose filter holds SVG 2's feDropShadow.
    shadow = (
        '<filter id="shadow" x="-10%" y="-10%" width="120%" height="125%">'
        f'<feGaussianBlur in="SourceAlpha" stdDeviation="{SHADOW_BLUR}"/>'
        f'<feOffset dy="{SHADOW_DROP}"/>'
        f'<feComponentTransfer><feFuncA type="linear" slope="{SHADOW_OPACITY}"/>'
        "</feComponentTransfer></filter>"
    )
    return f"<defs>{ground_gradient}{metals}{badge}{amethyst}{handle}{clips}{shadow}</defs>"


def hammer(*, small: bool) -> str:
    """The titanium hammer, upright: bevel head, collar, step-darker wrapped handle."""
    parts = [f'<path d="{HEAD_PATH}" fill="url(#titanium)"/>']
    if not small:
        parts.append(
            '<g class="bevel" clip-path="url(#head-clip)">'
            '<rect x="-210" y="-340" width="400" height="26" fill="#fff" opacity=".55"/>'
            '<rect x="-210" y="-250" width="400" height="30" fill="#4d545b" opacity=".55"/>'
            '<rect x="-210" y="-340" width="22" height="120" fill="#fff" opacity=".35"/></g>'
        )
    parts.append(
        f'<rect x="-46" y="-236" width="92" height="40" rx="12" fill="{COLLAR}"/>'
    )
    parts.append(f'<path d="{HANDLE_PATH}" fill="url(#handle)"/>')
    if not small:
        lines = "".join(f'<path d="M-50 {y} L50 {y - 14}"/>' for y in WRAP_YS)
        parts.append(
            f'<g class="wrap" clip-path="url(#handle-clip)" stroke="{WRAP}" '
            f'stroke-width="6" opacity=".35">{lines}</g>'
        )
    return "".join(parts)


def _tuners(channel: str) -> str:
    """Three tuner keys a side, each with its post in `channel`."""
    return "".join(
        f'<g class="tuner"><rect x="-112" y="{y - 13}" width="56" height="26" rx="11" fill="url(#copper)"/>'
        f'<rect x="56" y="{y - 13}" width="56" height="26" rx="11" fill="url(#copper)"/>'
        f'<circle cx="-34" cy="{y}" r="9" fill="{channel}"/><circle cx="34" cy="{y}" r="9" fill="{channel}"/></g>'
        for y in TUNER_YS
    )


def _frets_and_dots(channel: str) -> str:
    """The nut, the drawn frets and the dot markers, in `channel`."""
    parts = [f'<path d="M-30 {NUT} H30" stroke="{channel}" stroke-width="12"/>']
    for n in range(1, DRAWN_FRETS + 1):
        parts.append(
            f'<path class="fret" d="M-30 {num(fret_y(n))} H30" stroke="{channel}" stroke-width="6"/>'
        )
    for n in DOT_FRETS:
        middle = (fret_y(n - 1) + fret_y(n)) / 2
        parts.append(
            f'<circle class="dot" cx="0" cy="{num(middle)}" r="9" fill="{channel}"/>'
        )
    return "".join(parts)


def guitar(channel: str, *, small: bool) -> str:
    """The copper guitar head, upright: headstock, tuners, fretboard to the handle's length.

    Its tuner posts, nut, frets and dots are cut in `channel`.
    """
    parts = [f'<path d="{HEADSTOCK_PATH}" fill="url(#copper)"/>']
    if not small:
        parts.append(_tuners(channel))
    parts.append(
        f'<rect x="-30" y="-240" width="60" height="{NECK_END + 240}" rx="26" fill="url(#copper)"/>'
    )
    if not small:
        parts.append(_frets_and_dots(channel))
    return "".join(parts)


def crossed(subject: str, channel: str, *, small: bool) -> str:
    """The family's crossing: `subject` behind, a `channel` stroke, the hammer in front."""
    cut = (
        f'<path d="{HAMMER_THIN}" stroke="{channel}" stroke-width="{CHANNEL_WIDTH}" '
        'stroke-linecap="round"/>'
    )
    return (
        f'<g transform="rotate({TILT_DEG})">{subject}</g>'
        f'<g transform="rotate({-TILT_DEG})">{cut}{hammer(small=small)}</g>'
    )


def mark(ground: Ground, *, small: bool) -> str:
    """The listensmith mark: the guitar crossed behind the hammer, cut in `ground`'s dark."""
    return crossed(guitar(ground.channel, small=small), ground.channel, small=small)


def placed(inner: str, box: int) -> str:
    """`inner` scaled to `box` units and centered: outline vertically, ink horizontally."""
    scale = box / MARK_SIDE
    x = CENTER - MARK_INK_LEAN_X * box
    return (
        f'<g transform="translate({num(x)} {CENTER}) scale({scale:.6f}) '
        f'translate({num(-MARK_CX)} {num(-MARK_CY)})">{inner}</g>'
    )


def badge(app: Badged, channel: str) -> str:
    """The app's corner badge: a disc in a `channel` ring, its sign inside."""
    disc = "url(#badge-amethyst)" if app == "podcasts" else "url(#badge-copper)"
    return (
        f'<g class="badge" transform="translate(772 772)"><circle r="150" fill="{channel}"/>'
        f'<circle r="122" fill="{disc}"/>{sign(app, channel)}</g>'
    )


def _tile(*, rounded: bool, shadow: bool) -> str:
    """The ground tile and its hairline; rounded and shadowed as the surface needs.

    It fills with the `ground` gradient, whose stops `defs` takes from the drawing's ground.
    """
    radius = ' rx="185"' if rounded else ""
    inner_radius = ' rx="183"' if rounded else ""
    # The shadow is cast by a plain rect of its own under the tile, never by the tile:
    # Inkscape rasterizes a filtered element coarsely, which bands the dark gradient.
    cast = (
        f'<rect x="100" y="100" width="824" height="824"{radius} fill="#000" '
        'filter="url(#shadow)"/>'
        if shadow
        else ""
    )
    return (
        f'{cast}<rect x="100" y="100" width="824" height="824"{radius} fill="url(#ground)"/>'
        f'<rect x="102" y="102" width="820" height="820"{inner_radius} fill="none" '
        'stroke="#fff" stroke-opacity=".08" stroke-width="4"/>'
    )


def svg_document(view_box: str, inner: str, *, source: str = ART_SOURCE) -> str:
    """A whole SVG document around `inner`, its note first, naming the `source` to edit."""
    note = (
        f"<!-- Generated by listensmith's icons tool; edit {source}, not this file. -->"
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{view_box}">{note}'
        f"{inner}</svg>\n"
    )


def _document(
    view_box: str, body: str, ground: Ground, *, include_amethyst: bool = False
) -> str:
    """A whole SVG document around `body`, with every shared definition, on `ground`."""
    return svg_document(
        view_box, defs(ground, include_amethyst=include_amethyst) + body
    )


def app_icon_svg(app: App, *, small: bool) -> str:
    """An app's icon on the 1024 grid: the shadowed tile and its mark.

    A badged app's mark is the guitar and hammer, with the app's badge in the corner;
    lyricsmith's is the ribbon microphone and hammer, and tagsmith's the price tag and
    hammer, neither with a badge. Each app's tile and channel strokes take its own ground
    (`ground_of`).
    """
    ground = ground_of(app)
    tile = _tile(rounded=True, shadow=True)
    # Spelled out, not `in UNBADGED_APPS`: mypy narrows `app` to Unbadged only on ==,
    # and the else branch needs it narrowed to Badged for `badge`.
    if app == "lyricsmith" or app == "tagsmith" or app == "albumsmith":
        subject = _subject(app, ground.channel, small=small)
        body = tile + placed(crossed(subject, ground.channel, small=small), TILE_MARK)
    else:
        art = placed(mark(ground, small=small), TILE_MARK)
        body = tile + art + badge(app, ground.channel)
    return _document("0 0 1024 1024", body, ground, include_amethyst=app == "podcasts")


def _subject(app: Unbadged, channel: str, *, small: bool) -> str:
    """What an unbadged app crosses behind the hammer, its cuts in `channel`."""
    if app == "lyricsmith":
        return ic_mic.ribbon_mic(MIC_GRILLE, MIC_STEM, channel, small=small)
    if app == "tagsmith":
        return ic_tag.price_tag(channel, TITANIUM[0], small=small)
    return ic_vinyl.sideways_vinyl(channel, small=small)


def favicon_svg() -> str:
    """The live page's favicon: the tile cropped to its edges, the small mark larger."""
    art = placed(mark(GROUND, small=True), CROPPED_MARK)
    return _document("100 100 824 824", _tile(rounded=True, shadow=False) + art, GROUND)


def home_icon_svg() -> str:
    """The home-screen icon's source: a square tile (iOS rounds it), the full mark."""
    art = placed(mark(GROUND, small=False), CROPPED_MARK)
    return _document(
        "100 100 824 824", _tile(rounded=False, shadow=False) + art, GROUND
    )
