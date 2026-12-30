"""A status that only ran out of time: exit 75, marked, and never a fault.

A busy machine answers late. When that is the only thing wrong, status exits
`EXIT_TIMED_OUT` in both its forms and each late reason carries `timed_out`; a real
problem beside it keeps its own exit code, and a refused connection is a real problem.
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import sqlite3
import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_store_status import StatusCase  # noqa: E402 - its healthy installed store
import _store_cli_fixtures as cli  # noqa: E402
import _store_host_fixtures as kits  # noqa: E402
import launchd_agent  # noqa: E402 - on sys.path once the fixtures are imported
import status_report  # noqa: E402 - on sys.path once store_report is imported
import store_config  # noqa: E402 - on sys.path once the fixtures are imported
import store_db  # noqa: E402 - on sys.path once the fixtures are imported
import store_report  # noqa: E402 - on sys.path once the fixtures are imported
import store_status  # noqa: E402 - on sys.path once the fixtures are imported
from store_report import Reason, StatusReport  # noqa: E402

LATE = Reason(store_report.CANNOT_JUDGE, "slow", timed_out=True)
BROKEN = Reason(store_report.NEEDS_ATTENTION, "broken")
UNREAD = Reason(store_report.CANNOT_JUDGE, "unread")


def hung(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
    """A command that never answers inside its limit."""
    raise subprocess.TimeoutExpired(list(argv), timeout)


class FrameTests(unittest.TestCase):
    """The shared frame's exit code, text, and JSON for a late report."""

    def test_the_code_is_launchd_agents_own(self) -> None:
        self.assertEqual(store_report.EXIT_TIMED_OUT, launchd_agent.EXIT_TIMED_OUT)

    def test_a_reason_is_the_kits_own_so_no_copy_can_drop_its_mark(self) -> None:
        self.assertIs(store_report.Reason, status_report.Reason)

    def test_only_timeouts_exit_75_and_a_real_problem_keeps_its_code(self) -> None:
        cases = {
            (LATE,): 75,
            (LATE, LATE): 75,
            (LATE, BROKEN): 1,
            (LATE, UNREAD): 2,
            (BROKEN, UNREAD, LATE): 2,
        }
        for reasons, code in cases.items():
            with self.subTest(reasons=reasons):
                self.assertEqual(StatusReport((), reasons).exit_code, code)

    def test_the_text_says_cannot_judge_with_the_code(self) -> None:
        lines = store_report.format_lines("invented", StatusReport((), (LATE,)))
        self.assertEqual(lines[0], "invented: CANNOT JUDGE (exit 75)")

    def test_the_json_marks_each_late_reason_and_no_other(self) -> None:
        made = store_report.report_json(StatusReport((), (LATE, BROKEN)), tool="store")
        self.assertEqual(
            made["reasons"],
            [
                {"kind": "cannot judge", "text": "slow", "timed_out": True},
                {"kind": "needs attention", "text": "broken"},
            ],
        )
        # A slow read listed first must not sum a real problem up as slowness.
        self.assertEqual((made["exit_code"], made["summary"]), (1, "broken"))

    def test_an_older_reader_still_finds_every_key_it_knows(self) -> None:
        made = store_report.report_json(StatusReport((), (LATE,)), tool="store")
        self.assertEqual((made["format"], made["exit_code"]), (1, 75))
        self.assertEqual((made["verdict"], made["summary"]), ("cannot judge", "slow"))

    def test_the_session_budget_and_call_limit_stay_short(self) -> None:
        self.assertEqual(store_report.SESSION_BUDGET_S, 20.0)
        self.assertEqual(launchd_agent.SESSION_CALL_TIMEOUT_S, 10.0)


