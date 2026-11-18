"""mon_agent: install's refusals, its settings, its order of steps, its agent, and uninstall.

Every tool and launchd are fakes from `_mon_fixtures`, the home is a temporary folder,
and the order of steps is read from the one log the fakes share. Nothing here reaches
the real launchd, the real ~/Library, or a real signing identity.
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import plistlib
import stat
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mon_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import atomic_write  # noqa: E402 - on sys.path once _mon_fixtures is imported
import launchd_agent  # noqa: E402 - on sys.path once _mon_fixtures is imported
import mon_agent  # noqa: E402 - on sys.path once _mon_fixtures is imported
import mon_bundle  # noqa: E402 - on sys.path once _mon_fixtures is imported
import store_config  # noqa: E402 - on sys.path once _mon_fixtures is imported

#: An invented relay port in the contract's user range, not its default.
_RELAY_PORT = 47900
#: The bytes an earlier install left as the app's executable.
_OLD_BYTES = b"the earlier install\n"
#: The swap itself, kept before each test logs it.
_REAL_SWAP = mon_agent.swap_in


class AgentCase(unittest.TestCase):
    """A fresh kit per test, with a signing setting, and the swap logged."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.kit.write_identity()

        def logged_swap(staged: Path, final: Path) -> None:
            self.kit.log.append("swap")
            _REAL_SWAP(staged, final)

        patcher = mock.patch.object(mon_agent, "swap_in", logged_swap)
        patcher.start()
        self.addCleanup(patcher.stop)

    def install(self, python: Path | None = None, scrobbler: Path | None = None) -> int:
        """Run install against the kit, under the kit's interpreter by default.

        `scrobbler` is the script `--scrobbler` names; None names none, as when it is left
        out.
        """
        chosen = self.kit.python if python is None else python
        return mon_agent.install(
            self.kit.host, self.kit.layout, python=str(chosen), scrobbler=scrobbler
        )

    def executable(self) -> Path:
        """The installed app's executable."""
        return self.kit.paths.app_bundle / "Contents" / "MacOS" / "listensmith-monitor"

    def settings(self) -> dict[str, object]:
        """The settings file install wrote."""
        document: dict[str, object] = json.loads(
            self.kit.paths.settings_file.read_text(encoding="utf-8")
        )
        return document


class InstallRefusalTest(AgentCase):
    """What install refuses, before anything is built."""

    def test_a_linked_worktree_is_refused(self) -> None:
        self.kit.tools.git_dir = ".git/worktrees/lane"
        with self.assertRaises(mon_bundle.Refused) as caught:
            self.install()
        self.assertIn("linked git worktree", str(caught.exception))
        self.assertEqual(self.kit.log, ["git"])
        self.assertFalse(self.kit.paths.settings_file.exists())

    def test_a_folder_outside_every_repository_may_install(self) -> None:
        self.kit.tools.repos.clear()
        self.assertEqual(self.install(), 0)

    def test_no_signing_setting_is_refused_before_building(self) -> None:
        self.kit.paths.signing_config.unlink()
        with self.assertRaises(mon_bundle.Refused) as caught:
            self.install()
        self.assertIn('identity = "<codesign identity>"', str(caught.exception))
        self.assertNotIn("build", self.kit.log)

    def test_an_interpreter_that_is_not_an_absolute_file_is_refused(self) -> None:
        for python in (Path("python3"), self.kit.home / "absent-python"):
            with self.subTest(python=python):
                with self.assertRaises(mon_bundle.Refused) as caught:
                    self.install(python)
                self.assertIn("interpreter", str(caught.exception))
        self.assertNotIn("build", self.kit.log)

    def test_a_missing_dispatcher_is_refused(self) -> None:
        self.kit.listensmith.unlink()
        with self.assertRaises(mon_bundle.Refused) as caught:
            self.install()
        self.assertIn("listensmith.py", str(caught.exception))
        self.assertNotIn("build", self.kit.log)


