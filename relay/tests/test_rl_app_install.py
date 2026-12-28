"""Tests for rl_app's install and removal: Listensmith Relay.app swapped in and taken away.

The same fake host as `test_rl_app`'s: every tool is `_rl_app_fixtures.FakeTools`, so
nothing here runs a real tool or reads the real signing setting.
"""

from __future__ import annotations

import os
import shutil
import stat
import sys
import unittest
from pathlib import Path
from unittest import mock

import _rl_app_fixtures
import _rl_fixtures  # noqa: F401 - the tripwire, and src/ on sys.path
import _rl_host_fixtures
import atomic_write
import rl_app
from _rl_app_fixtures import FAKE_NAME, FAKE_TEAM
from test_rl_app import AppTestCase

#: A pid no process can hold, naming a staging folder a dead install left.
DEAD_PID = 4_194_305


@unittest.skipIf(sys.platform == "win32", "relay app install needs POSIX make_private")
class InstallAppTest(AppTestCase):
    def install(self) -> Path:
        return rl_app.install_app(self.host)

    def test_install_puts_the_app_in_applications_and_registers_it(self) -> None:
        installed = self.install()
        self.assertEqual(installed, rl_app.app_path(self.home))
        self.assertEqual(
            installed, self.home / "Applications" / "Listensmith Relay.app"
        )
        self.assertTrue(rl_app.app_executable(self.home).is_file())
        relay = rl_app.relay_dir(self.home)
        self.assertEqual(stat.S_IMODE(relay.stat().st_mode), 0o700)
        self.assertEqual(list(relay.iterdir()), [])
        self.assertEqual(self.tools.log[-2:], ["confirm", "lsregister"])
        self.assertEqual(self.tools.calls[-1], ["lsregister", "-f", str(installed)])

    def test_install_never_chmods_the_applications_folder(self) -> None:
        apps = self.home / "Applications"
        apps.mkdir(mode=0o755)
        apps.chmod(0o755)
        self.install()
        self.assertEqual(stat.S_IMODE(apps.stat().st_mode), 0o755)

    def test_a_refused_applications_folder_fails_before_building(self) -> None:
        self.install()
        marker = rl_app.app_path(self.home) / "Contents" / "invented-old"
        atomic_write.replace_text(marker, "old")
        self.tools.log.clear()
        apps = self.home / "Applications"
        apps.chmod(0o777)
        self.addCleanup(apps.chmod, 0o755)
        with self.assertRaisesRegex(rl_app.InstallError, "others can write"):
            self.install()
        self.assertEqual(self.tools.log, [])
        self.assertEqual(marker.read_text(encoding="utf-8"), "old")

    def test_a_reinstall_replaces_the_app(self) -> None:
        self.install()
        marker = rl_app.app_path(self.home) / "Contents" / "invented-old"
        atomic_write.replace_text(marker, "old")
        self.install()
        self.assertFalse(marker.exists())
        self.assertTrue(rl_app.app_executable(self.home).is_file())
        self.assertEqual(list(rl_app.relay_dir(self.home).iterdir()), [])

    def test_a_dead_installs_staging_folder_is_swept(self) -> None:
        stale = rl_app.relay_dir(self.home) / f".staging-{DEAD_PID}"
        stale.mkdir(parents=True)
        self.install()
        self.assertFalse(stale.exists())

    def test_this_processs_own_leftover_staging_folder_is_replaced(self) -> None:
        own = rl_app.relay_dir(self.home) / f".staging-{_rl_host_fixtures.PID}"
        (own / "leftover").mkdir(parents=True)
        self.install()
        self.assertFalse(own.exists())

    def test_a_failed_build_leaves_the_installed_app_untouched(self) -> None:
        self.install()
        marker = rl_app.app_path(self.home) / "Contents" / "invented-old"
        atomic_write.replace_text(marker, "old")
        self.tools.confirm_rc = 1
        with self.assertRaises(rl_app.InstallError):
            self.install()
        self.assertEqual(marker.read_text(encoding="utf-8"), "old")
        self.assertEqual(list(rl_app.relay_dir(self.home).iterdir()), [])

    def test_a_failed_icon_build_leaves_the_installed_app_untouched(self) -> None:
        self.install()
        marker = rl_app.app_path(self.home) / "Contents" / "invented-old"
        atomic_write.replace_text(marker, "old")
        self.kit.icons.fail("inkscape")
        with self.assertRaisesRegex(rl_app.InstallError, "inkscape"):
            self.install()
        self.assertEqual(marker.read_text(encoding="utf-8"), "old")
        self.assertEqual(list(rl_app.relay_dir(self.home).iterdir()), [])

    def test_no_signing_setting_refuses_before_building(self) -> None:
        (self.home / ".config" / "swift_gate" / "signing.toml").unlink()
        with self.assertRaisesRegex(rl_app.InstallError, "no signing identity is set"):
            self.install()
        self.assertEqual(self.tools.log, [])
        self.assertFalse(rl_app.app_path(self.home).exists())

    def test_a_build_that_is_not_a_framework_refuses_before_anything(self) -> None:
        self.with_interpreter(framework=False)
        with self.assertRaisesRegex(rl_app.InstallError, "framework build"):
            self.install()
        self.assertEqual(self.tools.calls, [])
        self.assertFalse(rl_app.relay_dir(self.home).exists())

    def test_the_identity_never_reaches_any_output(self) -> None:
        self.install()
        self.tools.sign_rc = 1
        self.tools.sign_output = f"{_rl_app_fixtures.FAKE_IDENTITY}: invented"
        with self.assertRaises(rl_app.InstallError) as caught:
            self.install()
        for text in (str(caught.exception), self.output()):
            self.assertNotIn(FAKE_NAME, text)
            self.assertNotIn(FAKE_TEAM, text)

    def test_a_link_at_the_relay_folder_is_refused(self) -> None:
        target = self.home / "invented-elsewhere"
        target.mkdir()
        relay = rl_app.relay_dir(self.home)
        relay.parent.mkdir(parents=True)
        relay.symlink_to(target)
        with self.assertRaisesRegex(rl_app.InstallError, "symbolic link"):
            self.install()
        self.assertEqual(list(target.iterdir()), [])

    def test_a_link_at_the_staging_folder_is_refused(self) -> None:
        target = self.home / "invented-elsewhere"
        (target / "kept").mkdir(parents=True)
        relay = rl_app.relay_dir(self.home)
        relay.mkdir(parents=True)
        (relay / f".staging-{_rl_host_fixtures.PID}").symlink_to(target)
        with self.assertRaisesRegex(rl_app.InstallError, "staging folder"):
            self.install()
        self.assertTrue((target / "kept").is_dir())

    def test_a_staging_folder_that_cannot_be_emptied_is_refused_by_class(
        self,
    ) -> None:
        own = rl_app.relay_dir(self.home) / f".staging-{_rl_host_fixtures.PID}"
        own.mkdir(parents=True)
        with (
            mock.patch.object(
                rl_app.shutil, "rmtree", side_effect=PermissionError("invented")
            ),
            self.assertRaisesRegex(
                rl_app.InstallError, r"could not empty .*\(PermissionError\)"
            ),
        ):
            self.install()

    def test_a_swap_that_fails_after_the_exchange_says_to_reinstall(self) -> None:
        with (
            mock.patch.object(rl_app, "swap_in", side_effect=OSError("invented")),
            self.assertRaisesRegex(rl_app.InstallError, "run install again"),
        ):
            self.install()

    def test_a_swap_that_fails_is_refused_and_moves_nothing(self) -> None:
        with (
            mock.patch.object(rl_app, "swap_in", side_effect=OSError("invented")),
            self.assertRaisesRegex(
                rl_app.InstallError, r"could not swap .*\(OSError\)"
            ),
        ):
            self.install()
        self.assertFalse(rl_app.app_path(self.home).exists())
        self.assertEqual(list(rl_app.relay_dir(self.home).iterdir()), [])

    def test_a_staging_folder_that_will_not_go_is_a_warning(self) -> None:
        real_rmtree = shutil.rmtree

        def refuse_staging(
            path: str | os.PathLike[str], *args: object, **kwargs: object
        ) -> None:
            if Path(path).name.startswith(".staging-"):
                raise PermissionError("invented")
            real_rmtree(path)

        with mock.patch.object(rl_app.shutil, "rmtree", side_effect=refuse_staging):
            installed = self.install()
        self.assertTrue(installed.is_dir())
        self.assertIn("WARNING: the new app is in place", self.kit.err.getvalue())
        self.assertIn("PermissionError", self.kit.err.getvalue())


