"""Tests for rl_health and `/status`: each piece's own `status --json`, gathered off the request.

Every command but one runs through an injected runner, so no test starts a real process;
the one live test runs the real dispatcher's `relay status --json` under a temporary
`HOME`, where nothing is installed, so it reads and changes nothing of this machine's.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from unittest import mock

import _rl_fixtures
import _rl_server_fixtures as fx
import rl_health
import rl_server
from rl_health import StatusBoard
from rl_patience import LastAnswers

#: How long a test waits for the refresher to finish a gather.
WAIT_S = 10.0
#: The most `close` may wait for a hung command: well inside launchd's 20 s ExitTimeOut,
#: which also covers the relay's other shutdown steps.
CLOSE_BOUND_S = 5.0
#: The Monitor's display names, in its menu's order (StatusCommands.swift).
NAMES = {"relay": "Relay", "store": "Store", "linernotes": "Linernotes"}
ALL_NAMES = {"scrobbler": "Scrobbler", **NAMES}


def answer(tool: str, code: int = 0, **changes: Any) -> str:
    """An invented `status --json` answer for `tool`, as `store_report.report_json` prints."""
    verdicts = {0: "healthy", 1: "needs attention", 2: "cannot judge"}
    document: dict[str, Any] = {
        "format": 1, "tool": tool, "exit_code": code, "verdict": verdicts[code],
        "summary": verdicts[code], "rows": [["listens", "1200"]], "reasons": [],
        **changes,
    }  # fmt: skip
    return json.dumps(document)


class FakeRunner:
    """Answers each tool's command from `answers`; an exception there is raised instead."""

    def __init__(self, answers: dict[str, tuple[int, str] | Exception]) -> None:
        self.answers = answers
        self.calls: list[tuple[tuple[str, ...], float]] = []
        self.release = threading.Event()
        self.release.set()

    def __call__(self, argv: Sequence[str], timeout: float) -> tuple[int, str]:
        self.calls.append((tuple(argv), timeout))
        self.release.wait(WAIT_S)
        tool = "scrobbler" if argv[2] == "status" else argv[2]
        found = self.answers[tool]
        if isinstance(found, Exception):
            raise found
        return found


def commands() -> tuple[rl_health.Command, ...]:
    return rl_health.status_commands("python-invented", rl_health.DISPATCHER)


def last_answers() -> LastAnswers:
    """No answers yet, on clocks that stand still."""
    return LastAnswers(clock=lambda: 1000.0, awake=lambda: 0.0)


class CommandsTest(unittest.TestCase):
    def test_each_piece_is_asked_as_the_monitor_asks_in_its_order(self) -> None:
        dispatcher = str(rl_health.DISPATCHER)
        self.assertEqual(
            commands(),
            tuple((tool, ("python-invented", dispatcher, tool, "status", "--json"))
                  for tool in ("relay", "store", "linernotes")),
        )  # fmt: skip
        self.assertEqual(rl_health.DISPATCHER.name, "listensmith.py")
        self.assertTrue(rl_health.DISPATCHER.is_file())
        self.assertEqual(rl_health.PIECES, tuple(ALL_NAMES.items()))

    def test_with_a_scrobbler_it_comes_first_before_the_dispatched_pieces(self) -> None:
        script = Path("/invented/apple_music_toolbox/scrobbler/scrobbler.py")
        found = rl_health.status_commands(
            "python-invented", rl_health.DISPATCHER, scrobbler=script
        )
        self.assertEqual(
            found,
            (
                ("scrobbler", ("python-invented", str(script), "status", "--json")),
                *commands(),
            ),
        )

    def test_without_a_scrobbler_it_is_omitted(self) -> None:
        self.assertEqual(
            rl_health.status_commands(
                "python-invented", rl_health.DISPATCHER, scrobbler=None
            ),
            commands(),
        )


