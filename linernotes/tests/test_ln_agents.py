"""Tests for ln_agents: the watch and daily LaunchAgents, through a fake launchctl and git."""

from __future__ import annotations

import dataclasses
import json
import os
import plistlib
import subprocess
import sys
import types
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

import _ln_fixtures  # noqa: F401 - the tripwire, and src/ on sys.path
import _ln_host_fixtures
import launchd_agent
import ln_agents
import ln_cache
import ln_host
import ln_paths
import store_agent_env
import store_launcher
from _ln_host_fixtures import PYTHON, Kit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import linernotes  # noqa: E402 - the entry point, one folder up

#: An obvious fake launcher executable, as a healthy `locate` prints it.
LAUNCHER = "/opt/fixture-launcher/Listensmith Launcher.app/Contents/MacOS/launcher"
#: The Monitor app's layout, which `APP_BUNDLE_ID` restates.
APP_LAYOUT = Path(__file__).resolve().parents[2] / "monitor" / "layout.json"


def direct(host: ln_host.Host) -> store_launcher.AgentProgram:
    """`host`'s direct form: its interpreter running its script."""
    return store_launcher.direct_program(host.python, host.script)


class StubRefused(Exception):
    """The stub client's refusal."""

    def __str__(self) -> str:
        return f"stub refusal ({self.args[0]})"


def stub_launcher_program(
    script: str,
    script_args: Sequence[str],
    *,
    run: store_launcher.LocateRun,
    python: str,
    platform: str,
    profile: str,
) -> list[str]:
    """The client's `launcher_program`, asking `locate` through `run` and nothing else."""
    code, out, err = run(
        ["--profile", profile, "locate", "--python", python, "--script", script], 10.0
    )
    if code != 0:
        raise StubRefused(err.strip())
    return [out.strip(), "--python", python, "--script", script, "--", *script_args]


class AgentsCase(unittest.TestCase):
    def setUp(self) -> None:
        self.kit: Kit = _ln_host_fixtures.make_kit(self)
        self.albums = self.kit.home / "Music" / "Albums"
        self.albums.mkdir(parents=True)
        self.paths = ln_paths.paths_for(self.kit.home)

    def plist(self, label: str) -> dict[str, object]:
        path = ln_agents.plist_path(self.kit.home, label)
        return dict(plistlib.loads(path.read_bytes()))


class RealHostTest(unittest.TestCase):
    """The real host hands the store's seam the fstab a live install routes from."""

    @unittest.skipIf(sys.platform == "win32", "ln_host.real_host needs POSIX")
    def test_the_real_host_hands_the_seam_the_live_fstab(self) -> None:
        # Construction only, with launchctl's handle faked: nothing is installed or read.
        with mock.patch.object(launchd_agent, "real_launchctl"):
            host = ln_host.real_host(Path(ln_host.__file__))
        self.assertEqual(host.fstab, store_agent_env.LIVE_FSTAB)


class ScratchRoutingTest(AgentsCase):
    """Neither agent carries TMPDIR, whatever the injected fstab names."""

    def environments(self, mount_point: Path) -> list[object]:
        """The watch's then the daily's EnvironmentVariables, for `mount_point`."""
        # Beside the fake home, never the real /etc/fstab.
        fstab = self.kit.home.parent / "fstab"
        line = f"UUID=0000-1111 {mount_point} apfs rw,nobrowse\n"
        fstab.write_text(line, encoding="utf-8", newline="\n")
        host = dataclasses.replace(self.kit.host, fstab=fstab)
        plists = (
            ln_agents.watch_plist(host, self.paths, direct(host)),
            ln_agents.daily_plist(host, self.paths, direct(host)),
        )
        return [plistlib.loads(each)["EnvironmentVariables"] for each in plists]

    def test_neither_agent_names_tmpdir_when_the_fstab_does_not(self) -> None:
        other = self.kit.home / "workspace_files" / "worktrees"
        expected = {"PATH": "/usr/bin:/bin"}
        self.assertEqual(self.environments(other), [expected, expected])


class InstallTest(AgentsCase):
    def test_the_app_bundle_id_is_the_apps_layouts(self) -> None:
        layout = json.loads(APP_LAYOUT.read_text(encoding="utf-8"))
        self.assertEqual(ln_agents.APP_BUNDLE_ID, layout["bundle_id"])

    def test_both_agents_name_their_app(self) -> None:
        host = self.kit.host
        plists = (
            ln_agents.watch_plist(host, self.paths, direct(host)),
            ln_agents.daily_plist(host, self.paths, direct(host)),
        )
        for plist in plists:
            self.assertEqual(
                plistlib.loads(plist)["AssociatedBundleIdentifiers"],
                [ln_agents.APP_BUNDLE_ID],
            )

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


class LauncherFormTest(AgentsCase):
    """With a launcher the watch and the daily agents run through it, after one locate."""

    def setUp(self) -> None:
        super().setUp()
        self.answer = (0, f"{LAUNCHER}\n", "")
        self.located: list[list[str]] = []
        self.host = dataclasses.replace(self.kit.host, run=self.host_run)
        client = types.SimpleNamespace(
            LauncherRefused=StubRefused,
            venv_python=lambda executable, prefix, base: executable,
            launcher_program=stub_launcher_program,
        )
        self.enterContext(
            mock.patch.object(store_launcher, "_launcher_client", return_value=client)
        )
        self.enterContext(mock.patch.object(store_launcher, "_PLATFORM", "darwin"))

    def host_run(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """`locate` gets the scripted answer; git gets the kit's fake."""
        if "locate" not in argv:
            return self.kit.git.run(argv, timeout)
        self.located.append(list(argv))
        return subprocess.CompletedProcess(list(argv), *self.answer)

    def head(self) -> list[str]:
        """The launcher form's head for the kit's interpreter and script."""
        script = str(self.host.script)
        return [LAUNCHER, "--python", PYTHON, "--script", script, "--"]

    def test_both_agents_run_through_the_launcher_after_one_locate(self) -> None:
        ln_agents.install(self.host, albums=self.albums, daily=True)
        watch = self.plist(ln_agents.WATCH_LABEL)["ProgramArguments"]
        daily = self.plist(ln_agents.DAILY_LABEL)["ProgramArguments"]
        self.assertEqual(watch, [*self.head(), "watch"])
        self.assertEqual(daily, [*self.head(), "bulk"])
        self.assertEqual(len(self.located), 1)
        self.assertEqual(
            self.located[0][:3], ["--profile", store_launcher.PROFILE, "locate"]
        )

    def test_an_unhealthy_launcher_writes_and_loads_nothing(self) -> None:
        self.answer = (1, "", "ERROR: invented reason\n")
        with self.assertRaisesRegex(ln_agents.InstallError, "stub refusal"):
            ln_agents.install(self.host, albums=self.albums, daily=True)
        self.assertEqual(self.kit.launchd.calls, [])
        self.assertIsNone(ln_paths.read_albums_dir(self.kit.home))
        self.assertFalse(self.paths.root.exists())

    def test_the_command_line_prints_the_refusal_and_exits_2(self) -> None:
        self.answer = (1, "", "ERROR: invented reason\n")
        code = linernotes.main(["install"], prog="linernotes", host=self.host)
        self.assertEqual(code, 2)
        self.assertEqual(
            self.kit.err.getvalue(), "ERROR: stub refusal (ERROR: invented reason)\n"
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
