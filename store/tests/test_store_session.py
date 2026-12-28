"""The session check's short limit on each launchctl call, and how a missed one reads.

A session is opening while the check runs, so one hung launchctl call must not spend the
whole `SESSION_BUDGET_S`: the calls after it would never be asked. A call that ran out of
time, or that the budget refused, is an agent that was not checked, never one that is
"not loaded".
"""

from __future__ import annotations

import dataclasses
import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_store_status import StatusCase  # noqa: E402 - its healthy installed store
import launchd_agent  # noqa: E402 - on sys.path once the fixtures are imported
import store_report  # noqa: E402 - on sys.path once the fixtures are imported
import store_status  # noqa: E402 - on sys.path once the fixtures are imported
from launchd_agent import AgentState, ServicePrint  # noqa: E402

NOT_CHECKED = "the watch agent was not checked: launchctl ran out of time"


class AgentReasonTests(unittest.TestCase):
    """What one agent's `launchctl print` gives a report."""

    def test_a_loaded_agent_gives_no_reason(self) -> None:
        reading = ServicePrint(AgentState.LOADED, "", "")
        self.assertIsNone(store_report.agent_reason("watch agent", reading))

    def test_an_absent_or_unknown_agent_is_not_loaded(self) -> None:
        for state in (AgentState.ABSENT, AgentState.UNKNOWN):
            with self.subTest(state=state):
                reading = ServicePrint(state, "", "exit 9")
                self.assertEqual(
                    store_report.agent_reason("watch agent", reading),
                    store_report.Reason(
                        store_report.NEEDS_ATTENTION,
                        f"the watch agent is {state.value}, not loaded",
                    ),
                )

    def test_a_late_answer_is_not_checked(self) -> None:
        reading = ServicePrint(AgentState.UNKNOWN, "", "late", timed_out=True)
        self.assertEqual(
            store_report.agent_reason("watch agent", reading),
            store_report.Reason(store_report.CANNOT_JUDGE, NOT_CHECKED, timed_out=True),
        )


class SessionLimitTests(StatusCase):
    """A healthy installed store whose launchctl never answers."""

    def setUp(self) -> None:
        super().setUp()
        self.limits: list[float] = []

        def hung(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            self.limits.append(timeout)
            self.kit.launchd.time += timeout
            raise subprocess.TimeoutExpired(list(argv), timeout)

        launchctl = dataclasses.replace(self.kit.host.launchctl, run=hung)
        self.host = dataclasses.replace(self.kit.host, launchctl=launchctl)

    def test_one_hung_call_leaves_time_to_ask_the_next(self) -> None:
        lines = "\n".join(store_status.session_lines(self.host))
        limit = launchd_agent.SESSION_CALL_TIMEOUT_S
        self.assertEqual(self.limits[0], limit)
        self.assertEqual(len(self.limits), 2)
        self.assertIn("the server agent was not checked", lines)
        self.assertIn("the export agent was not checked", lines)
        self.assertNotIn("not loaded", lines)

    def test_status_itself_keeps_the_full_limit(self) -> None:
        store_status.gather_status(self.host)
        full = launchd_agent.LAUNCHCTL_TIMEOUT_S
        self.assertEqual(self.limits, [full, full])


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