@unittest.skipIf(sys.platform == "win32", "relay app install needs POSIX make_private")
class RemoveAppTest(AppTestCase):
    def test_remove_takes_the_bundle_away(self) -> None:
        rl_app.install_app(self.host)
        self.assertTrue(rl_app.remove_app(self.home))
        self.assertFalse(rl_app.app_path(self.home).exists())

    def test_nothing_to_remove_is_fine(self) -> None:
        self.assertFalse(rl_app.remove_app(self.home))

    def test_a_link_in_its_place_is_removed_without_following_it(self) -> None:
        target = self.home / "invented-target"
        target.mkdir()
        rl_app.app_path(self.home).parent.mkdir(parents=True)
        rl_app.app_path(self.home).symlink_to(target)
        self.assertTrue(rl_app.remove_app(self.home))
        self.assertFalse(rl_app.app_path(self.home).is_symlink())
        self.assertTrue(target.is_dir())

    def test_a_bundle_that_will_not_go_is_refused_by_class(self) -> None:
        rl_app.install_app(self.host)
        with (
            mock.patch.object(
                rl_app.shutil, "rmtree", side_effect=PermissionError("invented")
            ),
            self.assertRaisesRegex(rl_app.InstallError, "PermissionError"),
        ):
            rl_app.remove_app(self.home)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
