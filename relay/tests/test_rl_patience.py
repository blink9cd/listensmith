"""Tests for rl_patience: a slow piece keeps its last answer, and is overdue in an hour."""

from __future__ import annotations

import json
import re
import sys
import time
import unittest

import _rl_fixtures
import rl_health
import rl_patience
from rl_patience import LastAnswers, PieceJson

from bounded_run import KILL_GRACE_SECONDS, KILL_TIMEOUT_SECONDS

#: The epoch second the invented answers came.
ANSWERED_AT = 1_800_000_000
#: The step between two checks that a watching page brings about, in these tests.
STEP_S = 60.0


def piece(tool: str = "relay", verdict: str = "healthy", summary: str = "healthy",
          rows: list[list[str]] | None = None) -> PieceJson:  # fmt: skip
    """An invented piece as `rl_health.piece_of` makes one."""
    name = dict(rl_health.PIECES)[tool]
    return {"tool": tool, "name": name, "verdict": verdict, "summary": summary,
            "rows": [["agent", "loaded"]] if rows is None else rows}  # fmt: skip


def page_poll_s() -> float:
    """How often the page asks for Status, read from its own source, in seconds."""
    source = _rl_fixtures.PROJECT / "live" / "page" / "answer_keepers.js"
    found = re.findall(
        r"^export const STATUS_POLL_MS = (\d+);$",
        source.read_text(encoding="utf-8"),
        re.MULTILINE,
    )
    [poll_ms] = found
    return int(poll_ms) / 1000


