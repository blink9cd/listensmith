"""tagsmith's copper price tag: the subject its app icon crosses behind the hammer.

Drawn upright in the guitar's frame on `ic_art`'s 1024 grid, spanning the microphone's
own height (-392 to 330) so it sits in the mark exactly where lyricsmith's microphone
does: a pointed copper tag with its hole, a string looping off the hole, a music note
and three label lines, the hole, note and lines cut in the ground's ink. The small
drawing drops the string and draws two bolder label lines, as lyricsmith's small
microphone draws fewer, bolder ribs. Kept apart from `ic_art`, which imports it, so
that module stays under the file-length bar; it imports nothing of this tool's.

Entry point assumptions: imported, with this folder on ``sys.path``.
"""

from __future__ import annotations

from typing import Final

#: The tag's outline: a point at the top, straight sides, and a foot rounded at both
#: corners, its width chosen against the hammer's handle as the microphone's was.
TAG_PATH: Final = "M0 -392 L81 -300 V302 Q81 330 53 330 H-53 Q-81 330 -81 302 V-300 Z"
#: The hole under the point: its center's height, and its radius, full and small (the
#: small one larger, so it survives 32 pixels).
HOLE_Y: Final = -318
HOLE_RADIUS: Final = (22, 28)
#: The string looping off the hole, drawn at full detail only.
STRING_PATH: Final = "M0 -318 Q-60 -400 -22 -460"
STRING_STROKE: Final = 12
#: The note: its head, its stem and its flag, filled in the ink.
NOTE: Final = (
    '<circle cx="-16" cy="-150" r="27"/>'
    '<rect x="5" y="-238" width="12" height="90" rx="5"/>'
    '<path d="M17 -238 Q54 -225 56 -190 Q38 -209 17 -206 Z"/>'
)
NOTE_OPACITY: Final = ".85"
#: The label lines, full and small: the small art draws two bold lines where the full
#: draws three, the last of each set shorter, as a label's last line is.
LABEL_LINES: Final = ("M-46 140 H46", "M-46 196 H46", "M-46 252 H22")
SMALL_LABEL_LINES: Final = ("M-46 160 H46", "M-46 240 H22")
LABEL_STROKE: Final = (18, 30)
LABEL_OPACITY: Final = ".75"


def price_tag(ink: str, string: str, *, small: bool) -> str:
    """The copper price tag, upright: its hole, note and label lines cut in `ink`.

    `string` paints the string looping off the hole, drawn at full detail only.
    """
    lines = "".join(
        f'<path d="{d}"/>' for d in (SMALL_LABEL_LINES if small else LABEL_LINES)
    )
    loop = (
        ""
        if small
        else f'<path d="{STRING_PATH}" fill="none" stroke="{string}" '
        f'stroke-width="{STRING_STROKE}" stroke-linecap="round"/>'
    )
    return (
        f'<g class="tag"><path d="{TAG_PATH}" fill="url(#copper)"/>'
        f'<circle cx="0" cy="{HOLE_Y}" r="{HOLE_RADIUS[int(small)]}" fill="{ink}"/>'
        f'{loop}<g fill="{ink}" opacity="{NOTE_OPACITY}">{NOTE}</g>'
        f'<g stroke="{ink}" stroke-width="{LABEL_STROKE[int(small)]}" '
        f'stroke-linecap="round" opacity="{LABEL_OPACITY}">{lines}</g></g>'
    )