class SlowStoreTests(StatusCase):
    """An installed, healthy store on a machine too busy to answer in time."""

    def slow_launchctl(self) -> None:
        """Make every launchctl call run out of time."""
        launchctl = dataclasses.replace(self.kit.host.launchctl, run=hung)
        self.kit.host = dataclasses.replace(self.kit.host, launchctl=launchctl)

    def assert_only_late(self, text: str) -> None:
        """Status exits 75, its one reason marked late and holding `text`."""
        report = self.report()
        self.assertEqual(report.exit_code, 75, report.reasons)
        self.assertEqual([r.timed_out for r in report.reasons], [True])
        self.assertIn(text, report.reasons[0].text)

    def test_unread_agents_alone_exit_75_in_both_forms(self) -> None:
        self.slow_launchctl()
        self.assertEqual(self.report().exit_code, 75)
        self.assertEqual(cli.run_cli(self.kit, "status").code, 75)
        self.kit.out.truncate(0)
        self.kit.out.seek(0)
        ran = cli.run_cli(self.kit, "status", "--json")
        made = json.loads(ran.out)
        self.assertEqual((ran.code, made["exit_code"]), (75, 75))
        self.assertTrue(all(reason["timed_out"] for reason in made["reasons"]))

    def test_a_real_problem_beside_a_late_read_exits_1(self) -> None:
        self.slow_launchctl()
        self.exported(hours_ago=49)
        report = self.report()
        self.assertEqual(report.exit_code, 1)
        made = store_report.report_json(report, tool="store")
        self.assertEqual(made["summary"], "the last successful export is 49 hours old")

    def test_a_server_late_at_every_wait_is_slow_not_silent(self) -> None:
        late = store_status.Answer.LATE
        with mock.patch.object(store_status, "probe", return_value=late):
            self.assert_only_late("did not answer in time")
            row = dict(self.report().rows)["server"]
        self.assertEqual(row, "no answer in time")

    def test_a_refused_connection_beside_late_agents_is_a_real_failure(self) -> None:
        self.slow_launchctl()
        self.rewrite(dataclasses.replace(self.config, port=kits.free_user_port()))
        self.assertEqual(self.report().exit_code, 1)

    def test_status_does_not_call_git_when_git_hangs(self) -> None:
        self.kit.host = dataclasses.replace(self.kit.host, run=hung)
        self.assertEqual(self.report().exit_code, store_report.EXIT_HEALTHY)

    def test_status_does_not_call_git_when_git_is_missing(self) -> None:
        def missing(
            _argv: Sequence[str], _timeout: float
        ) -> subprocess.CompletedProcess[str]:
            raise FileNotFoundError("git")  # pragma: no cover - status never calls git

        self.kit.host = dataclasses.replace(self.kit.host, run=missing)
        self.assertEqual(self.report().exit_code, store_report.EXIT_HEALTHY)

    def test_status_validates_config_without_calling_git(self) -> None:
        # Regression: a GUI caller without macOS iCloud Drive permission gets git
        # exit 128 on export_destination, which must not abort read-only status.
        self.kit.git.calls.clear()
        self.kit.git.tree_err = "fatal: Operation not permitted"
        report = self.report()
        self.assertEqual(report.exit_code, store_report.EXIT_HEALTHY)
        self.assertEqual(self.kit.git.calls, [])

        # Non-git config rules (port, export_time, absolute path) are still enforced.
        for bad, expected in (
            (dataclasses.replace(self.config, port=1), "store_port"),
            (dataclasses.replace(self.config, export_time="99:99"), "HH:MM"),
            (
                dataclasses.replace(self.config, export_destination=Path("relative")),
                "absolute path",
            ),
        ):
            with self.subTest(expected=expected):
                self.rewrite(bad)
                bad_report = self.report()
                self.assertEqual(bad_report.exit_code, store_report.EXIT_CANNOT_JUDGE)
                self.assertIn(expected, bad_report.reasons[0].text)

    def test_a_database_locked_past_the_wait_is_late(self) -> None:
        store_db.open_store(self.database).close()
        holder = sqlite3.connect(self.database, isolation_level=None)
        # An exclusive lock outside WAL is what a reader cannot read past.
        with contextlib.closing(holder):
            holder.execute("PRAGMA journal_mode=DELETE")
            holder.execute("BEGIN EXCLUSIVE")
            with mock.patch.object(store_status, "PROBE_TIMEOUT_S", 0.05):
                self.assert_only_late("the database was not read")


class ConfigTimeoutTests(unittest.TestCase):
    """The config check tells a late git from one that refused."""

    def test_only_a_late_git_is_a_timeout(self) -> None:
        with self.assertRaises(store_config.ConfigTimeout):
            store_config.inside_work_tree(Path.cwd(), hung)
        self.assertTrue(
            issubclass(store_config.ConfigTimeout, store_config.ConfigError)
        )


class LockTests(unittest.TestCase):
    """A held lock is known by SQLite's own result code, never by its message."""

    def test_an_error_with_another_code_or_none_is_not_a_held_lock(self) -> None:
        self.assertFalse(
            store_db.lock_timed_out(sqlite3.OperationalError("database is locked"))
        )
        with contextlib.closing(sqlite3.connect(":memory:")) as conn:
            with self.assertRaises(sqlite3.OperationalError) as caught:
                conn.execute("SELECT * FROM absent")
        self.assertFalse(store_db.lock_timed_out(caught.exception))


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