class PieceTest(unittest.TestCase):
    def test_an_answer_is_its_verdict_summary_and_rows(self) -> None:
        self.assertEqual(
            rl_health.piece_of("store", 1, answer("store", 1, summary="the export is old")),
            {"tool": "store", "name": "Store", "verdict": "needs attention",
             "summary": "the export is old", "rows": [["listens", "1200"]]},
        )  # fmt: skip

    def assert_unjudged(self, piece: rl_health.PieceJson, problem: str) -> None:
        self.assertEqual(piece["verdict"], "cannot judge")
        self.assertEqual(piece["summary"], problem)
        self.assertEqual(piece["rows"], [])

    def test_an_answer_that_is_not_status_json_cannot_be_judged(self) -> None:
        bad = ("not json", "[]", answer("store", format=2), answer("store", rows="x"),
               answer("store", rows=[["a"]]), answer("store", rows=[["a", 1]]),
               answer("store", verdict=3), answer("store", summary=None),
               answer("store", exit_code="0"), "x" * (rl_health.MAX_ANSWER_CHARS + 1))  # fmt: skip
        for output in bad:
            with self.subTest(output=output[:40]):
                self.assert_unjudged(
                    rl_health.piece_of("store", 0, output),
                    "the answer was not status JSON (exit 0)",
                )

    def test_an_answer_for_another_tool_or_exit_cannot_be_judged(self) -> None:
        self.assert_unjudged(
            rl_health.piece_of("store", 0, answer("relay")),
            "the answer was for relay, not store",
        )
        self.assert_unjudged(
            rl_health.piece_of("store", 1, answer("store", 0)),
            "the answer says exit 0 but the command exited 1",
        )

    def test_a_command_that_hangs_is_slow_and_one_that_cannot_start_is_not(
        self,
    ) -> None:
        run = FakeRunner({
            "store": subprocess.TimeoutExpired(["invented"], 20.0),
            "relay": FileNotFoundError(2, "invented"),
        })  # fmt: skip
        with self.assertRaises(rl_health.SlowError):
            rl_health.ask("store", ("p", "d", "store"), run)
        self.assert_unjudged(
            rl_health.ask("relay", ("p", "d", "relay"), run),
            "the status command could not start: FileNotFoundError",
        )
        self.assertEqual(
            [timeout for _, timeout in run.calls], [rl_health.COMMAND_TIMEOUT_S] * 2
        )

    def test_a_command_that_fails_otherwise_cannot_be_judged_by_class(self) -> None:
        for error in (RuntimeError("invented"), ValueError("invented"),
                      subprocess.CalledProcessError(1, ["invented"])):  # fmt: skip
            with self.subTest(error=type(error).__name__):
                run = FakeRunner({"store": error})
                self.assert_unjudged(
                    rl_health.ask("store", ("p", "d", "store"), run),
                    f"the status command failed: {type(error).__name__}",
                )

    def test_gather_asks_each_in_order_and_stops_when_told(self) -> None:
        run = FakeRunner({tool: (0, answer(tool)) for tool in NAMES})
        pieces = rl_health.gather(commands(), run, lambda: False, last_answers())
        self.assertEqual([piece["name"] for piece in pieces], list(NAMES.values()))
        self.assertEqual(
            rl_health.gather(commands(), run, lambda: True, last_answers()), []
        )

    def test_scrobbler_piece_and_gather_order_match_the_monitor(self) -> None:
        self.assertEqual(
            rl_health.piece_of("scrobbler", 0, answer("scrobbler"))["name"], "Scrobbler"
        )
        self.assertEqual(
            rl_health.unjudged("scrobbler", "timed out")["name"], "Scrobbler"
        )
        script = Path("/invented/apple_music_toolbox/scrobbler/scrobbler.py")
        four = rl_health.status_commands(
            "python-invented", rl_health.DISPATCHER, scrobbler=script
        )
        run = FakeRunner({tool: (0, answer(tool)) for tool in ALL_NAMES})
        pieces = rl_health.gather(four, run, lambda: False, last_answers())
        self.assertEqual(
            [(piece["tool"], piece["name"]) for piece in pieces],
            list(ALL_NAMES.items()),
        )