class InstallOrderTest(AgentCase):
    """install builds, signs, verifies, stops the old agent, swaps, and loads."""

    def test_a_first_install_has_no_agent_to_stop(self) -> None:
        self.assertEqual(self.install(), 0)
        self.assertEqual(
            self.kit.log,
            ["git", "build", "sign", "verify", "swap", "bootout", "bootstrap"],
        )
        self.assertEqual(self.executable().read_bytes(), fx.BUILT_BYTES)
        self.assertIn(self.kit.layout.launchd_label, self.kit.launchd.loaded)

    def test_an_upgrade_stops_the_old_agent_before_the_swap(self) -> None:
        self.kit.install_app()
        self.executable().write_bytes(_OLD_BYTES)
        self.assertEqual(self.install(), 0)
        self.assertEqual(
            self.kit.log,
            [
                "git",
                "build",
                "sign",
                "verify",
                "bootout",
                "swap",
                "bootout",
                "bootstrap",
            ],
        )
        self.assertEqual(self.executable().read_bytes(), fx.BUILT_BYTES)

    def test_the_verify_is_strict_and_on_the_staged_bundle(self) -> None:
        self.install()
        verify = self.kit.tools.calls[-1]
        self.assertEqual(
            verify[:4], ["codesign", "--verify", "--strict", "--verbose=2"]
        )
        self.assertEqual(Path(verify[4]).parent.name, f".staging-{fx.PID}")

    def test_the_swap_leaves_no_staging_or_old_bundle_behind(self) -> None:
        self.kit.install_app()
        self.install()
        names = sorted(path.name for path in self.kit.paths.data_dir.iterdir())
        # The scratch folder stays: it is SwiftPM's incremental build cache.
        self.assertEqual(
            names, [".scratch", "Listensmith Monitor.app", "logs", "settings.json"]
        )

    def test_the_report_names_the_app_and_login(self) -> None:
        self.install()
        said = self.kit.out.getvalue()
        self.assertIn(str(self.kit.paths.app_bundle), said)
        self.assertIn("login", said)

    def test_the_identity_never_reaches_any_output(self) -> None:
        self.install()
        for secret in (fx.FAKE_IDENTITY, fx.FAKE_NAME, fx.FAKE_TEAM):
            self.assertNotIn(secret, self.kit.output())


