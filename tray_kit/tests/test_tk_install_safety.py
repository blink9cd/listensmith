"""Safety and hardening tests for tk_install: links, dotnet_exe, rollback, and uninstall."""

from __future__ import annotations

import dataclasses
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _tk_fixtures as fx  # noqa: E402 - follows sys.path bootstrap
import agent_scheduler  # noqa: E402 - on sys.path once _tk_fixtures is imported
import tk_install  # noqa: E402 - on sys.path once _tk_fixtures is imported
import tk_shortcut  # noqa: E402 - on sys.path once _tk_fixtures is imported
import tk_swap  # noqa: E402 - on sys.path once _tk_fixtures is imported
from agent_scheduler import JobReading, JobState  # noqa: E402 - follows bootstrap


class InstallHardeningTest(unittest.TestCase):
    """Hardening checks for dotnet_exe, symlinks, rollback, and atomic cutover."""

    def test_refuses_bare_relative_unc_and_batch_dotnet_exe(self) -> None:
        bad_exes = (
            "dotnet",
            r"relative\dotnet.exe",
            r"\\server\share\dotnet.exe",
            r"C:\Tools\dotnet.bat",
            r"C:\Tools\dotnet.cmd",
            r"C:\Tools\..\dotnet.exe",
        )
        for bad_exe in bad_exes:
            with self.subTest(dotnet_exe=bad_exe), tempfile.TemporaryDirectory() as tmp:
                layout = fx.sample_layout()
                host, _, events, _, err = fx.make_host(Path(tmp))
                bad_host = dataclasses.replace(host, dotnet_exe=bad_exe)
                code = tk_install.install_tray(bad_host, layout, fx.sample_settings())
                self.assertEqual(code, 2)
                self.assertEqual(events, [])
                self.assertIn("dotnet_exe", err.getvalue())

    def test_refuses_symlink_data_dir_and_ancestor_directories(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            layout = fx.sample_layout()
            host, _, events, _, err = fx.make_host(root)
            paths = layout.paths(host.local_app_data)
            paths.data_dir.parent.mkdir(parents=True, exist_ok=True)
            outside = root / "outside"
            outside.mkdir()
            os.symlink(outside, paths.data_dir)

            code = tk_install.install_tray(host, layout, fx.sample_settings())

            self.assertEqual(code, 2)
            self.assertEqual(events, [])
            self.assertIn("symbolic link", err.getvalue())

    def test_refuses_symlink_shortcut_ancestor_before_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            layout = fx.sample_layout()
            host, _, events, _, err = fx.make_host(root)
            lnk = tk_shortcut.shortcut_path(host.app_data, layout.display_name)
            lnk.parent.parent.mkdir(parents=True, exist_ok=True)
            outside = root / "outside_programs"
            outside.mkdir()
            os.symlink(outside, lnk.parent)

            code = tk_install.install_tray(host, layout, fx.sample_settings())

            self.assertEqual(code, 2)
            self.assertEqual(events, [])
            self.assertIn("symbolic link", err.getvalue())

    def test_swap_rollback_failure_preserves_original_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            layout = fx.sample_layout()
            host, _, _, _, err = fx.make_host(Path(tmp))
            paths = layout.paths(host.local_app_data)
            paths.install_dir.mkdir(parents=True, exist_ok=True)
            paths.executable.write_bytes(b"old-binary")

            real_rename = Path.rename
            calls = 0

            def _fail_swap_and_rollback(self_path: Path, target: Path) -> Path:
                nonlocal calls
                calls += 1
                if calls == 1:
                    return real_rename(self_path, target)
                if calls == 2:
                    raise OSError("original swap failure")
                raise OSError("rollback failure")

            with mock.patch.object(Path, "rename", _fail_swap_and_rollback):
                code = tk_install.install_tray(host, layout, fx.sample_settings())

            self.assertEqual(code, 2)
            self.assertIn("original swap failure", err.getvalue())
            self.assertIn("WARNING:", err.getvalue())

    def test_upgrade_restores_backup_when_scheduler_install_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            layout = fx.sample_layout()
            sched = fx.FakeScheduler(
                fail_install=agent_scheduler.SchedulerError("register failed")
            )
            host, _, _, _, err = fx.make_host(Path(tmp), scheduler=sched)
            paths = layout.paths(host.local_app_data)
            paths.install_dir.mkdir(parents=True, exist_ok=True)
            paths.executable.write_bytes(b"old-binary")

            code = tk_install.install_tray(host, layout, fx.sample_settings())

            self.assertEqual(code, 2)
            self.assertEqual(paths.executable.read_bytes(), b"old-binary")
            self.assertIn("register failed", err.getvalue())

    def test_settings_nan_value_rejected_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            layout = fx.sample_layout()
            host, _, _, _, err = fx.make_host(Path(tmp))
            settings = fx.sample_settings()
            settings["extra_nan"] = float("nan")

            code = tk_install.install_tray(host, layout, settings)

            self.assertEqual(code, 2)
            self.assertIn("ERROR:", err.getvalue())

    def test_rmtree_no_junctions_does_not_recurse_into_linked_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outside = root / "outside"
            outside.mkdir()
            sentinel = outside / "keep.txt"
            sentinel.write_bytes(b"safe")
            target = root / "to_remove"
            nested = target / "real_sub"
            nested.mkdir(parents=True)
            (nested / "child.txt").write_bytes(b"x")
            os.symlink(outside, target / "linked_sub")

            tk_swap.rmtree_no_junctions(target)

            self.assertFalse(target.exists())
            self.assertTrue(sentinel.is_file())

            # Also unlinks a top-level file directly without recursing.
            single = root / "single.txt"
            single.write_bytes(b"x")
            tk_swap.rmtree_no_junctions(single)
            self.assertFalse(single.exists())

    def test_uninstall_refuses_unknown_state_and_symlink_before_scheduler(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            layout = fx.sample_layout()
            sched = fx.FakeScheduler(
                default_reading=JobReading(JobState.UNKNOWN, None, "schtasks broken")
            )
            host, _, events, _, err = fx.make_host(Path(tmp), scheduler=sched)
            code = tk_install.uninstall_tray(host, layout)
            self.assertEqual(code, 2)
            self.assertEqual(events, [("read", "local.example.tray")])
            self.assertIn("schtasks broken", err.getvalue())

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            layout = fx.sample_layout()
            sched = fx.FakeScheduler(
                default_reading=JobReading(JobState.INSTALLED, True, "")
            )
            host, _, events, _, err = fx.make_host(root, scheduler=sched)
            lnk = tk_shortcut.shortcut_path(host.app_data, layout.display_name)
            lnk.parent.mkdir(parents=True, exist_ok=True)
            other = root / "other.lnk"
            other.write_bytes(b"keep")
            os.symlink(other, lnk)

            code = tk_install.uninstall_tray(host, layout)

            self.assertEqual(code, 2)
            self.assertEqual(events, [])
            self.assertIn("symbolic link", err.getvalue())


class ShortcutArgumentsTest(unittest.TestCase):
    """The Start-menu shortcut names the settings file, so no folder can supply one."""

    def test_every_install_writes_the_open_request(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a space ") as tmp:
            sched = fx.FakeScheduler(
                default_reading=JobReading(JobState.INSTALLED, True, "")
            )
            host, _, events, _, err = fx.make_host(Path(tmp), scheduler=sched)
            layout = fx.sample_layout()
            paths = layout.paths(host.local_app_data)
            for _ in range(2):
                code = tk_install.install_tray(host, layout, fx.sample_settings())
                self.assertEqual(code, 0, err.getvalue())

            arguments = subprocess.list2cmdline(["--open", str(paths.settings_file)])
            self.assertIn('"', arguments)
            written = (
                tk_shortcut.shortcut_path(host.app_data, layout.display_name),
                paths.executable,
                paths.data_dir,
                layout.job_name,
                "Example Tool tray",
                arguments,
                None,
            )
            self.assertEqual(
                [event for event in events if event[0] == "write_shortcut"],
                [("write_shortcut", written)] * 2,
            )

    def test_uninstall_tray_reports_has_link_under_oserror(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            host, _, _, _, err = fx.make_host(Path(tmp))
            with mock.patch.object(
                tk_install, "has_link_under", side_effect=OSError("stat denied")
            ):
                code = tk_install.uninstall_tray(host, fx.sample_layout())
            self.assertEqual(code, 2)
            self.assertIn("stat denied", err.getvalue())


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()
