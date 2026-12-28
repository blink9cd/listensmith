"""Tests for tk_install: install order, refusals, rollback, confirmation, and uninstall."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _tk_fixtures as fx  # noqa: E402 - follows sys.path bootstrap
import agent_scheduler  # noqa: E402 - on sys.path once _tk_fixtures is imported
import schtasks_agent  # noqa: E402 - on sys.path once _tk_fixtures is imported
import tk_install  # noqa: E402 - on sys.path once _tk_fixtures is imported
import tk_shortcut  # noqa: E402 - on sys.path once _tk_fixtures is imported
from agent_scheduler import JobReading, JobState  # noqa: E402 - follows bootstrap


class InstallOrderTest(unittest.TestCase):
    """install_tray runs publish, stop, swap, settings, shortcut, register, start, confirm."""

    def test_upgrade_records_exact_order_and_confirms_running(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            layout = fx.sample_layout()
            settings = fx.sample_settings()
            sched = fx.FakeScheduler(
                readings=[
                    JobReading(JobState.INSTALLED, True, ""),
                    JobReading(JobState.DISABLED, True, ""),
                    JobReading(JobState.INSTALLED, False, ""),
                    JobReading(JobState.INSTALLED, True, ""),
                ]
            )
            observed_on_shortcut: list[tuple[bytes, bool]] = []

            def _observe_before_shortcut(_lnk: Path) -> None:
                # Both swap and write_settings must have happened before write_shortcut.
                observed_on_shortcut.append(
                    (paths.executable.read_bytes(), paths.settings_file.is_file())
                )

            host, _, events, out, err = fx.make_host(
                root, scheduler=sched, on_write_shortcut=_observe_before_shortcut
            )
            paths = layout.paths(host.local_app_data)
            paths.install_dir.mkdir(parents=True, exist_ok=True)
            paths.executable.write_bytes(b"old-binary")

            code = tk_install.install_tray(host, layout, settings)

            self.assertEqual(code, 0, err.getvalue())
            self.assertEqual(paths.executable.read_bytes(), b"new-binary")
            self.assertEqual(observed_on_shortcut, [(b"new-binary", True)])
            self.assertEqual(
                json.loads(paths.settings_file.read_text(encoding="utf-8")), settings
            )
            lnk = tk_shortcut.shortcut_path(host.app_data, layout.display_name)
            self.assertTrue(lnk.is_file())
            kinds = [kind for kind, _ in events]
            self.assertEqual(
                kinds,
                [
                    "publish",
                    "read",
                    "set_enabled",
                    "read",
                    "stop",
                    "write_shortcut",
                    "install",
                    "start",
                    "read",
                    "read",
                ],
            )
            # Publish arguments: framework-dependent win-x64 Release with per-app identity.
            publish_argv = events[0][1][0]  # type: ignore[index]
            self.assertIn("publish", publish_argv)
            self.assertIn("win-x64", publish_argv)
            self.assertIn("--no-self-contained", publish_argv)
            # Without this, a first publish rewrites the tracked packages.lock.json files.
            self.assertIn("-p:RestoreLockedMode=true", publish_argv)
            self.assertIn(f"-p:AssemblyName={Path(layout.exe_name).stem}", publish_argv)
            self.assertIn(f"-p:Product={layout.display_name}", publish_argv)
            self.assertIn(f"-p:AssemblyTitle={layout.display_name}", publish_argv)
            # Registered JobSpec carries keep_running=True, at_login=True, schedule=None.
            spec = sched.installed_specs[0]
            self.assertEqual(spec.name, layout.job_name)
            self.assertEqual(spec.program, str(paths.executable))
            self.assertEqual(spec.arguments, ("--settings", str(paths.settings_file)))
            self.assertTrue(spec.keep_running)
            self.assertTrue(spec.at_login)
            self.assertIsNone(spec.schedule)
            self.assertIn("Example Tool", out.getvalue())

    def test_fresh_install_skips_stop_when_absent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            layout = fx.sample_layout()
            sched = fx.FakeScheduler(
                readings=[
                    JobReading(JobState.ABSENT, None, ""),
                    JobReading(JobState.INSTALLED, True, ""),
                ]
            )
            host, _, events, _, err = fx.make_host(Path(tmp), scheduler=sched)

            code = tk_install.install_tray(host, layout, fx.sample_settings())

            self.assertEqual(code, 0, err.getvalue())
            self.assertEqual(
                [kind for kind, _ in events],
                ["publish", "read", "write_shortcut", "install", "start", "read"],
            )


class InstallRefusalAndFailureTest(unittest.TestCase):
    """Every refusal happens before any write; publish failure preserves old install."""

    def test_refuses_bad_settings_before_any_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            layout = fx.sample_layout()
            host, _, events, _, err = fx.make_host(Path(tmp))
            bad = fx.sample_settings()
            bad["format"] = 99

            code = tk_install.install_tray(host, layout, bad)

            self.assertEqual(code, 2)
            self.assertEqual(events, [])
            self.assertFalse(layout.paths(host.local_app_data).data_dir.exists())
            self.assertIn("ERROR:", err.getvalue())

    def test_refuses_missing_shell_project_before_any_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            layout = fx.sample_layout()
            host, _, events, _, err = fx.make_host(
                Path(tmp), create_shell_project=False
            )

            code = tk_install.install_tray(host, layout, fx.sample_settings())

            self.assertEqual(code, 2)
            self.assertEqual(events, [])
            self.assertIn("ERROR:", err.getvalue())

    def test_refuses_symlink_settings_or_install_dir_before_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            layout = fx.sample_layout()
            host, _, events, _, _ = fx.make_host(root)
            paths = layout.paths(host.local_app_data)
            paths.data_dir.mkdir(parents=True, exist_ok=True)
            target = root / "other.json"
            target.write_bytes(b"{}")
            os.symlink(target, paths.settings_file)

            self.assertEqual(
                tk_install.install_tray(host, layout, fx.sample_settings()), 2
            )
            self.assertEqual(events, [])

            paths.settings_file.unlink()
            os.symlink(root, paths.install_dir)
            self.assertEqual(
                tk_install.install_tray(host, layout, fx.sample_settings()), 2
            )
            self.assertEqual(events, [])

    def test_refuses_symlink_shortcut_before_any_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            layout = fx.sample_layout()
            host, _, events, _, err = fx.make_host(root)
            lnk = tk_shortcut.shortcut_path(host.app_data, layout.display_name)
            lnk.parent.mkdir(parents=True, exist_ok=True)
            target = root / "other.lnk"
            target.write_bytes(b"x")
            os.symlink(target, lnk)

            code = tk_install.install_tray(host, layout, fx.sample_settings())

            self.assertEqual(code, 2)
            self.assertEqual(events, [])
            self.assertIn("symbolic link", err.getvalue())

    def test_write_shortcut_failure_returns_2_before_scheduler_install(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            layout = fx.sample_layout()
            host, sched, events, _, err = fx.make_host(
                Path(tmp),
                shortcut_error=tk_shortcut.ShortcutError("shortcut failed"),
            )

            code = tk_install.install_tray(host, layout, fx.sample_settings())

            self.assertEqual(code, 2)
            self.assertEqual(sched.installed_specs, [])
            self.assertEqual(
                [kind for kind, _ in events], ["publish", "read", "write_shortcut"]
            )
            self.assertIn("shortcut failed", err.getvalue())

    def test_publish_failure_preserves_old_install_and_registration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            layout = fx.sample_layout()
            events: list[tuple[str, object]] = []
            sched = fx.FakeScheduler(events=events)
            runner = fx.make_publish_runner(
                events, returncode=1, stderr="build error CS0001"
            )
            host, _, _, _, err = fx.make_host(
                root, scheduler=sched, events=events, run=runner
            )
            paths = layout.paths(host.local_app_data)
            paths.install_dir.mkdir(parents=True, exist_ok=True)
            paths.executable.write_bytes(b"old-binary")
            paths.data_dir.mkdir(parents=True, exist_ok=True)
            paths.settings_file.write_bytes(b"old-settings")

            code = tk_install.install_tray(host, layout, fx.sample_settings())

            self.assertEqual(code, 2)
            self.assertEqual(paths.executable.read_bytes(), b"old-binary")
            self.assertEqual(paths.settings_file.read_text("utf-8"), "old-settings")
            self.assertEqual([kind for kind, _ in events], ["publish"])
            self.assertIn("build error", err.getvalue())

    def test_publish_timeout_oserror_and_missing_exe_preserve_old(self) -> None:
        cases = [
            (
                "timeout",
                fx.make_publish_runner(
                    [], raise_error=subprocess.TimeoutExpired(["dotnet"], 1.0)
                ),
            ),
            ("oserror", fx.make_publish_runner([], raise_error=OSError("no dotnet"))),
            ("missing_exe", fx.make_publish_runner([], write_exe=False)),
        ]
        for name, runner in cases:
            with self.subTest(case=name), tempfile.TemporaryDirectory() as tmp:
                layout = fx.sample_layout()
                host, _, _, _, err = fx.make_host(Path(tmp), run=runner)
                code = tk_install.install_tray(host, layout, fx.sample_settings())
                self.assertEqual(code, 2)
                self.assertIn("ERROR:", err.getvalue())

    def test_unknown_scheduler_state_and_stop_error_refuse_before_swap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            layout = fx.sample_layout()
            sched = fx.FakeScheduler(
                default_reading=agent_scheduler.JobReading(
                    agent_scheduler.JobState.UNKNOWN, None, "schtasks broken"
                )
            )
            host, _, _, _, err = fx.make_host(Path(tmp), scheduler=sched)
            self.assertEqual(
                tk_install.install_tray(host, layout, fx.sample_settings()), 2
            )
            self.assertIn("schtasks broken", err.getvalue())

        with tempfile.TemporaryDirectory() as tmp:
            layout = fx.sample_layout()
            sched = fx.FakeScheduler(
                default_reading=agent_scheduler.JobReading(
                    agent_scheduler.JobState.INSTALLED, True, ""
                )
            )
            host, _, _, _, err = fx.make_host(
                Path(tmp),
                scheduler=sched,
                stop_error=schtasks_agent.SchtasksError("cannot end"),
            )
            self.assertEqual(
                tk_install.install_tray(host, layout, fx.sample_settings()), 2
            )
            self.assertIn("cannot end", err.getvalue())

    def test_swap_failure_restores_old_install(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            layout = fx.sample_layout()
            host, _, _, _, err = fx.make_host(Path(tmp))
            paths = layout.paths(host.local_app_data)
            paths.install_dir.mkdir(parents=True, exist_ok=True)
            paths.executable.write_bytes(b"old-binary")

            real_rename = Path.rename

            def _fail_second_rename(self_path: Path, target: Path) -> Path:
                if target == paths.install_dir and self_path.name.startswith(
                    f".{paths.install_dir.name}.staging-"
                ):
                    raise OSError("rename blocked")
                return real_rename(self_path, target)

            with mock.patch.object(Path, "rename", _fail_second_rename):
                code = tk_install.install_tray(host, layout, fx.sample_settings())

            self.assertEqual(code, 2)
            self.assertEqual(paths.executable.read_bytes(), b"old-binary")
            self.assertIn("rename blocked", err.getvalue())

        # Fresh install swap failure (no backup exists to restore).
        with tempfile.TemporaryDirectory() as tmp:
            layout = fx.sample_layout()
            host, _, _, _, err = fx.make_host(Path(tmp))
            with mock.patch.object(
                Path, "rename", side_effect=OSError("fresh blocked")
            ):
                code = tk_install.install_tray(host, layout, fx.sample_settings())
            self.assertEqual(code, 2)
            self.assertIn("fresh blocked", err.getvalue())

    def test_backup_cleanup_warning_does_not_fail_install(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            layout = fx.sample_layout()
            sched = fx.FakeScheduler(
                readings=[
                    JobReading(JobState.ABSENT, None, ""),
                    JobReading(JobState.INSTALLED, True, ""),
                ]
            )
            host, _, _, _, err = fx.make_host(Path(tmp), scheduler=sched)
            paths = layout.paths(host.local_app_data)
            paths.install_dir.mkdir(parents=True, exist_ok=True)
            paths.executable.write_bytes(b"old-binary")

            with mock.patch(
                "tk_swap.rmtree_no_junctions", side_effect=OSError("locked")
            ):
                code = tk_install.install_tray(host, layout, fx.sample_settings())

            self.assertEqual(code, 0)
            self.assertIn("WARNING:", err.getvalue())

    def test_scheduler_install_start_and_settings_errors_return_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            layout = fx.sample_layout()
            sched = fx.FakeScheduler(
                fail_install=agent_scheduler.SchedulerError("create failed")
            )
            host, _, _, _, err = fx.make_host(Path(tmp), scheduler=sched)
            self.assertEqual(
                tk_install.install_tray(host, layout, fx.sample_settings()), 2
            )
            self.assertIn("create failed", err.getvalue())

        with tempfile.TemporaryDirectory() as tmp:
            layout = fx.sample_layout()
            sched = fx.FakeScheduler(
                fail_start=agent_scheduler.SchedulerError("run failed")
            )
            host, _, _, _, err = fx.make_host(Path(tmp), scheduler=sched)
            self.assertEqual(
                tk_install.install_tray(host, layout, fx.sample_settings()), 1
            )
            self.assertIn("not confirmed running", err.getvalue())
            self.assertIn("run failed", err.getvalue())

        with tempfile.TemporaryDirectory() as tmp:
            layout = fx.sample_layout()
            host, _, _, _, err = fx.make_host(Path(tmp))
            with mock.patch.object(Path, "mkdir", side_effect=OSError("no perms")):
                self.assertEqual(
                    tk_install.install_tray(host, layout, fx.sample_settings()), 2
                )
            self.assertIn("could not create staging folder", err.getvalue())

        with tempfile.TemporaryDirectory() as tmp:
            layout = fx.sample_layout()
            host, _, _, _, err = fx.make_host(Path(tmp))
            with mock.patch(
                "atomic_write.replace_text", side_effect=OSError("disk full")
            ):
                self.assertEqual(
                    tk_install.install_tray(host, layout, fx.sample_settings()), 2
                )
            self.assertIn("disk full", err.getvalue())

    def test_not_confirmed_running_returns_exit_1(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            layout = fx.sample_layout()
            sched = fx.FakeScheduler(
                readings=[JobReading(JobState.ABSENT, None, "")],
                default_reading=JobReading(JobState.INSTALLED, False, ""),
            )
            host, _, _, _, err = fx.make_host(Path(tmp), scheduler=sched)
            code = tk_install.install_tray(host, layout, fx.sample_settings())
            self.assertEqual(code, 1)
            self.assertIn("not confirmed running", err.getvalue())

    def test_stop_tray_task_calls_schtasks_end_task(self) -> None:
        seen: list[list[str]] = []

        def _run(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            cmd = list(argv)
            seen.append(cmd)
            if "/Query" in cmd:
                return subprocess.CompletedProcess(
                    cmd,
                    0,
                    stdout='"\\LocalAgents\\local.example.tray","N/A","Ready"\n',
                    stderr="",
                )
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        clock = fx.FakeClock()
        ctl = schtasks_agent.Schtasks(
            run=_run,
            schtasks_exe=r"C:\Windows\System32\schtasks.exe",
            clock=clock,
            sleep=clock.sleep,
        )
        tk_install.stop_tray_task(ctl, "local.example.tray")
        self.assertEqual(seen[0][1], "/End")
        self.assertEqual(seen[0][3], r"\LocalAgents\local.example.tray")


class UninstallTrayTest(unittest.TestCase):
    """uninstall_tray stops if running, removes the task, and keeps data_dir."""

    def test_uninstall_stops_running_removes_task_and_keeps_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            layout = fx.sample_layout()
            sched = fx.FakeScheduler(
                default_reading=agent_scheduler.JobReading(
                    agent_scheduler.JobState.INSTALLED, True, ""
                )
            )
            host, _, events, out, err = fx.make_host(Path(tmp), scheduler=sched)
            paths = layout.paths(host.local_app_data)
            paths.data_dir.mkdir(parents=True, exist_ok=True)
            paths.settings_file.write_bytes(b"{}")
            lnk = tk_shortcut.shortcut_path(host.app_data, layout.display_name)
            lnk.parent.mkdir(parents=True, exist_ok=True)
            lnk.write_bytes(b"fake-lnk")

            code = tk_install.uninstall_tray(host, layout)

            self.assertEqual(code, 0, err.getvalue())
            self.assertEqual(
                [kind for kind, _ in events],
                ["read", "stop", "uninstall", "remove_shortcut"],
            )
            self.assertFalse(lnk.exists())
            self.assertTrue(paths.settings_file.is_file())
            self.assertIn("uninstalled", out.getvalue())

    def test_uninstall_skips_stop_when_not_running(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            layout = fx.sample_layout()
            sched = fx.FakeScheduler(
                default_reading=agent_scheduler.JobReading(
                    agent_scheduler.JobState.ABSENT, None, ""
                )
            )
            host, _, events, _, _ = fx.make_host(Path(tmp), scheduler=sched)
            self.assertEqual(tk_install.uninstall_tray(host, layout), 0)
            self.assertEqual(
                [kind for kind, _ in events], ["read", "uninstall", "remove_shortcut"]
            )

    def test_uninstall_refuses_symlink_shortcut(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            layout = fx.sample_layout()
            host, _, _, _, err = fx.make_host(root)
            lnk = tk_shortcut.shortcut_path(host.app_data, layout.display_name)
            lnk.parent.mkdir(parents=True, exist_ok=True)
            other = root / "other.lnk"
            other.write_bytes(b"keep")
            os.symlink(other, lnk)

            code = tk_install.uninstall_tray(host, layout)

            self.assertEqual(code, 2)
            self.assertIn("symbolic link", err.getvalue())
            self.assertTrue(other.exists())

    def test_uninstall_failure_returns_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            layout = fx.sample_layout()
            sched = fx.FakeScheduler(
                fail_uninstall=agent_scheduler.SchedulerError("delete failed")
            )
            host, _, _, _, err = fx.make_host(Path(tmp), scheduler=sched)
            self.assertEqual(tk_install.uninstall_tray(host, layout), 2)
            self.assertIn("delete failed", err.getvalue())


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()