class BoardTest(unittest.TestCase):
    def setUp(self) -> None:
        self.now = 1000.0
        self.runner = FakeRunner({tool: (0, answer(tool)) for tool in NAMES})
        self.board = StatusBoard(commands=commands(), run=self.runner, clock=self.clock)
        self.addCleanup(self.board.close)

    def clock(self) -> float:
        return self.now

    def settled(self, count: int) -> dict[str, Any]:
        """The board's answer once `count` gathers have run, failing past `WAIT_S`."""
        deadline = time.monotonic() + WAIT_S
        while self.board.gathers < count:
            self.assertLess(time.monotonic(), deadline, "no gather finished")
            time.sleep(0.01)
        return dict(self.board.answer())

    def test_before_the_first_gather_there_are_no_pieces(self) -> None:
        self.runner.release.clear()
        self.board.start()
        self.assertEqual(self.board.answer(), {"format": 1, "pieces": []})
        self.runner.release.set()
        self.assertEqual(len(self.settled(1)["pieces"]), 3)

    def test_a_board_never_started_answers_no_pieces(self) -> None:
        self.assertEqual(self.board.answer(), {"format": 1, "pieces": []})
        self.assertEqual(self.runner.calls, [])

    def test_within_the_ttl_the_newest_gather_is_shared(self) -> None:
        self.board.start()
        self.board.answer()
        self.settled(1)
        self.now += rl_health.STATUS_TTL_S - 1
        for _ in range(5):
            self.board.answer()
        time.sleep(0.05)
        self.assertEqual(self.board.gathers, 1)
        self.assertEqual(len(self.runner.calls), 3)

    def test_past_the_ttl_or_a_clock_set_back_an_answer_asks_again(self) -> None:
        self.board.start()
        self.board.answer()
        self.settled(1)
        self.now += rl_health.STATUS_TTL_S
        self.board.answer()
        self.settled(2)
        self.now -= 5 * rl_health.STATUS_TTL_S
        self.board.answer()
        self.assertEqual(self.settled(3)["pieces"][0]["tool"], "relay")

    def test_a_request_during_a_gather_asks_for_no_second(self) -> None:
        self.runner.release.clear()
        self.board.start()
        self.board.answer()
        deadline = time.monotonic() + WAIT_S
        while not self.runner.calls:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.01)
        self.assertEqual(self.board.answer()["pieces"], [])  # still gathering
        self.runner.release.set()
        self.settled(1)
        time.sleep(0.05)
        self.assertEqual((self.board.gathers, len(self.runner.calls)), (1, 3))

    def test_a_board_with_no_commands_starts_no_thread(self) -> None:
        board = StatusBoard(commands=(), run=self.runner, clock=self.clock)
        board.start()
        self.assertFalse(board.running)
        self.assertEqual(board.answer(), {"format": 1, "pieces": []})
        board.close()
        self.assertEqual((board.gathers, self.runner.calls), (0, []))

    def test_a_runner_that_raises_leaves_the_refresher_gathering(self) -> None:
        self.runner.answers = {tool: RuntimeError("invented") for tool in NAMES}
        self.board.start()
        self.board.answer()
        failed = self.settled(1)["pieces"]
        self.assertEqual(
            {piece["summary"] for piece in failed},
            {"the status command failed: RuntimeError"},
        )
        self.runner.answers = {tool: (0, answer(tool)) for tool in NAMES}
        self.now += rl_health.STATUS_TTL_S
        self.board.answer()
        self.assertEqual(self.settled(2)["pieces"][0]["verdict"], "healthy")
        self.assertTrue(self.board.running)

    def test_a_gather_that_raises_still_clears_the_gathering_flag(self) -> None:
        # Only a defect gets here, as `ask` reads every command's failure as a piece: the
        # thread ends loudly, through the excepthook, but leaves no flag stuck behind it.
        with mock.patch.object(rl_health, "gather", side_effect=RuntimeError("x")), \
             mock.patch.object(threading, "excepthook"):  # fmt: skip
            self.board.start()
            self.board.answer()
            deadline = time.monotonic() + WAIT_S
            while self.board.running:
                self.assertLess(time.monotonic(), deadline, "the refresher ran on")
                time.sleep(0.01)
        self.assertEqual(self.board.gathers, 1)
        with self.board._turn:  # the flag a request reads, private to the board
            self.assertFalse(self.board._gathering)

    def test_close_stops_waiting_for_a_hung_command_within_its_bound(self) -> None:
        self.runner.release.clear()
        self.addCleanup(self.runner.release.set)
        self.board.start()
        self.board.answer()
        deadline = time.monotonic() + WAIT_S
        while not self.runner.calls:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.01)
        started = time.monotonic()
        self.board.close()
        waited = time.monotonic() - started
        self.assertLess(waited, CLOSE_BOUND_S)
        self.assertGreaterEqual(waited, rl_health.CLOSE_WAIT_S - 0.5)
        self.assertTrue(self.board.running)  # abandoned, a daemon, not waited out

    def test_close_cancels_the_command_it_abandons(self) -> None:
        cancel = mock.Mock(side_effect=self.runner.release.set)
        board = StatusBoard(commands=commands(), run=self.runner, cancel=cancel)
        self.runner.release.clear()
        board.start()
        board.answer()
        deadline = time.monotonic() + WAIT_S
        while not self.runner.calls:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.01)
        with mock.patch.object(rl_health, "CLOSE_WAIT_S", 0.05):
            board.close()
        cancel.assert_called_once_with()

    def test_close_stops_the_refresher_mid_gather(self) -> None:
        self.runner.release.clear()
        self.board.start()
        self.board.answer()
        deadline = time.monotonic() + WAIT_S
        while not self.runner.calls:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.01)
        self.board.cancel = cancel = mock.Mock()
        closer = threading.Thread(target=self.board.close)
        closer.start()
        self.runner.release.set()
        closer.join(WAIT_S)
        self.assertFalse(closer.is_alive())
        self.assertFalse(self.board.running)
        self.assertEqual(len(self.runner.calls), 1)  # the rest were never asked
        cancel.assert_not_called()  # nothing was left running to cancel


