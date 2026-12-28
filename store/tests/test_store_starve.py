"""No slow call may keep a later check of a budgeted status from being asked.

`status --json` runs under one budget, and a dead server beside a hung launchctl must
still read as a dead server: a report of timeouts alone (exit 75) keeps the Monitor's last
answer on show, so a check that was starved would hide a real failure. Here every slow call
takes its whole limit off a clock that only those calls move.
"""

from __future__ import annotations

import dataclasses
import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_store_status import StatusCase  # noqa: E402 - its healthy installed store
import _store_host_fixtures as kits  # noqa: E402
import store_config  # noqa: E402 - on sys.path once the fixtures are imported
import store_report  # noqa: E402 - on sys.path once the fixtures are imported
import store_status  # noqa: E402 - on sys.path once the fixtures are imported

#: The limit every reader of `status --json` gives the command: the Monitor's
#: `StatusCommands.timeoutSeconds` and the relay's `rl_health.COMMAND_TIMEOUT_S`.
READER_LIMIT_S = 60.0


class SpendingCase(StatusCase):
    """A healthy installed store whose slow calls spend their whole limit."""

    def setUp(self) -> None:
        super().setUp()
        self.limits: list[tuple[str, float]] = []

    def hung(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """A command that never answers, taking all of `timeout`."""
        self.limits.append((Path(argv[0]).name, timeout))
        self.kit.launchd.time += timeout
        raise subprocess.TimeoutExpired(list(argv), timeout)

    def hang_launchctl(self) -> None:
        """Make every launchctl call hang."""
        launchctl = dataclasses.replace(self.kit.host.launchctl, run=self.hung)
        self.kit.host = dataclasses.replace(self.kit.host, launchctl=launchctl)

    def hang_git(self) -> None:
        """Make every git call hang."""
        self.kit.host = dataclasses.replace(self.kit.host, run=self.hung)

    def refuse_the_port(self) -> None:
        """Point the config at a port nothing listens on."""
        self.rewrite(dataclasses.replace(self.config, port=kits.free_user_port()))

    def gathered(
        self, budget_s: float = store_report.JSON_BUDGET_S
    ) -> store_report.StatusReport:
        """The report within `budget_s`."""
        return store_status.gather_status(self.kit.host, budget_s=budget_s)


class DeadServerTests(SpendingCase):
    """A server that refuses its port is reported whatever else is slow."""

    def assert_dead(self, report: store_report.StatusReport) -> None:
        """The report exits 1 for the refused connection."""
        texts = [reason.text for reason in report.reasons if not reason.timed_out]
        self.assertEqual(report.exit_code, 1, report.reasons)
        self.assertEqual(len(texts), 1, texts)
        self.assertIn("the server does not answer on", texts[0])

    def test_a_dead_server_beside_a_hung_launchctl_exits_1(self) -> None:
        self.refuse_the_port()
        self.hang_launchctl()
        self.assert_dead(self.gathered())
        limit = store_report.BUDGETED_CALL_TIMEOUT_S
        self.assertEqual(self.limits, [("launchctl", limit)] * 2)

    def test_a_dead_server_beside_a_hung_git_exits_1(self) -> None:
        self.refuse_the_port()
        self.hang_git()
        report = self.gathered()
        self.assert_dead(report)
        self.assertIn("the config was not checked", report.reasons[0].text)

    def test_a_dead_server_beside_both_exits_1_in_a_session_check_too(self) -> None:
        self.refuse_the_port()
        self.hang_git()
        self.hang_launchctl()
        self.assert_dead(self.gathered())
        lines = store_status.session_lines(self.kit.host)
        self.assertIn("the server does not answer on", "\n".join(lines))

    def test_a_budget_already_spent_still_asks_the_server(self) -> None:
        self.refuse_the_port()
        # Windows takes ~2 s to refuse an unbound loopback port, longer than the
        # spent-budget probe floor; fail immediately so the test checks budget routing.
        with mock.patch("socket.create_connection", side_effect=ConnectionRefusedError):
            self.assert_dead(self.gathered(0.0))

    def test_a_relative_destination_beside_a_hung_git_is_still_refused(self) -> None:
        # It needs no git to refuse, so a late one must not leave it unread.
        relative = dataclasses.replace(self.config, export_destination=Path("relative"))
        self.rewrite(relative)
        self.hang_git()
        report = self.gathered()
        self.assertEqual(report.exit_code, 2, report.reasons)
        self.assertIn("must be an absolute path", report.reasons[0].text)

    def test_an_unloaded_export_agent_beside_a_hung_git_is_still_reported(self) -> None:
        self.hang_git()
        self.kit.launchd.loaded.discard(store_status.store_agents.EXPORT_LABEL)
        report = self.gathered()
        self.assertEqual(report.exit_code, 1)


class SumTests(SpendingCase):
    """Every call at its limit fits the budget, and the budget fits its readers' limit."""

    def test_every_limit_adds_up_inside_the_json_budget(self) -> None:
        git = 2 * store_config.GIT_TIMEOUT_S  # the data folder and the destination
        agents = (
            2 * store_report.BUDGETED_CALL_TIMEOUT_S
        )  # the server's and the export's
        probe = sum(store_status.PROBE_TIMEOUTS_S)
        database = store_status.PROBE_TIMEOUT_S
        total = git + agents + probe + database
        self.assertLessEqual(total, store_report.JSON_BUDGET_S)
        # Room for the interpreter's start and the database's queries, which are unbounded.
        self.assertLessEqual(store_report.JSON_BUDGET_S, READER_LIMIT_S - 10)

    def test_hung_agents_leave_the_probe_all_its_waits(self) -> None:
        self.hang_launchctl()
        waits: list[float] = []

        def late(_port: int, timeout: float) -> store_status.Answer:
            waits.append(timeout)
            self.kit.launchd.time += timeout
            return store_status.Answer.LATE

        with mock.patch.object(store_status, "probe", side_effect=late):
            self.assertEqual(self.gathered().exit_code, 75)
        self.assertEqual(waits, list(store_status.PROBE_TIMEOUTS_S))
        limit = store_report.BUDGETED_CALL_TIMEOUT_S
        self.assertEqual(self.limits, [("launchctl", limit)] * 2)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
