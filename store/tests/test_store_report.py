"""`store_report`: the status report frame every role's `status` prints through."""

from __future__ import annotations

import dataclasses
import subprocess
import sys
import unittest
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_fixtures as fixtures  # noqa: E402, F401 - the suite's bootstrap
import launchd_agent  # noqa: E402 - on sys.path once the fixtures are imported
import store_report  # noqa: E402 - on sys.path once the fixtures are imported
from store_report import Reason, StatusReport  # noqa: E402

STEM = "listensmith invented"
DETAILS = "python listensmith.py invented status"
HOME = Path("/invented/userdir")
#: A fixed moment five hours west of UTC, and its epoch seconds.
NOW = datetime(2026, 11, 9, 9, 30, tzinfo=timezone(timedelta(hours=-5)))
NOW_EPOCH = int(NOW.timestamp())
ATTENTION = Reason(store_report.NEEDS_ATTENTION, "a")
JUDGE = Reason(store_report.CANNOT_JUDGE, "b")


def ran(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
    """A command that succeeds at once, saying nothing."""
    return subprocess.CompletedProcess(list(argv), 0, "", "")


@dataclasses.dataclass(frozen=True)
class InventedHost:
    """The two seams `budgeted` clamps, and nothing else."""

    launchctl: launchd_agent.Launchctl
    run: launchd_agent.RunCmd


class ExitCodeTests(unittest.TestCase):
    """Cannot judge outranks needs attention, which outranks healthy."""

    def test_the_exit_code_follows_the_worst_reason(self) -> None:
        cases = {(): 0, (ATTENTION,): 1, (ATTENTION, JUDGE): 2}
        for reasons, code in cases.items():
            with self.subTest(reasons=reasons):
                self.assertEqual(StatusReport((), reasons).exit_code, code)


class FormatTests(unittest.TestCase):
    """The verdict, each reason, any notes, then the table."""

    def test_each_verdict_is_named(self) -> None:
        verdicts = {
            (): "HEALTHY (exit 0)",
            (ATTENTION,): "NEEDS ATTENTION (exit 1)",
            (JUDGE,): "CANNOT JUDGE (exit 2)",
        }
        for reasons, verdict in verdicts.items():
            with self.subTest(verdict=verdict):
                lines = store_report.format_lines(STEM, StatusReport((), reasons))
                self.assertEqual(lines[0], f"{STEM}: {verdict}")

    def test_reasons_then_notes_then_the_table(self) -> None:
        report = StatusReport((("agent", "loaded"),), (ATTENTION,))
        self.assertEqual(
            store_report.format_lines(STEM, report, ["page: invented"]),
            [
                f"{STEM}: NEEDS ATTENTION (exit 1)",
                "- needs attention: a",
                "page: invented",
                "",
                "| Item | State |",
                "| --- | --- |",
                "| agent | loaded |",
            ],
        )


class JsonTests(unittest.TestCase):
    """`report_json`: the text form's verdict, rows, and reasons as one JSON object."""

    def test_a_healthy_report(self) -> None:
        report = StatusReport((("listens", "3"),), ())
        self.assertEqual(
            store_report.report_json(report, tool="store"),
            {
                "format": 1,
                "tool": "store",
                "exit_code": 0,
                "verdict": "healthy",
                "summary": "healthy",
                "rows": [["listens", "3"]],
                "reasons": [],
            },
        )

    def test_the_worst_reason_sets_the_verdict_and_the_summary(self) -> None:
        report = StatusReport(
            (("agent", "loaded"), ("token", "refused")), (ATTENTION, JUDGE)
        )
        made = store_report.report_json(report, tool="relay")
        self.assertEqual((made["exit_code"], made["verdict"]), (2, "cannot judge"))
        self.assertEqual(made["summary"], "b")
        self.assertEqual(
            made["reasons"],
            [
                {"kind": "needs attention", "text": "a"},
                {"kind": "cannot judge", "text": "b"},
            ],
        )
        self.assertEqual(made["rows"], [["agent", "loaded"], ["token", "refused"]])

    def test_what_the_monitor_is_told_beyond_the_text(self) -> None:
        whole = store_report.MonitorReason(
            store_report.NEEDS_ATTENTION, "run `x`", cause="c", partial=True, plain="p"
        )
        bare = store_report.MonitorReason(store_report.NEEDS_ATTENTION, "a")
        report = StatusReport((), (whole, bare))
        made = store_report.report_json(report, tool="relay")
        self.assertEqual(made["summary"], "p")
        self.assertEqual(
            made["reasons"],
            [
                {
                    "kind": "needs attention",
                    "text": "p",
                    "cause": "c",
                    "partial": True,
                },
                {"kind": "needs attention", "text": "a"},
            ],
        )
        self.assertIn(
            "- needs attention: run `x`", store_report.format_lines(STEM, report)
        )

    def test_several_causes_and_what_still_stands_are_told_where_there_are_any(
        self,
    ) -> None:
        found = store_report.Found()
        self.assertNotIn("standing", store_report.report_json(found.report(), tool="x"))
        several = store_report.MonitorReason(
            store_report.NEEDS_ATTENTION, "a", causes=("c", "d")
        )
        found.row("lookups", "2", several)
        found.standing.append("e")
        made = store_report.report_json(found.report(), tool="x")
        self.assertEqual(
            made["reasons"],
            [{"kind": "needs attention", "text": "a", "causes": ["c", "d"]}],
        )
        self.assertEqual(made["standing"], ["e"])

    def test_the_verdict_is_the_text_forms_in_lower_case(self) -> None:
        for reasons in ((), (ATTENTION,), (JUDGE,)):
            report = StatusReport((), reasons)
            with self.subTest(reasons=reasons):
                first = store_report.format_lines(STEM, report)[0]
                made = store_report.report_json(report, tool="store")
                self.assertIn(f": {str(made['verdict']).upper()} (exit", first)


class FoundTests(unittest.TestCase):
    """A row, and a needs-attention reason only when one is given."""

    def test_a_row_with_attention_adds_a_reason(self) -> None:
        found = store_report.Found()
        found.row("agent", "loaded")
        found.row("token", "refused", "invented")
        report = found.report()
        self.assertEqual(report.rows, (("agent", "loaded"), ("token", "refused")))
        self.assertEqual(
            report.reasons, (Reason(store_report.NEEDS_ATTENTION, "invented"),)
        )

    def test_a_row_takes_a_reason_as_it_is(self) -> None:
        found = store_report.Found()
        found.row("token", "refused", JUDGE)
        self.assertEqual(found.report().reasons, (JUDGE,))


class BudgetTests(unittest.TestCase):
    """What remains of the budget clamps each call, and a spent one starts none."""

    def test_unbounded_passes_the_limit_through(self) -> None:
        budget = store_report.Budget(lambda: 0.0, None)
        self.assertEqual(budget.timeout(5.0), 5.0)

    def test_bounded_clamps_and_then_refuses(self) -> None:
        now = [0.0]
        budget = store_report.Budget(lambda: now[0], 3.0)
        seen: list[float] = []

        def run(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            seen.append(timeout)
            return ran(argv, timeout)

        clamped = budget.clamp(run)
        clamped(["x"], 10.0)
        now[0] = 2.5
        clamped(["x"], 10.0)
        clamped(["x"], 0.25)
        now[0] = 3.0
        with self.assertRaises(subprocess.TimeoutExpired):
            clamped(["x"], 10.0)
        self.assertEqual(seen, [3.0, 0.5, 0.25])

    def test_budgeted_clamps_launchctl_and_git_alike(self) -> None:
        now = [0.0]
        launchctl = launchd_agent.Launchctl(
            run=ran, uid=0, clock=lambda: now[0], sleep=lambda _s: None
        )
        host = store_report.budgeted(
            InventedHost(launchctl, ran), store_report.Budget(lambda: now[0], 1.0)
        )
        host.launchctl.run(["launchctl"], 5.0)
        host.run(["git"], 5.0)
        now[0] = 1.0
        for run in (host.launchctl.run, host.run):
            with self.assertRaises(subprocess.TimeoutExpired):
                run(["x"], 5.0)


class TimeTests(unittest.TestCase):
    """A time in the caller's zone; one no calendar holds is "out of range".

    The platform raises converting such a time, so the report would otherwise fail.
    """

    def test_in_range(self) -> None:
        expected = "2026-11-09T09:30:00-05:00"
        self.assertEqual(store_report.local_time_text(NOW_EPOCH, NOW), expected)
        self.assertEqual(store_report.shown_time(NOW_EPOCH, NOW), expected)

    def test_out_of_range_is_none_and_shown_as_out_of_range(self) -> None:
        for seconds in (10**30, -(10**30), 2**62):
            with self.subTest(seconds=seconds):
                self.assertIsNone(store_report.local_time_text(seconds, NOW))
                self.assertEqual(store_report.shown_time(seconds, NOW), "out of range")


class SessionLineTests(unittest.TestCase):
    """One line per reason, the home as $HOME; none when not installed; never raises."""

    def lines(self, report: StatusReport, *, installed: bool = True) -> list[str]:
        return store_report.session_lines(
            STEM, DETAILS, HOME, installed=lambda: installed, gather=lambda: report
        )

    def test_one_line_per_reason_with_the_home_redacted(self) -> None:
        report = StatusReport((), (Reason("needs attention", f"{HOME}/x is gone"),))
        self.assertEqual(
            self.lines(report),
            [f"{STEM}: needs attention -- $HOME/x is gone; details: {DETAILS}"],
        )

    def test_not_installed_says_nothing_and_gathers_nothing(self) -> None:
        def gather() -> StatusReport:
            raise AssertionError("gathered while not installed")

        lines = store_report.session_lines(
            STEM, DETAILS, HOME, installed=lambda: False, gather=gather
        )
        self.assertEqual(lines, [])

    def test_a_failing_check_is_one_line_naming_only_the_type(self) -> None:
        def gather() -> StatusReport:
            raise ValueError("/secret/detail")

        lines = store_report.session_lines(
            STEM, DETAILS, HOME, installed=lambda: True, gather=gather
        )
        self.assertEqual(
            lines, [f"{STEM}: session check failed -- unexpected ValueError"]
        )


class RedactionTests(unittest.TestCase):
    """The home folder reads as the token."""

    def test_the_home_reads_as_the_token(self) -> None:
        self.assertEqual(store_report.redact_home(f"{HOME}/x", HOME), "$HOME/x")


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
