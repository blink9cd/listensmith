"""A linernotes status that only ran out of time exits 75; a real problem keeps its code."""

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

import _ln_fixtures  # noqa: F401 - the tripwire, and src/ on sys.path
import _ln_host_fixtures
import ln_agents
import ln_cache
import ln_paths
import ln_read
import ln_status
import ln_store_read
import store_report

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import linernotes  # noqa: E402 - the entry point, one folder up


def hung(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
    """A launchctl call that never answers inside its limit."""
    raise subprocess.TimeoutExpired(list(argv), timeout)


class SlowTest(unittest.TestCase):
    """An installed linernotes on a machine too busy to answer in time."""

    def setUp(self) -> None:
        self.kit = _ln_host_fixtures.make_kit(self)
        albums = self.kit.home / "Albums"
        albums.mkdir()
        ln_agents.install(self.kit.host, albums=albums, daily=True)

    def main(self, *argv: str) -> int:
        """The command line on the kit, giving its exit code."""
        return linernotes.main(
            list(argv), prog="listensmith linernotes", host=self.kit.host
        )

    def slow_launchctl(self) -> None:
        """Make every launchctl call run out of time."""
        launchctl = dataclasses.replace(self.kit.host.launchctl, run=hung)
        self.kit.host = dataclasses.replace(self.kit.host, launchctl=launchctl)

    def test_unread_agents_alone_exit_75_in_both_forms(self) -> None:
        self.slow_launchctl()
        self.assertEqual(self.main("status"), 75)
        self.kit.out.truncate(0)
        self.kit.out.seek(0)
        code = self.main("status", "--json")
        made = json.loads(self.kit.out.getvalue())
        self.assertEqual((code, made["exit_code"]), (75, 75))
        self.assertEqual([r.get("timed_out") for r in made["reasons"]], [True, True])

    def test_a_real_problem_beside_a_late_read_exits_1(self) -> None:
        self.slow_launchctl()
        overrides = ln_paths.paths_for(self.kit.home).overrides_file
        overrides.parent.mkdir(parents=True, exist_ok=True)
        overrides.write_text("not = = toml\n", encoding="utf-8", newline="\n")
        self.assertEqual(self.main("status"), 1)
        self.kit.out.truncate(0)
        self.kit.out.seek(0)
        self.assertEqual(self.main("status", "--json"), 1)
        made = json.loads(self.kit.out.getvalue())
        self.assertIn("the overrides file is refused", made["summary"])

    def test_a_cache_locked_past_the_wait_is_late(self) -> None:
        path = ln_paths.paths_for(self.kit.home).cache_db
        ln_cache.open_cache(path).close()
        with contextlib.closing(sqlite3.connect(path, isolation_level=None)) as holder:
            # An exclusive lock outside WAL is what a reader cannot read past.
            holder.execute("PRAGMA journal_mode=DELETE")
            holder.execute("BEGIN EXCLUSIVE")
            with mock.patch.object(ln_read, "READ_TIMEOUT_S", 0.05):
                report = ln_status.gather(self.kit.host)
        self.assertEqual(report.exit_code, 75, report.reasons)
        self.assertIn("the cache was not read", report.reasons[0].text)
        self.assertEqual(dict(report.rows)["cache"], "not read in time")

    def spend_launchctl(self) -> list[float]:
        """Make each launchctl call take its whole limit; the limits, as they are given."""
        limits: list[float] = []

        def spent(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            limits.append(timeout)
            self.kit.launchd.time += timeout
            return hung(argv, timeout)

        launchctl = dataclasses.replace(self.kit.host.launchctl, run=spent)
        self.kit.host = dataclasses.replace(self.kit.host, launchctl=launchctl)
        return limits

    def test_hung_agents_leave_time_for_every_lock_wait(self) -> None:
        limits = self.spend_launchctl()
        path = ln_paths.paths_for(self.kit.home).cache_db
        ln_cache.open_cache(path).close()
        budget_s = store_report.JSON_BUDGET_S
        real = ln_store_read.open_readonly
        with mock.patch.object(ln_store_read, "open_readonly", side_effect=real) as one:
            report = ln_status.gather(self.kit.host, budget_s=budget_s)
        self.assertEqual(report.exit_code, 75, report.reasons)
        # Both agents are asked, neither past its share, and the cache keeps its own wait.
        self.assertEqual(limits, [store_report.BUDGETED_CALL_TIMEOUT_S] * 2)
        one.assert_called_once_with(path, timeout=ln_read.READ_TIMEOUT_S)

    def test_every_limit_adds_up_inside_the_json_budget(self) -> None:
        agents = 2 * store_report.BUDGETED_CALL_TIMEOUT_S
        locks = ln_read.READ_TIMEOUT_S + ln_store_read.STORE_TIMEOUT_S
        self.assertLessEqual(agents + locks, store_report.JSON_BUDGET_S)

    def test_stalled_passes_beside_an_unread_watch_agent_exit_1(self) -> None:
        self.spend_launchctl()
        path = ln_paths.paths_for(self.kit.home).cache_db
        then = int(self.kit.host.now().timestamp() - ln_status.STALE_AFTER_S - 60)
        with contextlib.closing(ln_cache.open_cache(path)) as conn:
            ln_cache.set_meta(conn, ln_cache.PASS_OK_AT, str(then))
            conn.commit()
        report = ln_status.gather(self.kit.host, budget_s=store_report.JSON_BUDGET_S)
        self.assertEqual(report.exit_code, 1, report.reasons)
        self.assertIn("has not finished a pass since", report.reasons[-1].text)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