class SettingsTest(AgentCase):
    """install writes settings.json, private and whole, from paths found at run time."""

    def test_the_settings_name_the_interpreter_and_both_scripts(self) -> None:
        self.install(scrobbler=self.kit.scrobbler)
        self.assertEqual(
            self.settings(),
            {
                "format": 1,
                "python": str(self.kit.python),
                "listensmith": str(self.kit.listensmith),
                "scrobbler": str(self.kit.scrobbler),
                "relay_url": "http://127.0.0.1:47832/",
            },
        )

    def test_the_relay_url_names_the_relays_configured_port(self) -> None:
        # The relay's own config owns its port; the contract's is only the fallback.
        folder = store_config.config_dir(self.kit.home)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / store_config.RELAY_CONFIG_NAME).write_text(
            f"port = {_RELAY_PORT}\n", encoding="utf-8", newline="\n"
        )
        self.install()
        self.assertEqual(
            self.settings()["relay_url"], f"http://127.0.0.1:{_RELAY_PORT}/"
        )

    def test_the_interpreter_is_named_as_given_never_resolved(self) -> None:
        # A venv's interpreter is a link; resolving it would lose the venv.
        link = self.kit.home / "venv-python"
        link.symlink_to(self.kit.python)
        self.install(link)
        self.assertEqual(self.settings()["python"], str(link))

    def test_the_settings_file_and_its_folder_are_private(self) -> None:
        self.install()
        mode = stat.S_IMODE(self.kit.paths.settings_file.stat().st_mode)
        self.assertEqual(mode, 0o600)
        folder = stat.S_IMODE(self.kit.paths.data_dir.stat().st_mode)
        self.assertEqual(folder, 0o700)

    def test_the_settings_are_replaced_atomically(self) -> None:
        self.kit.write_settings(relay_url="http://192.0.2.1:1/")
        with mock.patch.object(
            mon_agent.atomic_write,
            "replace_bytes",
            wraps=mon_agent.atomic_write.replace_bytes,
        ) as replace:
            self.install()
        settings_calls = [
            call
            for call in replace.call_args_list
            if call.args[0] == self.kit.paths.settings_file
        ]
        self.assertEqual(len(settings_calls), 1)
        self.assertEqual(settings_calls[0].kwargs["mode"], 0o600)
        self.assertEqual(self.settings()["relay_url"], "http://127.0.0.1:47832/")

    def test_the_settings_are_written_before_the_agent_loads(self) -> None:
        seen: list[bool] = []
        self.kit.launchd.on_bootstrap = lambda: seen.append(
            self.kit.paths.settings_file.is_file()
        )
        self.install()
        self.assertEqual(seen, [True])

    def test_a_failed_build_leaves_the_old_settings_alone(self) -> None:
        self.kit.write_settings(relay_url="http://192.0.2.1:1/")
        self.kit.tools.build_rc = 1
        with self.assertRaises(mon_bundle.BuildFailed):
            self.install()
        self.assertEqual(self.settings()["relay_url"], "http://192.0.2.1:1/")

    def test_a_failed_swap_leaves_the_old_app_its_old_settings(self) -> None:
        # The old app may be one that requires a key the new settings leave out, so it
        # must never be left reading settings written for the new app.
        self.kit.install_app()
        self.executable().write_bytes(_OLD_BYTES)
        self.kit.write_settings(relay_url="http://192.0.2.1:1/")

        def failing(_staged: Path, _final: Path) -> None:
            raise OSError("invented")

        with mock.patch.object(mon_agent, "swap_in", failing):
            with self.assertRaises(mon_bundle.BuildFailed):
                self.install()
        self.assertEqual(self.settings()["relay_url"], "http://192.0.2.1:1/")
        self.assertEqual(self.executable().read_bytes(), _OLD_BYTES)

    def test_the_settings_are_written_once_the_new_app_is_in_place(self) -> None:
        self.kit.write_settings(relay_url="http://192.0.2.1:1/")
        seen: list[object] = []

        def watched_swap(staged: Path, final: Path) -> None:
            seen.append(self.settings()["relay_url"])
            _REAL_SWAP(staged, final)

        with mock.patch.object(mon_agent, "swap_in", watched_swap):
            self.assertEqual(self.install(), 0)
        self.assertEqual(seen, ["http://192.0.2.1:1/"])
        self.assertEqual(self.settings()["relay_url"], "http://127.0.0.1:47832/")


class AgentPlistTest(AgentCase):
    """The agent: the app at login, restarted after a crash, Quit staying quit."""

    def plist(self) -> dict[str, object]:
        """The installed agent's plist."""
        self.install()
        document: dict[str, object] = plistlib.loads(
            self.kit.paths.launch_agent_plist.read_bytes()
        )
        return document

    def test_it_runs_the_installed_apps_executable_alone(self) -> None:
        self.assertEqual(self.plist()["ProgramArguments"], [str(self.executable())])

    def test_it_restarts_only_after_a_failure_so_quit_stays_quit(self) -> None:
        plist = self.plist()
        self.assertEqual(plist["KeepAlive"], dict(launchd_agent.RESTART_AFTER_FAILURE))
        self.assertEqual(plist["KeepAlive"], {"SuccessfulExit": False})
        self.assertIs(plist["RunAtLoad"], True)

    def test_it_runs_as_an_interactive_job_never_throttled(self) -> None:
        # A menu people click must not get launchd's background resource limits.
        self.assertEqual(self.plist()["ProcessType"], "Interactive")

    def test_its_label_folder_and_logs_are_the_layouts(self) -> None:
        plist = self.plist()
        paths = self.kit.paths
        self.assertEqual(plist["Label"], "local.listensmith.monitor")
        self.assertEqual(plist["WorkingDirectory"], str(paths.data_dir))
        self.assertEqual(plist["StandardOutPath"], str(paths.out_log))
        self.assertEqual(plist["StandardErrorPath"], str(paths.err_log))
        self.assertTrue(paths.logs_dir.is_dir())

    def test_an_agent_that_never_loads_fails_and_keeps_the_new_app(self) -> None:
        self.kit.launchd.on_bootstrap = lambda: self.kit.launchd.loaded.discard(
            self.kit.layout.launchd_label
        )
        with self.assertRaises(launchd_agent.LaunchdError):
            self.install()
        self.assertEqual(self.executable().read_bytes(), fx.BUILT_BYTES)


