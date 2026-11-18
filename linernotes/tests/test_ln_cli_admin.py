"""Tests for linernotes' admin commands through `main`: status, install and uninstall."""

from __future__ import annotations

import contextlib
import io
import json
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

import _ln_fixtures  # noqa: F401 - the tripwire, and src/ on sys.path
import _ln_host_fixtures
import ln_agents
import ln_paths
from _ln_host_fixtures import Kit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import linernotes  # noqa: E402 - the entry point, one folder up
import ln_status  # noqa: E402 - on sys.path once the fixtures are imported
import store_report  # noqa: E402 - on sys.path once linernotes is imported

PROG = "listensmith linernotes"
#: The Monitor's source holding its limit on a status command, from the project root.
_STATUS_COMMANDS = Path("monitor/app/Sources/MonitorCore/StatusCommands.swift")
#: That limit's declaration, in seconds.
_MONITOR_LIMIT = re.compile(r"static let timeoutSeconds: Double = (?P<seconds>[0-9.]+)")


class AdminCase(unittest.TestCase):
    def setUp(self) -> None:
        self.kit: Kit = _ln_host_fixtures.make_kit(self)
        self.albums = self.kit.home / "Albums"
        self.albums.mkdir()

    def main(self, *argv: str) -> int:
        return linernotes.main(list(argv), prog=PROG, host=self.kit.host)

    def plist(self, label: str) -> Path:
        return self.kit.home / "Library" / "LaunchAgents" / f"{label}.plist"


class StatusTest(AdminCase):
    def test_not_installed_is_2_and_the_session_check_prints_nothing_and_0(
        self,
    ) -> None:
        self.assertEqual(self.main("status"), 2)
        self.assertTrue(
            self.kit.out.getvalue().startswith(
                "listensmith linernotes: CANNOT JUDGE (exit 2)"
            )
        )
        self.kit.out.truncate(0)
        self.kit.out.seek(0)
        self.assertEqual(self.main("status", "--session-check"), 0)
        self.assertEqual(self.kit.out.getvalue(), "")

    def test_a_due_problem_is_1_and_its_session_line_still_exits_0(self) -> None:
        self.assertEqual(self.main("install"), 0)
        self.kit.launchd.loaded.clear()
        self.assertEqual(self.main("status"), 1)
        self.kit.out.truncate(0)
        self.kit.out.seek(0)
        self.assertEqual(self.main("status", "--session-check"), 0)
        self.assertIn("the watch agent is absent", self.kit.out.getvalue())

    def test_json_is_one_line_with_the_text_forms_exit(self) -> None:
        self.assertEqual(self.main("install"), 0)
        self.kit.launchd.loaded.clear()
        self.kit.out.truncate(0)
        self.kit.out.seek(0)
        code = self.main("status", "--json")
        lines = self.kit.out.getvalue().splitlines()
        self.assertEqual(len(lines), 1)
        made = json.loads(lines[0])
        self.assertEqual((code, made["tool"], made["exit_code"]), (1, "linernotes", 1))
        self.assertIn("the watch agent is absent", made["summary"])
        self.assertEqual(self.main("status"), code)

    def test_json_gathers_within_the_json_budget_and_text_unbounded(self) -> None:
        with mock.patch.object(ln_status, "gather", wraps=ln_status.gather) as gathered:
            self.main("status", "--json")
            self.main("status")
        budgets = [call.kwargs.get("budget_s") for call in gathered.call_args_list]
        self.assertEqual(budgets, [store_report.JSON_BUDGET_S, None])

    def test_the_json_budget_fits_inside_the_monitors_limit(self) -> None:
        root = Path(linernotes.__file__).resolve().parents[1]
        limit = _MONITOR_LIMIT.search((root / _STATUS_COMMANDS).read_text("utf-8"))
        assert limit is not None, f"no timeoutSeconds in {_STATUS_COMMANDS}"
        self.assertLess(store_report.JSON_BUDGET_S, float(limit["seconds"]))

    def test_json_with_the_session_check_is_refused(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as stop:
            self.main("status", "--json", "--session-check")
        self.assertEqual(stop.exception.code, 2)
        self.assertIn("not allowed with", err.getvalue())
        self.assertEqual(self.kit.out.getvalue(), "")


class InstallTest(AdminCase):
    def test_writes_both_plists_into_the_temp_homes_launch_agents(self) -> None:
        code = self.main("install", "--albums", str(self.albums), "--daily")
        self.assertEqual(code, 0)
        self.assertTrue(self.plist(ln_agents.WATCH_LABEL).is_file())
        self.assertTrue(self.plist(ln_agents.DAILY_LABEL).is_file())
        self.assertEqual(ln_paths.read_albums_dir(self.kit.home), self.albums)
        self.assertEqual(
            self.kit.out.getvalue(),
            f"installed: {ln_agents.WATCH_LABEL} and {ln_agents.DAILY_LABEL}\n",
        )
        self.assertEqual(self.main("status"), 0)

    def test_without_daily_says_so(self) -> None:
        self.main("install", "--albums", str(self.albums), "--daily")
        self.kit.out.truncate(0)
        self.kit.out.seek(0)
        self.assertEqual(self.main("install"), 0)
        self.assertEqual(
            self.kit.out.getvalue(),
            f"installed: {ln_agents.WATCH_LABEL}; removed: {ln_agents.DAILY_LABEL}\n",
        )

    def test_a_linked_worktree_is_one_error_line_and_2(self) -> None:
        self.kit.git.git_dir = "/invented/repo/.git/worktrees/lane"
        self.kit.git.common_dir = "/invented/repo/.git"
        self.assertEqual(self.main("install", "--albums", str(self.albums)), 2)
        self.assertIn("ERROR: ", self.kit.err.getvalue())
        self.assertIn("linked git worktree", self.kit.err.getvalue())
        self.assertFalse(self.plist(ln_agents.WATCH_LABEL).exists())


class UninstallTest(AdminCase):
    def test_removes_the_agents_and_says_what_it_kept(self) -> None:
        self.main("install", "--albums", str(self.albums), "--daily")
        self.kit.out.truncate(0)
        self.kit.out.seek(0)
        self.assertEqual(self.main("uninstall"), 0)
        self.assertFalse(self.plist(ln_agents.WATCH_LABEL).exists())
        self.assertFalse(self.plist(ln_agents.DAILY_LABEL).exists())
        self.assertEqual(
            self.kit.out.getvalue(),
            "uninstalled both agents; cache, overrides and config kept\n",
        )


class RealHostTest(AdminCase):
    def test_main_without_a_host_builds_the_real_one(self) -> None:
        with mock.patch.object(linernotes, "real_host", return_value=self.kit.host):
            self.assertEqual(linernotes.main(["status"], prog=PROG), 2)
        self.assertIn("CANNOT JUDGE", self.kit.out.getvalue())


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
