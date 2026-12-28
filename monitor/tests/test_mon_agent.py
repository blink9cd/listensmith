"""mon_agent: install's refusals, its settings, its order of steps, and its agent.

Every tool and launchd are fakes from `_mon_fixtures`, the home is a temporary folder,
and the order of steps is read from the one log the fakes share. Nothing here reaches
the real launchd, the real ~/Library, or a real signing identity.
"""

from __future__ import annotations

import contextlib
import json
import plistlib
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mon_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import mk_agent  # noqa: E402 - on sys.path once _mon_fixtures is imported
import mon_agent  # noqa: E402 - on sys.path once _mon_fixtures is imported
import mon_bundle  # noqa: E402 - on sys.path once _mon_fixtures is imported
import store_config  # noqa: E402 - on sys.path once _mon_fixtures is imported

#: An invented relay port in the contract's user range, not its default.
_RELAY_PORT = 47900
#: The swap itself, kept before each test logs it.
_REAL_SWAP = mk_agent.swap_in


class AgentCase(unittest.TestCase):
    """A fresh kit per test, with a signing setting, and the swap logged."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.kit.write_identity()

        def logged_swap(staged: Path, final: Path) -> None:
            self.kit.log.append("swap")
            _REAL_SWAP(staged, final)

        patcher = mock.patch.object(mk_agent, "swap_in", logged_swap)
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

    def test_the_named_files_are_checked_before_any_git_call(self) -> None:
        # The kit's install_app checks the worktree and the identity itself, so the
        # Monitor's own refusals run first and ask nothing of git.
        self.kit.listensmith.unlink()
        with self.assertRaises(mon_bundle.Refused):
            self.install()
        self.assertEqual(self.kit.log, [])

    def test_a_named_scrobbler_file_is_made_absolute(self) -> None:
        self.assertEqual(
            mon_agent._scrobbler_file(self.kit.python),
            self.kit.python.absolute(),
        )


@unittest.skipIf(sys.platform == "win32", "monitor install needs POSIX make_private")
class InstallOrderTest(AgentCase):
    """install builds, signs, verifies, stops the old agent, swaps, and loads."""

    def test_a_first_install_has_no_agent_to_stop(self) -> None:
        self.assertEqual(self.install(), 0)
        self.assertEqual(
            self.kit.log,
            [
                "git",
                "build",
                "sign",
                "verify",
                "swap",
                "lsregister -f Listensmith Monitor.app",
                "bootout",
                "bootstrap",
            ],
        )
        self.assertEqual(self.executable().read_bytes(), fx.BUILT_BYTES)
        self.assertIn(self.kit.layout.launchd_label, self.kit.launchd.loaded)

    def test_the_report_names_the_app_and_login(self) -> None:
        self.install()
        said = self.kit.out.getvalue()
        self.assertIn(str(self.kit.paths.app_bundle), said)
        self.assertIn("login", said)

    def test_the_identity_never_reaches_any_output(self) -> None:
        self.install()
        for secret in (fx.FAKE_IDENTITY, fx.FAKE_NAME, fx.FAKE_TEAM):
            self.assertNotIn(secret, self.kit.output())


@unittest.skipIf(sys.platform == "win32", "monitor install needs POSIX make_private")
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

    def test_the_settings_are_indented_json_ending_in_a_newline(self) -> None:
        self.install()
        data = self.kit.paths.settings_file.read_bytes()
        expected = json.dumps(json.loads(data), indent=2) + "\n"
        self.assertEqual(data, expected.encode("utf-8"))


@unittest.skipIf(sys.platform == "win32", "monitor install needs POSIX make_private")
class AgentPlistTest(AgentCase):
    """The agent: the app at login, restarted after a crash, Quit staying quit."""

    def plist(self) -> dict[str, object]:
        """The installed agent's plist."""
        self.install()
        document: dict[str, object] = plistlib.loads(
            self.kit.paths.launch_agent_plist.read_bytes()
        )
        return document

    def test_its_label_folder_and_logs_are_the_layouts(self) -> None:
        plist = self.plist()
        paths = self.kit.paths
        self.assertEqual(plist["Label"], "local.listensmith.monitor")
        self.assertEqual(plist["WorkingDirectory"], str(paths.data_dir))
        self.assertEqual(plist["StandardOutPath"], str(paths.out_log))
        self.assertEqual(plist["StandardErrorPath"], str(paths.err_log))
        self.assertTrue(paths.logs_dir.is_dir())

    def test_the_installed_app_carries_the_monitors_info_plist(self) -> None:
        # install builds with the same options as build, so the icon, local networking,
        # and the iCloud reason reach the installed app.
        self.install()
        info = self.kit.paths.app_bundle / "Contents" / "Info.plist"
        self.assertEqual(info.read_bytes(), mon_bundle.info_plist(self.kit.layout))


@unittest.skipIf(sys.platform == "win32", "monitor install needs POSIX make_private")
class StoppedNoteTest(AgentCase):
    """A failure after the old agent was stopped says the Monitor is stopped."""

    def failing_swap(self) -> contextlib.AbstractContextManager[object]:
        """The swap, made to fail."""

        def failing(_staged: Path, _final: Path) -> None:
            raise OSError("invented")

        return mock.patch.object(mk_agent, "swap_in", failing)

    def test_a_swap_failure_after_a_stop_says_so(self) -> None:
        self.kit.install_app()
        with self.failing_swap(), self.assertRaises(mon_bundle.BuildFailed) as caught:
            self.install()
        self.assertIn(mon_agent.STOPPED_NOTE, str(caught.exception))
        self.assertIn("could not swap", str(caught.exception))

    def test_the_note_names_login_and_a_rerun(self) -> None:
        self.assertEqual(
            mon_agent.STOPPED_NOTE,
            "the Monitor is stopped until the next login or a re-run of install",
        )


@unittest.skipIf(sys.platform == "win32", "monitor install needs POSIX make_private")
class RunningConfirmTest(AgentCase):
    """install polls for a running app after the load, with escalating waits."""

    def test_an_app_never_seen_running_is_exit_1(self) -> None:
        self.kit.print_text = fx.PRINT_FAILED
        self.assertEqual(self.install(), 1)
        said = self.kit.err.getvalue()
        self.assertIn("loaded; not confirmed running", said)
        self.assertIn(str(self.kit.paths.err_log), said)
        self.assertIn("last exited 1", said)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