class LastAnswersTest(unittest.TestCase):
    def setUp(self) -> None:
        self.wall = ANSWERED_AT + 0.75
        self.awake = 50.0
        self.kept = LastAnswers(clock=lambda: self.wall, awake=lambda: self.awake)

    def slow_after(self, seconds: float, tool: str = "relay") -> PieceJson:
        """What a slow check `seconds` awake later shows."""
        self.awake += seconds
        self.wall += seconds
        return self.kept.slow(tool, dict(rl_health.PIECES)[tool])

    def slow_for(self, seconds: float, tool: str = "relay") -> PieceJson:
        """What the last of the slow checks run every `STEP_S` for `seconds` shows."""
        for _ in range(int(seconds / STEP_S)):
            shown = self.slow_after(STEP_S, tool)
        return shown

    def test_an_answer_is_shown_as_given(self) -> None:
        given = piece()
        self.assertEqual(self.kept.answered(given), given)
        self.assertNotIn("slow", self.kept.answered(given))

    def test_a_slow_piece_keeps_its_last_answer_and_says_when_it_came(self) -> None:
        for verdict in ("healthy", "needs attention", "cannot judge"):
            with self.subTest(verdict=verdict):
                self.wall = ANSWERED_AT + 0.75
                given = piece(verdict=verdict, summary="as given")
                self.kept.answered(given)
                slow = {"as_of": ANSWERED_AT, "verdict": verdict, "overdue_hours": None}
                self.assertEqual(self.slow_after(STEP_S), {**given, "slow": slow})
                self.assertNotIn("slow", given)

    def test_a_piece_that_never_answered_is_waiting(self) -> None:
        shown = self.slow_after(0)
        self.assertEqual((shown["verdict"], shown["rows"]), ("waiting", []))
        self.assertEqual(
            shown["slow"], {"as_of": None, "verdict": None, "overdue_hours": None}
        )

    def test_an_hour_without_an_answer_needs_attention(self) -> None:
        self.kept.answered(piece())
        self.assertEqual(self.slow_for(3540)["verdict"], "healthy")
        shown = self.slow_for(STEP_S)
        self.assertEqual(shown["verdict"], "needs attention")
        self.assertEqual(shown["summary"], "no answer for 1 h")
        self.assertEqual(shown["rows"], [["agent", "loaded"]])
        self.assertEqual(shown["slow"]["overdue_hours"], 1)
        self.assertEqual(self.slow_for(3600)["slow"]["overdue_hours"], 2)

    def test_an_overdue_failure_keeps_its_words(self) -> None:
        self.kept.answered(piece(verdict="cannot judge", summary="it crashed"))
        shown = self.slow_for(3600)
        self.assertEqual(shown["verdict"], "needs attention")
        self.assertEqual(shown["summary"], "it crashed, no answer for 1 h")
        self.assertEqual(shown["slow"]["verdict"], "cannot judge")

    def test_an_answer_ends_the_count(self) -> None:
        self.kept.answered(piece())
        self.slow_for(3540)
        failed = piece(verdict="needs attention", summary="a real failure")
        self.assertEqual(self.kept.answered(failed), failed)
        self.assertEqual(self.slow_for(3540)["summary"], "a real failure")

    def test_time_no_page_was_asking_is_not_slowness(self) -> None:
        # Nobody watched for a day, so nothing was asked and nothing was late.
        self.kept.answered(piece())
        shown = self.slow_after(86_400)
        self.assertEqual(shown["verdict"], "healthy")
        self.assertEqual(shown["slow"]["as_of"], ANSWERED_AT)
        # Its first late check counts for one ordinary wait, and the hour goes on.
        left = 3600 - rl_patience.MAX_STEP_S
        self.assertEqual(self.slow_for(left - STEP_S)["verdict"], "healthy")
        self.assertEqual(self.slow_for(STEP_S)["verdict"], "needs attention")

    def test_a_hung_piece_is_overdue_however_seldom_a_page_asks(self) -> None:
        # Nobody asked before the first slow check, so that gap is capped; from then on
        # the piece is known slow, and the time between two brief visits counts in full.
        self.kept.answered(piece())
        self.assertEqual(self.slow_after(86_400)["verdict"], "healthy")
        shown = self.slow_after(5 * 3600)
        self.assertEqual(shown["verdict"], "needs attention")
        self.assertEqual(shown["summary"], "no answer for 5 h")
        self.assertEqual(shown["slow"]["overdue_hours"], 5)
        # An answer starts over: the next gap is again time nobody asked.
        self.kept.answered(piece())
        self.assertEqual(self.slow_after(86_400)["verdict"], "healthy")

    def test_a_piece_that_never_answered_counts_from_its_first_slow_check(self) -> None:
        self.assertEqual(self.slow_after(86_400)["verdict"], "waiting")
        self.assertEqual(self.slow_after(2 * 3600)["slow"]["overdue_hours"], 2)

    def test_the_wall_clock_never_makes_a_piece_overdue(self) -> None:
        # A night asleep, or a clock set forward: the awake clock stood still.
        self.kept.answered(piece())
        self.wall += 86_400
        self.assertEqual(self.slow_after(STEP_S)["verdict"], "healthy")

    def test_each_piece_has_its_own_count(self) -> None:
        self.kept.answered(piece("relay"))
        self.slow_for(3540, "relay")
        self.assertEqual(self.slow_after(STEP_S, "store")["verdict"], "waiting")
        self.assertEqual(self.slow_after(0, "relay")["verdict"], "needs attention")

    def test_the_page_s_fixture_is_what_the_relay_sends(self) -> None:
        self.kept.answered(piece("relay"))
        failed = piece(
            "store", "cannot judge", "an invented failure", [["listens", "4812"]]
        )
        self.kept.answered(failed)
        store = self.slow_for(3600, "store")
        self.slow_after(0, "linernotes")
        notes = self.slow_for(3600, "linernotes")
        pieces = [
            self.slow_after(0, "scrobbler"),
            self.slow_after(0, "relay"),
            store,
            notes,
        ]
        path = _rl_fixtures.PROJECT / "live" / "fixtures" / "status" / "slow.json"
        self.assertEqual(
            json.loads(path.read_text(encoding="utf-8")),
            {"format": rl_health.FORMAT, "pieces": pieces},
        )


class LimitsTest(unittest.TestCase):
    def test_a_watched_piece_s_every_wait_counts_in_full(self) -> None:
        # The longest wait between two results of one piece while a page watches: every
        # piece at its limit and then killed, its leader reaped and its output drained,
        # then the gather growing old, then the page's next poll.
        killed_s = KILL_TIMEOUT_SECONDS + 2 * KILL_GRACE_SECONDS
        gather_s = len(rl_health.PIECES) * (rl_health.COMMAND_TIMEOUT_S + killed_s)
        poll_s = page_poll_s()
        longest = gather_s + rl_health.STATUS_TTL_S + poll_s
        self.assertGreaterEqual(rl_patience.MAX_STEP_S, longest)

    @unittest.skipUnless(sys.platform == "darwin", "the clock macOS gives Python")
    def test_the_awake_clock_stops_in_sleep(self) -> None:
        # mach_absolute_time stops while the Mac sleeps, as the trays' systemUptime does.
        found = time.get_clock_info("monotonic").implementation
        self.assertEqual(found, "mach_absolute_time()")


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
