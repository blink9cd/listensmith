"""What the `/status` board shows for a piece whose check only ran out of time.

Slow is not broken: `LastAnswers` keeps each piece's last answer, good or bad, and shows it
while the piece is slow, as the Listensmith Monitor's `HealthJudge` does with the menu-bar
kit's `Patience`. A piece that has never answered is `waiting`. One with no answer for
`LIMIT_S` needs attention, and a failure it last gave keeps its words, since slowness is no
evidence that it was fixed.

A slow piece carries `slow` beside its usual fields, for the page to word: when its last
answer came (`as_of`, epoch seconds), that answer's verdict, and the whole hours it is
overdue. The usual fields already hold the verdict and rows to draw, so a page that does
not know `slow` still draws the piece sensibly.

Two clocks: `clock`, the wall clock, dates an answer; `awake` counts the hour. On macOS
`time.monotonic` stands still while the Mac sleeps, as the kit's own clock does. The board
asks only while a page watches, so a long gap after an answer is time when nobody asked,
not slowness: the first slow check after an answer adds at most `MAX_STEP_S`. From one slow
check to the next the awake time counts in full, watched or not, since the piece is already
known to be slow, so a hung one is overdue however seldom a page looks. A piece that has
never answered counts from its first slow check.

The answers live in memory alone, as the Monitor's do: after a restart a slow piece waits
until it answers. The board's one refresher thread is the only caller.

Entry point assumptions: imported only, with `src/` on `sys.path`; no side effects.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Final, NotRequired, TypedDict

#: How long a watched piece may go without an answer before it needs attention: the
#: kit's `defaultPatienceSeconds`.
LIMIT_S: Final = 3600.0
#: The most the first slow check after an answer adds to the count: no less than the longest
#: wait between two results of one piece while a page watches (every piece stopped at its
#: limit and killed, the gather growing old, and the page's next poll). Anything longer is
#: time when nobody asked.
MAX_STEP_S: Final = 420.0
SECONDS_PER_HOUR: Final = 3600
HEALTHY: Final = "healthy"
NEEDS_ATTENTION: Final = "needs attention"
#: The verdict of a piece that is slow and has never answered.
WAITING: Final = "waiting"
#: A waiting piece's summary, in the Monitor's words.
WAITING_SUMMARY: Final = "slow to answer, and it has not answered yet"


class SlowJson(TypedDict):
    """What a slow piece says about its last answer; each part null when there is none."""

    as_of: int | None
    verdict: str | None
    overdue_hours: int | None


class PieceJson(TypedDict):
    """One piece on the board, as `/status` lists it; `slow` only while it is slow."""

    tool: str
    name: str
    verdict: str
    summary: str
    rows: list[list[str]]
    slow: NotRequired[SlowJson]


@dataclass
class _Kept:
    """One piece's last answer, when it came, and how long it has gone without another."""

    answer: PieceJson | None
    as_of: int | None
    #: The awake clock at the piece's last result, an answer or a slow check.
    latest: float
    #: Awake seconds counted without an answer; None until the first slow check.
    slow_s: float | None = None


class LastAnswers:
    """Each piece's last answer, by its tool, kept while the piece is slow."""

    def __init__(
        self, *, clock: Callable[[], float], awake: Callable[[], float]
    ) -> None:
        """No answers yet; `clock` dates an answer, and `awake` counts the hour."""
        self.clock = clock
        self.awake = awake
        self._kept: dict[str, _Kept] = {}

    def answered(self, piece: PieceJson) -> PieceJson:
        """Keep `piece`, an answer good or bad, and show it as it is."""
        self._kept[piece["tool"]] = _Kept(piece, int(self.clock()), self.awake())
        return piece

    def slow(self, tool: str, name: str) -> PieceJson:
        """What to show for `tool`, called `name`, now that its check ran out of time."""
        now = self.awake()
        kept = self._kept.setdefault(tool, _Kept(None, None, now))
        step = now - kept.latest
        kept.latest = now
        if kept.slow_s is None:
            # Nobody may have asked since the answer, so a long gap is not all slowness.
            kept.slow_s = min(step, MAX_STEP_S)
        else:
            kept.slow_s += step
        last = kept.answer
        shown: PieceJson = (
            {"tool": tool, "name": name, "verdict": WAITING, "summary": WAITING_SUMMARY,
             "rows": []}
            if last is None
            else {**last}
        )  # fmt: skip
        hours = None
        if kept.slow_s >= LIMIT_S:
            hours = int(kept.slow_s // SECONDS_PER_HOUR)
            shown["verdict"] = NEEDS_ATTENTION
            shown["summary"] = _overdue_summary(last, hours)
        shown["slow"] = {
            "as_of": kept.as_of,
            "verdict": None if last is None else last["verdict"],
            "overdue_hours": hours,
        }
        return shown


def _overdue_summary(last: PieceJson | None, hours: int) -> str:
    """That a piece gave no answer for `hours`, after the words of a `last` failure."""
    overdue = f"no answer for {hours} h"
    if last is None or last["verdict"] == HEALTHY:
        return overdue
    return f"{last['summary']}, {overdue}"
