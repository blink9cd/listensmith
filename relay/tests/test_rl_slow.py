"""A relay status that only ran out of time exits 75; a real problem keeps its code."""

from __future__ import annotations

import dataclasses
import json
import subprocess
import time
import unittest
from collections.abc import Sequence
from pathlib import Path

import _rl_fixtures  # noqa: F401 - the tripwire, and src/ on sys.path
import launchd_agent
import rl_cli
import rl_config
import rl_health
import rl_status
import store_config
import store_report
from test_rl_status import StatusTestCase


def hung(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
    """A command that never answers inside its limit."""
    raise subprocess.TimeoutExpired(list(argv), timeout)


class SlowTest(StatusTestCase):
    """An installed, healthy relay on a machine too busy to answer in time."""

    def slow_launchctl(self) -> None:
        """Make every launchctl call run out of time."""
        launchctl = dataclasses.replace(self.kit.host.launchctl, run=hung)
        self.kit.host = dataclasses.replace(self.kit.host, launchctl=launchctl)

    def test_an_unread_agent_alone_exits_75_and_keeps_its_mark_in_json(self) -> None:
        self.slow_launchctl()
        report = self.gather()
        self.assertEqual(report.exit_code, launchd_agent.EXIT_TIMED_OUT)
        made = json.loads(json.dumps(rl_status.report_json(report)))
        self.assertEqual(made["exit_code"], 75)
        self.assertEqual([r.get("timed_out") for r in made["reasons"]], [True])

    def test_a_missing_root_beside_a_late_read_exits_1(self) -> None:
        self.slow_launchctl()
        self.music.rmdir()
        report = self.gather()
        self.assertEqual(report.exit_code, 1)
        made = rl_status.report_json(report)
        self.assertEqual(made["summary"], "1 of 1 music roots is missing")

    def test_a_late_git_leaves_the_config_unjudged_not_refused(self) -> None:
        self.kit.host = dataclasses.replace(self.kit.host, run=hung)
        report = self.gather()
        self.assertEqual(report.exit_code, 75, report.reasons)
        self.assertIn("the config was not checked", report.reasons[0].text)
        self.assertEqual(len(report.reasons), 1)
        self.assertEqual(report.addresses, rl_status.page_addresses(self.config))

    def test_a_missing_root_beside_a_late_git_exits_1(self) -> None:
        self.kit.host = dataclasses.replace(self.kit.host, run=hung)
        self.music.rmdir()
        self.assertEqual(self.gather().exit_code, 1)

    def test_a_config_gone_after_a_late_git_is_not_installed(self) -> None:
        def vanishing(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            rl_config.config_path(self.home).unlink()
            return hung(argv, timeout)

        self.kit.host = dataclasses.replace(self.kit.host, run=vanishing)
        report = self.gather()
        self.assertEqual(report.exit_code, 2, report.reasons)

    def test_a_git_that_cannot_run_is_a_real_failure(self) -> None:
        def missing(
            _argv: Sequence[str], _timeout: float
        ) -> subprocess.CompletedProcess[str]:
            raise FileNotFoundError("git")

        with self.assertRaises(rl_config.RelayConfigError) as caught:
            rl_config.load_config(self.home, missing)
        self.assertNotIsInstance(caught.exception, rl_config.RelayConfigTimeout)

    def test_the_command_exits_75(self) -> None:
        self.slow_launchctl()
        for as_json in (False, True):
            with self.subTest(as_json=as_json):
                args = rl_cli.argparse.Namespace(session_check=False, json=as_json)
                self.assertEqual(rl_cli.run_status(self.kit.host, args), 75)


class LimitTest(unittest.TestCase):
    """The status board's limit holds the budget of the commands it runs."""

    def test_the_relays_calls_add_up_inside_the_json_budget(self) -> None:
        calls = store_config.GIT_TIMEOUT_S + store_report.BUDGETED_CALL_TIMEOUT_S
        self.assertLessEqual(calls, store_report.JSON_BUDGET_S)

    def test_the_boards_limit_holds_the_json_budget(self) -> None:
        self.assertEqual(rl_health.COMMAND_TIMEOUT_S, 60.0)
        self.assertLess(store_report.JSON_BUDGET_S, rl_health.COMMAND_TIMEOUT_S)

    def test_check_path_timeout_raises_relay_config_timeout(self) -> None:
        with self.assertRaises(rl_config.RelayConfigTimeout):
            rl_config.check_path("config", Path.cwd().resolve(), hung)


class BoardTest(unittest.TestCase):
    """The board's own answers while pieces are slow, one gather at a time."""

    WAIT_S = 10.0

    def setUp(self) -> None:
        self.now = 1000.0
        self.awake = 0.0
        self.results: dict[str, tuple[int, str] | Exception] = {
            tool: (0, self.said(tool)) for tool in ("relay", "store")
        }
        self.board = self.new_board()

    def new_board(self) -> rl_health.StatusBoard:
        """A started board asking the relay and the store, as a restart makes one."""
        board = rl_health.StatusBoard(
            commands=[(tool, (tool,)) for tool in ("relay", "store")],
            run=self.run_one,
            clock=lambda: self.now,
            awake=lambda: self.awake,
        )
        self.addCleanup(board.close)
        board.start()
        return board

    def run_one(self, argv: Sequence[str], _timeout: float) -> tuple[int, str]:
        """The result set for the tool `argv` names."""
        found = self.results[argv[0]]
        if isinstance(found, Exception):
            raise found
        return found

    @staticmethod
    def said(tool: str, *reasons: store_report.Reason) -> str:
        """`tool`'s `status --json` with one row and `reasons`."""
        report = store_report.StatusReport((("listens", "1200"),), reasons)
        return json.dumps(store_report.report_json(report, tool=tool))

    def gathered(self, *, after: float = 60.0) -> dict[str, rl_health.PieceJson]:
        """Each piece by its tool, once a gather `after` seconds from now has finished."""
        self.now += after
        self.awake += after
        count = self.board.gathers + 1
        self.board.answer()
        deadline = time.monotonic() + self.WAIT_S
        while self.board.gathers < count:
            self.assertLess(time.monotonic(), deadline, "no gather finished")
            time.sleep(0.01)
        return {piece["tool"]: piece for piece in self.board.answer()["pieces"]}

    def test_a_piece_the_relay_timed_out_or_that_exits_75_keeps_its_answer(
        self,
    ) -> None:
        first = self.gathered()
        came = int(self.now)
        late = store_report.Reason(store_report.CANNOT_JUDGE, "late", timed_out=True)
        self.results["relay"] = subprocess.TimeoutExpired(["relay"], 60.0)
        self.results["store"] = (75, self.said("store", late))
        shown = self.gathered()
        slow = {"as_of": came, "verdict": "healthy", "overdue_hours": None}
        for tool in ("relay", "store"):
            with self.subTest(tool=tool):
                self.assertEqual(shown[tool], {**first[tool], "slow": slow})

    def test_a_real_failure_beside_a_slow_piece_shows_at_once(self) -> None:
        self.gathered()
        broken = store_report.Reason(store_report.NEEDS_ATTENTION, "it broke")
        late = store_report.Reason(store_report.CANNOT_JUDGE, "late", timed_out=True)
        self.results["relay"] = subprocess.TimeoutExpired(["relay"], 60.0)
        self.results["store"] = (1, self.said("store", late, broken))
        store = self.gathered()["store"]
        self.assertEqual(
            (store["verdict"], store["summary"]), ("needs attention", "it broke")
        )
        self.assertNotIn("slow", store)

    def test_an_exit_75_that_is_no_status_answer_is_a_failure(self) -> None:
        self.gathered()
        self.results["store"] = (75, "Traceback")
        self.results["relay"] = (75, self.said("relay"))
        shown = self.gathered()
        self.assertEqual(
            [shown[tool]["summary"] for tool in ("store", "relay")],
            [
                "the answer was not status JSON (exit 75)",
                "the answer says exit 0 but the command exited 75",
            ],
        )

    def test_a_restart_waits_for_a_slow_piece_then_shows_its_answer(self) -> None:
        self.gathered()
        self.board = self.new_board()
        answer, self.results["store"] = (
            self.results["store"],
            subprocess.TimeoutExpired(["store"], 60.0),
        )
        self.assertEqual(self.gathered()["store"]["verdict"], "waiting")
        self.results["store"] = answer
        self.assertEqual(self.gathered()["store"]["verdict"], "healthy")

    def test_an_hour_of_slow_gathers_needs_attention(self) -> None:
        self.gathered()
        self.results["store"] = subprocess.TimeoutExpired(["store"], 60.0)
        shown = [self.gathered(after=300.0)["store"]["verdict"] for _ in range(12)]
        self.assertEqual(shown, ["healthy"] * 11 + ["needs attention"])


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
