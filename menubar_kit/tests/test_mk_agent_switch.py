"""mk_agent's switch and uninstall: the agent on, the app started, and the agent removed.

Every tool and launchd are fakes from `_mk_fixtures`, and the home is a temporary folder.
Nothing here reaches the real launchd or the real ~/Library.
"""

from __future__ import annotations

import plistlib
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mk_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import launchd_agent  # noqa: E402 - on sys.path once _mk_fixtures is imported
import mk_agent  # noqa: E402 - on sys.path once _mk_fixtures is imported


class AgentCase(unittest.TestCase):
    """A fresh kit per test."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)


class SwitchOnTest(AgentCase):
    """switch_on: the agent on, and the app started when it was loaded but stopped."""

    def setUp(self) -> None:
        super().setUp()
        self.kit.install_app()
        self.label = self.kit.layout.launchd_label

    def switch_on(self) -> None:
        """Switch the kit's agent on."""
        mk_agent.switch_on(self.kit.host, self.label, self.kit.paths.launch_agent_plist)

    def test_a_fresh_load_starts_the_app_itself(self) -> None:
        self.kit.disabled.add(self.label)
        self.kit.launchd.loaded.clear()
        self.switch_on()
        self.assertNotIn(self.label, self.kit.disabled)
        self.assertIn(self.label, self.kit.launchd.loaded)
        # RunAtLoad starts the app: no kickstart.
        self.assertEqual(self.kit.kickstarts, [])

    def test_an_app_that_switched_itself_off_and_quit_is_kickstarted(self) -> None:
        # Off left the agent loaded and the app exited 0: enable's load is skipped, so
        # only a kickstart brings the app back in this login.
        self.kit.disabled.add(self.label)
        self.kit.print_text = fx.PRINT_QUIT
        self.switch_on()
        self.assertEqual(
            self.kit.kickstarts, [launchd_agent.kickstart_argv(fx.UID, self.label)]
        )
        self.assertEqual(self.kit.print_text, fx.PRINT_RUNNING)

    def test_a_running_app_needs_no_kickstart(self) -> None:
        self.kit.disabled.add(self.label)
        self.switch_on()
        self.assertEqual(self.kit.kickstarts, [])

    def test_a_kickstart_that_times_out_is_judged_by_the_running_read(self) -> None:
        self.kit.print_text = fx.PRINT_QUIT
        self.kit.kickstart_answer = subprocess.TimeoutExpired(["launchctl"], 10.0)
        with self.assertRaises(launchd_agent.LaunchdError) as caught:
            self.switch_on()
        self.assertEqual(len(self.kit.kickstarts), 1)
        self.assertEqual(
            str(caught.exception),
            f"{self.label}: switched on, but the app was not confirmed running "
            f"within {mk_agent.RUNNING_DEADLINE_S:g} s",
        )

    def test_an_app_that_never_starts_after_the_kickstart_is_an_error(self) -> None:
        self.kit.print_text = fx.PRINT_QUIT
        self.kit.kickstart_answer = fx.PRINT_FAILED
        with self.assertRaises(launchd_agent.LaunchdError) as caught:
            self.switch_on()
        self.assertIn("not confirmed running", str(caught.exception))

    def test_a_failed_switch_is_a_launchd_error(self) -> None:
        self.kit.failing.add("enable")
        with self.assertRaises(launchd_agent.LaunchdError):
            self.switch_on()


class UninstallTest(AgentCase):
    """uninstall unloads the agent and removes its plist; the app and settings stay."""

    def test_uninstall_keeps_the_app_and_the_settings(self) -> None:
        self.kit.install_app()
        mk_agent.uninstall_app(self.kit.host, self.kit.layout)
        self.assertNotIn(self.kit.layout.launchd_label, self.kit.launchd.loaded)
        self.assertFalse(self.kit.paths.launch_agent_plist.exists())
        self.assertTrue(self.kit.executable().is_file())
        self.assertTrue(self.kit.paths.settings_file.is_file())
        self.assertIn("kept", self.kit.out.getvalue())


class RetireOnInstallTest(AgentCase):
    """An install naming retired bundles removes this app's earlier folder after loading."""

    @unittest.skipIf(sys.platform == "win32", "install_app requires POSIX")
    def test_the_earlier_folder_goes_once_the_new_app_is_loaded(self) -> None:
        self.kit.write_identity()
        old = self.kit.layout.paths(self.kit.host.home).data_dir / "Example"
        (old / "Contents").mkdir(parents=True)
        (old / "Contents" / "Info.plist").write_bytes(
            plistlib.dumps({"CFBundleIdentifier": self.kit.layout.bundle_id})
        )
        spec = mk_agent.AppInstall(
            settings=b'{"format": 1}\n',
            environment={},
            stopped_note="Example is stopped",
            retired_bundles=("Example",),
        )
        code = mk_agent.install_app(
            self.kit.host, self.kit.layout, self.kit.package, spec
        )
        self.assertEqual(code, 0)
        self.assertFalse(old.exists())
        out = self.kit.out.getvalue()
        self.assertLess(out.index("removed the earlier app"), out.index("installed "))

    def test_a_retired_name_that_is_not_plain_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "retired"):
            mk_agent.AppInstall(
                settings=b'{"format": 1}\n',
                environment={},
                stopped_note="Example is stopped",
                retired_bundles=("../x",),
            )

    def test_uninstall_without_an_install_is_quiet_success(self) -> None:
        mk_agent.uninstall_app(self.kit.host, self.kit.layout)
        self.assertFalse(self.kit.paths.launch_agent_plist.exists())


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