class InstallFailureTest(AgentCase):
    """A failure partway leaves the running app untouched, or is one clean error."""

    def test_an_unexpected_launchd_answer_stops_before_the_swap(self) -> None:
        self.kit.install_app()
        self.executable().write_bytes(_OLD_BYTES)
        self.kit.launchd.unknown.add(self.kit.layout.launchd_label)
        with self.assertRaises(launchd_agent.LaunchdError) as caught:
            self.install()
        self.assertIn("left untouched", str(caught.exception))
        self.assertNotIn("swap", self.kit.log)
        self.assertEqual(self.executable().read_bytes(), _OLD_BYTES)
        staging = self.kit.paths.data_dir / f".staging-{fx.PID}"
        self.assertFalse(staging.exists())

    def test_a_failed_build_leaves_no_staging_folder(self) -> None:
        self.kit.tools.build_rc = 1
        with self.assertRaises(mon_bundle.BuildFailed):
            self.install()
        self.assertFalse((self.kit.paths.data_dir / f".staging-{fx.PID}").exists())

    def test_a_staging_folder_this_pid_left_is_replaced(self) -> None:
        leftover = self.kit.paths.data_dir / f".staging-{fx.PID}" / "junk"
        leftover.mkdir(parents=True)
        self.assertEqual(self.install(), 0)
        self.assertFalse(leftover.exists())

    def test_a_dead_installs_staging_folder_is_swept(self) -> None:
        dead = self.kit.paths.data_dir / f".staging-{fx.DEAD_PID}"
        dead.mkdir(parents=True)
        self.install()
        self.assertFalse(dead.exists())

    def test_a_swap_that_fails_is_one_build_failure(self) -> None:
        def failing(_staged: Path, _final: Path) -> None:
            raise OSError("invented")

        with mock.patch.object(mon_agent, "swap_in", failing):
            with self.assertRaises(mon_bundle.BuildFailed) as caught:
                self.install()
        self.assertIn("could not swap", str(caught.exception))

    def test_an_old_app_that_cannot_be_removed_is_a_warning(self) -> None:
        self.kit.install_app()
        real_rmtree = mon_agent.shutil.rmtree
        calls: list[Path] = []

        def first_fails(path: str | os.PathLike[str], **kwargs: object) -> None:
            calls.append(Path(path))
            if len(calls) == 1 and not kwargs:
                raise OSError("invented")
            real_rmtree(path, ignore_errors=True)

        with mock.patch.object(mon_agent.shutil, "rmtree", first_fails):
            self.assertEqual(self.install(), 0)
        self.assertIn("WARNING", self.kit.err.getvalue())

    def test_a_file_system_failure_is_one_build_failure(self) -> None:
        self.kit.paths.data_dir.parent.mkdir(parents=True)
        atomic_write.replace_text(self.kit.paths.data_dir, "a file, not a folder")
        with self.assertRaises(mon_bundle.BuildFailed) as caught:
            self.install()
        self.assertIn("install failed", str(caught.exception))


