"""lyricsmith's copper ribbon microphone: the subject its app icon crosses behind the hammer.

Drawn upright in the guitar's frame on `ic_art`'s 1024 grid: a ribbed grille cradled in a
U-shaped yoke on a stem, with the ribs cut in the ground's dark. The small drawing uses
fewer, bolder ribs and a thicker yoke so it survives 32 pixels. Kept apart from `ic_art`,
which imports it, so `ic_art` stays under the file-length cap; it imports nothing of this
tool's.

Entry point assumptions: imported, with this folder on ``sys.path``.
"""

from __future__ import annotations

from typing import Final

#: lyricsmith's ribbon microphone, in the guitar's frame: the grille's width and the
#: stem's, chosen against the hammer's handle (about 62 to 80 units wide) so the two
#: crossed tools weigh alike.
MIC_GRILLE: Final = 116
MIC_STEM: Final = 44
#: The grille: its top, its height, and its corner radius as a share of its half-width.
MIC_GRILLE_TOP: Final = -392
MIC_GRILLE_HEIGHT: Final = 246
MIC_GRILLE_ROUND: Final = 0.8
#: The stem: its top (just under the yoke), its length, and how far its corner radius
#: stops short of a full round end.
MIC_STEM_TOP: Final = -110
MIC_STEM_LENGTH: Final = 440
MIC_STEM_ROUND_INSET: Final = 2
#: The yoke: a U cradling the grille, reaching this far past each of its sides, from
#: its arms' tops to its foot, with corners bent at this radius.
MIC_YOKE_REACH: Final = 18
MIC_YOKE_TOP: Final = -236
MIC_YOKE_FOOT: Final = -112
MIC_YOKE_BEND: Final = 38
#: The yoke's stroke, full and small: thicker small, so it survives 32 pixels.
MIC_YOKE_STROKE: Final = (18, 26)
#: The grille's ribs: how far each stops inside the grille's sides, where each sits,
#: and its stroke. The small art draws three bold ribs where the full draws six.
MIC_RIB_INSET: Final = 22
MIC_RIB_YS: Final = (-352, -320, -288, -256, -224, -192)
MIC_SMALL_RIB_YS: Final = (-330, -270, -210)
MIC_RIB_STROKE: Final = (8, 18)
MIC_RIB_OPACITY: Final = ".7"


def _num(value: float) -> str:
    """A coordinate written compactly: two decimals at most, no trailing zeros."""
    return f"{value:.2f}".rstrip("0").rstrip(".")


def mic_stem(stem: float, paint: str, *, length: float = MIC_STEM_LENGTH) -> str:
    """The microphone's stem, `stem` units wide and `length` long, through the origin."""
    return (
        f'<rect x="{_num(-stem / 2)}" y="{MIC_STEM_TOP}" width="{_num(stem)}" '
        f'height="{_num(length)}" rx="{_num(stem / 2 - MIC_STEM_ROUND_INSET)}" '
        f'fill="{paint}"/>'
    )


def mic_yoke(half: float, paint: str, *, small: bool) -> str:
    """The U-shaped yoke cradling a grille `half` units either side of the stem."""
    arm = half + MIC_YOKE_REACH
    bend = MIC_YOKE_FOOT - MIC_YOKE_BEND
    path = (
        f"M{_num(-arm)} {MIC_YOKE_TOP} V{bend} Q{_num(-arm)} {MIC_YOKE_FOOT} "
        f"{_num(-arm + MIC_YOKE_BEND)} {MIC_YOKE_FOOT} H{_num(arm - MIC_YOKE_BEND)} "
        f"Q{_num(arm)} {MIC_YOKE_FOOT} {_num(arm)} {bend} V{MIC_YOKE_TOP}"
    )
    return (
        f'<path d="{path}" fill="none" stroke="{paint}" '
        f'stroke-width="{MIC_YOKE_STROKE[int(small)]}" stroke-linecap="round"/>'
    )


def ribbon_mic(grille: float, stem: float, channel: str, *, small: bool) -> str:
    """The copper ribbon microphone, upright: a ribbed grille in a yoke, on a stem.

    `grille` and `stem` are the two widths on the 1024 grid; the rest is fixed, and the
    ribs are cut in `channel`. The small art draws fewer, bolder ribs and a thicker yoke.
    """
    half = grille / 2
    rib = half - MIC_RIB_INSET
    ribs = "".join(
        f'<path class="rib" d="M{_num(-rib)} {y} H{_num(rib)}"/>'
        for y in (MIC_SMALL_RIB_YS if small else MIC_RIB_YS)
    )
    return (
        f'<g class="mic">{mic_stem(stem, "url(#copper)")}'
        f"{mic_yoke(half, 'url(#copper)', small=small)}"
        f'<rect class="grille" x="{_num(-half)}" y="{MIC_GRILLE_TOP}" width="{_num(grille)}" '
        f'height="{MIC_GRILLE_HEIGHT}" rx="{_num(half * MIC_GRILLE_ROUND)}" fill="url(#copper)"/>'
        f'<g stroke="{channel}" stroke-width="{MIC_RIB_STROKE[int(small)]}" '
        f'stroke-linecap="round" opacity="{MIC_RIB_OPACITY}">{ribs}</g></g>'
    )
