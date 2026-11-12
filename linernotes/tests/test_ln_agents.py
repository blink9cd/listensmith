"""Tests for ln_agents: the watch and daily LaunchAgents, through a fake launchctl and git."""

from __future__ import annotations

import dataclasses
import os
import plistlib
import subprocess
import unittest
from pathlib import Path

import _ln_fixtures  # noqa: F401 - the tripwire, and src/ on sys.path
import _ln_host_fixtures
import ln_agents
import ln_cache
import ln_paths
from _ln_host_fixtures import NOT_A_REPO_ERR, NOT_A_REPO_RC, PYTHON, Kit


class AgentsCase(unittest.TestCase):
    def setUp(self) -> None:
        self.kit: Kit = _ln_host_fixtures.make_kit(self)
        self.albums = self.kit.home / "Music" / "Albums"
        self.albums.mkdir(parents=True)
        self.paths = ln_paths.paths_for(self.kit.home)

    def plist(self, label: str) -> dict[str, object]:
        path = ln_agents.plist_path(self.kit.home, label)
        return dict(plistlib.loads(path.read_bytes()))


class InstallTest(AgentsCase):
    def test_the_watch_agent_is_kept_alive_running_watch(self) -> None:
        ln_agents.install(self.kit.host, albums=None, daily=False)
        plist = self.plist(ln_agents.WATCH_LABEL)
        script = str(self.kit.host.script)
        self.assertEqual(plist["ProgramArguments"], [PYTHON, script, "watch"])
        self.assertIs(plist["KeepAlive"], True)
        logs = self.paths.root / "logs"
        self.assertEqual(plist["StandardOutPath"], str(logs / "watch.out.log"))
        self.assertEqual(plist["StandardErrorPath"], str(logs / "watch.err.log"))
        self.assertTrue(logs.is_dir())
        self.assertEqual(self.kit.launchd.loaded, {ln_agents.WATCH_LABEL})
        self.assertFalse(
            ln_agents.plist_path(self.kit.home, ln_agents.DAILY_LABEL).exists()
        )

    def test_daily_adds_a_0530_bulk_and_albums_writes_the_config(self) -> None:
        ln_agents.install(self.kit.host, albums=self.albums, daily=True)
        plist = self.plist(ln_agents.DAILY_LABEL)
        script = str(self.kit.host.script)
        self.assertEqual(plist["ProgramArguments"], [PYTHON, script, "bulk"])
        self.assertEqual(plist["StartCalendarInterval"], {"Hour": 5, "Minute": 30})
        self.assertEqual(
            plist["StandardOutPath"], str(self.paths.root / "logs" / "daily.out.log")
        )
        self.assertEqual(ln_paths.read_albums_dir(self.kit.home), self.albums)
        self.assertEqual(
            self.kit.launchd.loaded, {ln_agents.WATCH_LABEL, ln_agents.DAILY_LABEL}
        )

    def test_daily_uses_the_configured_folder_when_none_is_given(self) -> None:
        ln_paths.write_albums_dir(self.kit.home, self.albums)
        ln_agents.install(self.kit.host, albums=None, daily=True)
        self.assertIn(ln_agents.DAILY_LABEL, self.kit.launchd.loaded)

    def test_daily_with_no_folder_anywhere_is_refused_before_anything(self) -> None:
        with self.assertRaisesRegex(ln_agents.InstallError, "--albums"):
            ln_agents.install(self.kit.host, albums=None, daily=True)
        self.assertEqual(self.kit.launchd.calls, [])

    def test_a_missing_albums_folder_is_refused(self) -> None:
        with self.assertRaisesRegex(ln_agents.InstallError, "does not exist"):
            ln_agents.install(self.kit.host, albums=self.albums / "gone", daily=False)
        self.assertIsNone(ln_paths.read_albums_dir(self.kit.home))

    def test_a_relative_albums_folder_is_stored_absolute(self) -> None:
        cwd = os.getcwd()
        self.addCleanup(os.chdir, cwd)
        os.chdir(self.kit.home / "Music")
        ln_agents.install(self.kit.host, albums=Path("Albums"), daily=True)
        self.assertEqual(ln_paths.read_albums_dir(self.kit.home), self.albums.resolve())

    def test_a_tilde_albums_folder_is_the_hosts_home(self) -> None:
        ln_agents.install(self.kit.host, albums=Path("~/Music/Albums"), daily=False)
        self.assertEqual(ln_paths.read_albums_dir(self.kit.home), self.albums.resolve())

    def test_without_daily_an_installed_daily_agent_is_removed(self) -> None:
        ln_agents.install(self.kit.host, albums=self.albums, daily=True)
        ln_agents.install(self.kit.host, albums=None, daily=False)
        self.assertEqual(self.kit.launchd.loaded, {ln_agents.WATCH_LABEL})
        self.assertFalse(
            ln_agents.plist_path(self.kit.home, ln_agents.DAILY_LABEL).exists()
        )


class LinkedWorktreeTest(AgentsCase):
    def test_a_linked_worktree_is_refused(self) -> None:
        self.kit.git.git_dir = "/invented/repo/.git/worktrees/lane"
        self.kit.git.common_dir = "/invented/repo/.git"
        with self.assertRaisesRegex(
            ln_agents.InstallError,
            "run install from a clone, not a linked git worktree",
        ):
            ln_agents.install(self.kit.host, albums=self.albums, daily=True)
        self.assertEqual(self.kit.launchd.calls, [])
        self.assertIsNone(ln_paths.read_albums_dir(self.kit.home))

    def test_the_primary_checkout_installs(self) -> None:
        ln_agents.refuse_linked_worktree(self.kit.host)
        self.assertEqual(self.kit.git.calls[0][-2:], ["--git-dir", "--git-common-dir"])

    def test_a_folder_outside_every_repository_installs(self) -> None:
        self.kit.git.rc, self.kit.git.err = NOT_A_REPO_RC, NOT_A_REPO_ERR
        ln_agents.refuse_linked_worktree(self.kit.host)

    def test_another_git_failure_is_refused(self) -> None:
        self.kit.git.rc, self.kit.git.err = NOT_A_REPO_RC, "fatal: invented failure\n"
        with self.assertRaisesRegex(ln_agents.InstallError, "could not say"):
            ln_agents.refuse_linked_worktree(self.kit.host)

    def test_a_git_that_cannot_run_is_refused(self) -> None:
        def broken(argv: object, timeout: float) -> subprocess.CompletedProcess[str]:
            raise OSError("no git")

        host = dataclasses.replace(self.kit.host, run=broken)
        with self.assertRaisesRegex(ln_agents.InstallError, "could not ask git"):
            ln_agents.refuse_linked_worktree(host)


class UninstallTest(AgentsCase):
    def test_removes_both_agents_and_keeps_the_data(self) -> None:
        ln_agents.install(self.kit.host, albums=self.albums, daily=True)
        ln_cache.open_cache(self.paths.cache_db).close()
        ln_agents.uninstall(self.kit.host)
        self.assertEqual(self.kit.launchd.loaded, set())
        for label in (ln_agents.WATCH_LABEL, ln_agents.DAILY_LABEL):
            self.assertFalse(ln_agents.plist_path(self.kit.home, label).exists())
        self.assertTrue(self.paths.cache_db.exists())
        self.assertEqual(ln_paths.read_albums_dir(self.kit.home), self.albums)

    def test_uninstalling_nothing_is_fine(self) -> None:
        ln_agents.uninstall(self.kit.host)
        self.assertEqual(self.kit.launchd.loaded, set())


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