@unittest.skipIf(sys.platform == "win32", "relay real_host needs POSIX")
class LiveRunnerTest(unittest.TestCase):
    def test_the_real_relay_status_answers_through_the_real_runner(self) -> None:
        home = _rl_fixtures.temp_home(self)
        run = rl_health.real_runner({**os.environ, "HOME": str(home)})
        relay = dict(rl_health.status_commands(sys.executable))["relay"]
        piece = rl_health.ask("relay", relay, run)
        self.assertEqual((piece["tool"], piece["name"]), ("relay", "Relay"))
        self.assertEqual(piece["verdict"], "cannot judge")  # nothing installed there
        self.assertIn("not installed", piece["summary"])


#: A hung status command: it starts a sleeping grandchild, writes both pids, and sleeps.
HUNG_COMMAND = """
import os, subprocess, sys, time
grandchild = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
with open(sys.argv[1] + ".part", "w") as out:
    out.write(f"{os.getpid()} {grandchild.pid}")
os.replace(sys.argv[1] + ".part", sys.argv[1])
time.sleep(60)
"""


def alive(pid: int) -> bool:
    """Whether `pid` names a process this user can still signal, a zombie included."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@unittest.skipIf(sys.platform == "win32", "process-group tree kill is POSIX-only")
class AbandonedCommandTest(unittest.TestCase):
    def setUp(self) -> None:
        self.pids_file = _rl_fixtures.temp_home(self) / "pids"
        self.pids: list[int] = []
        self.addCleanup(self.kill_leftovers)

    def kill_leftovers(self) -> None:
        """Kill whatever a failing run left behind, so no sleeper outlives the suite."""
        for pid in self.pids:
            if alive(pid):
                os.kill(pid, 9)

    def started_pids(self) -> list[int]:
        """The hung command's pid and its grandchild's, once it has written them."""
        deadline = time.monotonic() + WAIT_S
        while not self.pids_file.exists():
            self.assertLess(time.monotonic(), deadline, "the command never started")
            time.sleep(0.01)
        return [int(part) for part in self.pids_file.read_text().split()]

    def test_close_kills_the_command_it_abandons_and_its_tree(self) -> None:
        argv = (sys.executable, "-c", HUNG_COMMAND, str(self.pids_file))
        board = StatusBoard(commands=[("relay", argv)])
        self.addCleanup(board.close)
        with mock.patch.object(rl_health, "CLOSE_WAIT_S", 0.2):
            board.start()
            board.answer()
            self.pids = self.started_pids()
            board.close()
        deadline = time.monotonic() + CLOSE_BOUND_S
        while any(alive(pid) for pid in self.pids):
            self.assertLess(time.monotonic(), deadline, "the abandoned tree lives on")
            time.sleep(0.05)
        # Shown dead: nothing is left to clean up, and a reused pid is never signaled.
        self.pids = []


class TreeRunnerTest(unittest.TestCase):
    def test_a_command_started_after_cancel_is_killed_at_once(self) -> None:
        runner = rl_health.real_runner()
        with mock.patch.object(rl_health, "kill_tree") as kill:
            runner.cancel()  # nothing running yet, so nothing to kill
        kill.assert_not_called()
        started = time.monotonic()
        code, _ = runner((sys.executable, "-c", "import time; time.sleep(60)"), WAIT_S)
        self.assertNotEqual(code, 0)
        self.assertLess(time.monotonic() - started, CLOSE_BOUND_S)

    def test_cancel_with_an_active_pid_kills_its_tree(self) -> None:
        runner = rl_health.real_runner()
        runner._pid = 4242
        with mock.patch.object(rl_health, "kill_tree") as kill:
            runner.cancel()
        kill.assert_called_once_with(4242)

    def test_a_kill_that_cannot_run_is_left_to_the_command_s_timeout(self) -> None:
        for error in (OSError("invented"), ValueError("invented")):
            with self.subTest(error=type(error).__name__), \
                 mock.patch.object(rl_health, "kill_tree", side_effect=error) as kill:  # fmt: skip
                rl_health.TreeRunner._kill(4242)  # raises nothing
            kill.assert_called_once_with(4242)

    def test_an_answer_past_the_limit_is_cut_short_and_refused(self) -> None:
        script = (
            "import sys, time; sys.stdout.write('x' * int(sys.argv[1]));"
            " sys.stdout.flush(); time.sleep(60)"
        )
        argv = (sys.executable, "-c", script, str(rl_health.MAX_ANSWER_BYTES + 10))
        started = time.monotonic()
        code, output = rl_health.real_runner()(argv, WAIT_S)
        self.assertLess(time.monotonic() - started, CLOSE_BOUND_S)  # killed, not waited
        self.assertEqual(len(output), rl_health.MAX_ANSWER_BYTES)
        self.assertIn(
            "not status JSON", rl_health.piece_of("relay", code, output)["summary"]
        )


class StatusRouteTest(fx.ServerCase):
    def test_a_server_given_no_board_answers_no_pieces(self) -> None:
        response = self.read("/status")
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.json(), {"format": 1, "pieces": []})
        self.assertEqual(self.log.getvalue().splitlines(), ["GET status 200"])

    def test_the_board_s_newest_answer_is_served(self) -> None:
        pieces = [rl_health.piece_of("relay", 0, answer("relay"))]
        held = {"format": 1, "pieces": pieces}
        with mock.patch.object(self.server.health, "answer", return_value=held):
            self.assertEqual(self.read("/status").json(), held)

    def test_status_is_refused_off_the_home_network(self) -> None:
        self.assertEqual(self.read("/status", peer=fx.OUTSIDE_PEER).status, 403)

    def test_serving_starts_the_board_and_stopping_closes_it(self) -> None:
        board = mock.Mock(spec=StatusBoard)  # prose: ignore[spec] mock kwarg
        server = rl_server.make_server(
            port=0, bind=fx.LOOPBACK, token=self.token, relay=self.relay,
            local_name=fx.LOCAL, static=self.static, log=self.log, health=board,
        )  # fmt: skip
        self.assertIs(server.health, board)
        with mock.patch.object(server, "serve_forever"):
            rl_server.serve_until_stopped(server, self.relay, out=self.log)
        board.start.assert_called_once_with()
        board.close.assert_called_once_with()


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