class StoppedNoteTest(AgentCase):
    """A failure after the old agent was stopped says the Monitor is stopped."""

    def failing_swap(self) -> contextlib.AbstractContextManager[object]:
        """The swap, made to fail."""

        def failing(_staged: Path, _final: Path) -> None:
            raise OSError("invented")

        return mock.patch.object(mon_agent, "swap_in", failing)

    def test_a_swap_failure_after_a_stop_says_so(self) -> None:
        self.kit.install_app()
        with self.failing_swap(), self.assertRaises(mon_bundle.BuildFailed) as caught:
            self.install()
        self.assertIn(mon_agent.STOPPED_NOTE, str(caught.exception))
        self.assertIn("could not swap", str(caught.exception))

    def test_a_settings_write_failure_after_a_stop_says_so(self) -> None:
        self.kit.install_app()
        with (
            mock.patch.object(
                mon_agent.atomic_write, "replace_bytes", side_effect=OSError("invented")
            ),
            self.assertRaises(mon_bundle.BuildFailed) as caught,
        ):
            self.install()
        self.assertIn(mon_agent.STOPPED_NOTE, str(caught.exception))
        self.assertIn("install failed: OSError", str(caught.exception))

    def test_a_load_failure_after_a_stop_says_so(self) -> None:
        self.kit.install_app()
        self.kit.launchd.on_bootstrap = lambda: self.kit.launchd.loaded.discard(
            self.kit.layout.launchd_label
        )
        with self.assertRaises(launchd_agent.LaunchdError) as caught:
            self.install()
        self.assertIn(mon_agent.STOPPED_NOTE, str(caught.exception))

    def test_a_first_install_that_fails_stopped_nothing(self) -> None:
        with self.failing_swap(), self.assertRaises(mon_bundle.BuildFailed) as caught:
            self.install()
        self.assertNotIn(mon_agent.STOPPED_NOTE, str(caught.exception))

    def test_the_note_names_login_and_a_rerun(self) -> None:
        self.assertEqual(
            mon_agent.STOPPED_NOTE,
            "the Monitor is stopped until the next login or a re-run of install",
        )


class RunningConfirmTest(AgentCase):
    """install polls for a running app after the load, with escalating waits."""

    def test_a_running_app_is_confirmed_without_waiting(self) -> None:
        self.assertEqual(self.install(), 0)
        self.assertNotIn("not confirmed", self.kit.output())

    def test_an_app_that_starts_late_is_waited_for(self) -> None:
        self.kit.print_text = fx.PRINT_NOT_STARTED
        start = self.kit.clock.mono

        def starts_after_two_seconds(seconds: float) -> None:
            waits.append(seconds)
            self.kit.clock.sleep(seconds)
            if self.kit.clock.mono - start >= 2:
                self.kit.print_text = fx.PRINT_RUNNING

        waits: list[float] = []
        self.kit.host = dataclasses.replace(
            self.kit.host, sleep=starts_after_two_seconds
        )
        self.assertEqual(self.install(), 0)
        self.assertEqual(waits, [0.25, 0.5, 1.0, 2.0])

    def test_an_app_never_seen_running_is_exit_1(self) -> None:
        self.kit.print_text = fx.PRINT_FAILED
        self.assertEqual(self.install(), 1)
        said = self.kit.err.getvalue()
        self.assertIn("loaded; not confirmed running", said)
        self.assertIn(str(self.kit.paths.err_log), said)
        self.assertIn("last exited 1", said)

    def test_the_waits_escalate_and_stop_at_the_deadline(self) -> None:
        self.kit.print_text = fx.PRINT_NOT_STARTED
        self.kit.clock.slept.clear()
        self.install()
        # launchd_agent's own waits never sleep here: the fake settles at once.
        poll = self.kit.clock.slept
        self.assertEqual(poll[:4], [0.25, 0.5, 1.0, 2.0])
        self.assertLessEqual(sum(poll), mon_agent.RUNNING_DEADLINE_S)
        self.assertTrue(all(w <= max(mon_agent.RUNNING_WAITS_S) for w in poll))


class UninstallTest(AgentCase):
    """uninstall unloads the agent and removes its plist; the app and settings stay."""

    def test_uninstall_keeps_the_app_and_the_settings(self) -> None:
        self.kit.install_app()
        mon_agent.uninstall(self.kit.host, self.kit.layout)
        self.assertNotIn(self.kit.layout.launchd_label, self.kit.launchd.loaded)
        self.assertFalse(self.kit.paths.launch_agent_plist.exists())
        self.assertTrue(self.executable().is_file())
        self.assertTrue(self.kit.paths.settings_file.is_file())
        self.assertIn("kept", self.kit.out.getvalue())

    def test_uninstall_without_an_install_is_quiet_success(self) -> None:
        mon_agent.uninstall(self.kit.host, self.kit.layout)
        self.assertFalse(self.kit.paths.launch_agent_plist.exists())


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
