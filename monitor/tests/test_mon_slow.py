"""mon_status on a busy machine: every kit timeout survives, and exits 75 when alone."""

from __future__ import annotations

import dataclasses
import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mon_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import launchd_agent  # noqa: E402 - on sys.path once _mon_fixtures is imported
import mk_status  # noqa: E402 - on sys.path once _mon_fixtures is imported
import mon_status  # noqa: E402 - on sys.path once _mon_fixtures is imported
import store_report  # noqa: E402 - on sys.path once _mon_fixtures is imported

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import monitor  # noqa: E402 - the entry point, one folder up

#: What a strict check of a signed bundle needs on a busy machine; seconds at rest.
CODESIGN_USEFUL_S = 25.0


class SlowTest(unittest.TestCase):
    """An installed, healthy Monitor whose host answers late."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.kit.install_app()
        self.limits: list[float] = []

    def slow(self, *verbs: str) -> None:
        """Make each launchctl call naming one of `verbs` run out of time."""
        answer = self.kit.host.launchctl.run

        def run(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            self.limits.append(timeout)
            if argv[1] in verbs:
                self.kit.clock.sleep(timeout)
                raise subprocess.TimeoutExpired(list(argv), timeout)
            return answer(argv, timeout)

        launchctl = dataclasses.replace(self.kit.host.launchctl, run=run)
        self.kit.host = dataclasses.replace(self.kit.host, launchctl=launchctl)

    def slow_codesign(self) -> None:
        """Make codesign run out of time."""

        def run(
            argv: Sequence[str], *, cwd: Path, timeout: float
        ) -> subprocess.CompletedProcess[str]:
            raise subprocess.TimeoutExpired(list(argv), timeout)

        self.kit.host = dataclasses.replace(self.kit.host, run=run)

    def gather(self) -> mk_status.StatusReport:
        """The report for the kit."""
        return mon_status.gather_status(self.kit.host, self.kit.layout)

    def test_each_late_read_alone_exits_75_marked(self) -> None:
        cases = {
            "switch": lambda: self.slow("print-disabled"),
            "agent": lambda: self.slow("print"),
            "app": self.slow_codesign,
        }
        for name, make_slow in cases.items():
            healthy = self.kit.host
            with self.subTest(late=name):
                make_slow()
                report = self.gather()
                self.assertEqual(report.exit_code, launchd_agent.EXIT_TIMED_OUT)
                self.assertEqual([r.timed_out for r in report.reasons], [True])
            self.kit.host = healthy

    def test_an_absent_agent_whose_switch_was_late_is_not_called_broken(self) -> None:
        self.slow("print-disabled")
        self.kit.launchd.loaded.clear()
        report = self.gather()
        self.assertEqual(report.exit_code, 75, report.reasons)
        self.assertIn("it may be switched off", report.reasons[1].text)

    def test_a_real_problem_beside_a_late_read_exits_1(self) -> None:
        self.slow("print-disabled")
        self.kit.paths.settings_file.unlink()
        self.assertEqual(self.gather().exit_code, 1)

    def test_both_forms_carry_the_code_and_the_json_the_mark(self) -> None:
        self.slow("print")
        report = self.gather()
        first = mon_status.format_lines(report)[0]
        self.assertEqual(first, "listensmith monitor: CANNOT JUDGE (exit 75)")
        made = mon_status.report_json(report)
        self.assertEqual((made["exit_code"], made["tool"]), (75, "monitor"))
        self.assertEqual(
            made["reasons"],
            [{"kind": "cannot judge", "text": mk_status.LATE, "timed_out": True}],
        )

    def test_a_session_check_gives_each_launchctl_call_the_short_limit(self) -> None:
        self.slow()
        mon_status.session_lines(self.kit.host, self.kit.layout)
        short = launchd_agent.SESSION_CALL_TIMEOUT_S
        self.assertEqual(self.limits, [short, short])

    def test_a_broken_signature_beside_a_hung_launchctl_exits_1(self) -> None:
        self.slow("print-disabled", "print")
        limits: list[float] = []

        def broken(
            argv: Sequence[str], *, cwd: Path, timeout: float
        ) -> subprocess.CompletedProcess[str]:
            limits.append(timeout)
            return subprocess.CompletedProcess(list(argv), 1, "", "")

        self.kit.host = dataclasses.replace(self.kit.host, run=broken)
        budget_s = store_report.JSON_BUDGET_S
        report = mon_status.gather_status(
            self.kit.host, self.kit.layout, budget_s=budget_s
        )
        self.assertEqual(report.exit_code, 1, report.reasons)
        # Both launchctl calls are asked, neither past its share.
        share = store_report.BUDGETED_CALL_TIMEOUT_S
        self.assertEqual(self.limits, [share, share])
        self.assertEqual(limits, [budget_s - 2 * share])
        self.assertGreaterEqual(limits[0], CODESIGN_USEFUL_S)

    def test_the_command_budgets_its_json_form_only(self) -> None:
        real = mon_status.gather_status
        with mock.patch.object(mon_status, "gather_status", side_effect=real) as one:
            for form in (["--json"], []):
                monitor.main(["status", *form], host=self.kit.host)
        budgets = [call.kwargs["budget_s"] for call in one.call_args_list]
        self.assertEqual(budgets, [store_report.JSON_BUDGET_S, None])

    def test_every_call_hung_ends_inside_the_json_budget(self) -> None:
        self.slow("print-disabled", "print")
        self.kit.host = dataclasses.replace(self.kit.host, run=self.spent)
        started = self.kit.clock.clock()
        report = mon_status.gather_status(
            self.kit.host, self.kit.layout, budget_s=store_report.JSON_BUDGET_S
        )
        self.assertEqual(report.exit_code, 75, report.reasons)
        spent = self.kit.clock.clock() - started
        self.assertLessEqual(spent, store_report.JSON_BUDGET_S)

    def spent(
        self, argv: Sequence[str], *, cwd: Path, timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """A codesign that takes its whole limit and never answers."""
        self.kit.clock.sleep(timeout)
        raise subprocess.TimeoutExpired(list(argv), timeout)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
