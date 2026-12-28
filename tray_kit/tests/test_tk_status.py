"""Tests for tk_status: off first, then not installed, then job and file checks."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _tk_fixtures as fx  # noqa: E402 - follows sys.path bootstrap
import agent_scheduler  # noqa: E402 - on sys.path once _tk_fixtures is imported
import status_report  # noqa: E402 - on sys.path once _tk_fixtures is imported
import tk_layout  # noqa: E402 - on sys.path once _tk_fixtures is imported
import tk_status  # noqa: E402 - on sys.path once _tk_fixtures is imported


def _install_valid_files(host_local_app_data: Path) -> None:
    layout = fx.sample_layout()
    paths = layout.paths(host_local_app_data)
    paths.install_dir.mkdir(parents=True, exist_ok=True)
    paths.executable.write_bytes(b"exe")
    paths.data_dir.mkdir(parents=True, exist_ok=True)
    paths.settings_file.write_bytes(json.dumps(fx.sample_settings()).encode("utf-8"))


def _write(path: Path, data: bytes) -> None:
    path.write_bytes(data)


class CheckTrayTest(unittest.TestCase):
    """Status order matches menubar_kit: off, not installed, then job and files."""

    def test_disabled_short_circuits_as_off_report(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sched = fx.FakeScheduler(
                default_reading=agent_scheduler.JobReading(
                    agent_scheduler.JobState.DISABLED, False, ""
                )
            )
            host, _, _, _, _ = fx.make_host(Path(tmp), scheduler=sched)
            # Files are intentionally absent: off wins ahead of every other check.
            report = tk_status.check_tray(host, fx.sample_layout())
            self.assertTrue(report.off)
            self.assertEqual(report.exit_code, status_report.EXIT_HEALTHY)
            self.assertEqual(report.verdict, status_report.OFF_VERDICT)
            self.assertEqual(report.rows, (("task", "disabled"),))

    def test_absent_reports_not_installed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sched = fx.FakeScheduler(
                default_reading=agent_scheduler.JobReading(
                    agent_scheduler.JobState.ABSENT, None, ""
                )
            )
            host, _, _, _, _ = fx.make_host(Path(tmp), scheduler=sched)
            report = tk_status.check_tray(host, fx.sample_layout())
            self.assertFalse(report.off)
            self.assertEqual(report.exit_code, status_report.EXIT_CANNOT_JUDGE)
            self.assertEqual(report.rows, (("task", "absent"),))
            self.assertIn("not installed", report.reasons[0].text)

    def test_healthy_installed_and_running(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sched = fx.FakeScheduler(
                default_reading=agent_scheduler.JobReading(
                    agent_scheduler.JobState.INSTALLED, True, ""
                )
            )
            host, _, _, _, _ = fx.make_host(Path(tmp), scheduler=sched)
            _install_valid_files(host.local_app_data)

            report = tk_status.check_tray(host, fx.sample_layout())

            self.assertEqual(report.exit_code, status_report.EXIT_HEALTHY)
            self.assertEqual(
                report.rows,
                (
                    ("task", "installed"),
                    ("process", "running"),
                    ("app", "present"),
                    ("settings", "ok"),
                ),
            )

    def test_installed_not_running_needs_attention(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sched = fx.FakeScheduler(
                default_reading=agent_scheduler.JobReading(
                    agent_scheduler.JobState.INSTALLED, False, ""
                )
            )
            host, _, _, _, _ = fx.make_host(Path(tmp), scheduler=sched)
            _install_valid_files(host.local_app_data)

            report = tk_status.check_tray(host, fx.sample_layout())

            self.assertEqual(report.exit_code, status_report.EXIT_ATTENTION)
            self.assertIn(("process", "not running"), report.rows)

    def _check_idle(self, root: Path, *, prepare: Callable[[Path], None]) -> None:
        """Assert the idle fault, after *prepare* is given the closed record's path."""
        report = self._idle_report(root, prepare=prepare)
        self.assertEqual(report.exit_code, status_report.EXIT_ATTENTION)
        self.assertIn(("process", "not running"), report.rows)
        self.assertEqual(
            [reason.text for reason in report.reasons], ["the tray is not running"]
        )

    def _idle_report(
        self, root: Path, *, prepare: Callable[[Path], None]
    ) -> status_report.StatusReport:
        """The report of a valid install whose task is on and idle."""
        sched = fx.FakeScheduler(
            default_reading=agent_scheduler.JobReading(
                agent_scheduler.JobState.INSTALLED, False, ""
            )
        )
        host, _, _, _, _ = fx.make_host(root, scheduler=sched)
        _install_valid_files(host.local_app_data)
        layout = fx.sample_layout()
        prepare(layout.paths(host.local_app_data).closed_file)
        return tk_status.check_tray(host, layout)

    def test_idle_after_quit_is_healthy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report = self._idle_report(
                Path(tmp), prepare=lambda record: _write(record, b"1")
            )
            self.assertEqual(report.exit_code, status_report.EXIT_HEALTHY)
            self.assertEqual(report.reasons, ())
            self.assertEqual(
                report.rows,
                (
                    ("task", "installed"),
                    ("process", "closed until the next sign-in"),
                    ("app", "present"),
                    ("settings", "ok"),
                ),
            )

    def test_idle_with_a_linked_or_non_file_record_needs_attention(self) -> None:
        def link_record(record: Path) -> None:
            target = record.with_name("other.txt")
            target.write_bytes(b"1")
            os.symlink(target, record)

        for prepare in (link_record, Path.mkdir):
            with (
                self.subTest(prepare=prepare.__name__),
                tempfile.TemporaryDirectory() as tmp,
            ):
                self._check_idle(Path(tmp), prepare=prepare)

    def test_idle_with_a_record_under_a_linked_folder_needs_attention(self) -> None:
        def link_folder(record: Path) -> None:
            record.write_bytes(b"1")
            moved = record.parent.with_name("moved")
            record.parent.rename(moved)
            os.symlink(moved, record.parent, target_is_directory=True)

        with tempfile.TemporaryDirectory() as tmp:
            report = self._idle_report(Path(tmp), prepare=link_folder)
            self.assertIn(("process", "not running"), report.rows)
            self.assertIn(
                "the tray is not running", [reason.text for reason in report.reasons]
            )

    def test_idle_with_an_uncheckable_record_needs_attention(self) -> None:
        real_lstat = Path.lstat

        def deny_record(path: Path) -> os.stat_result:
            if path.name == tk_layout.CLOSED_FILE_NAME:
                raise PermissionError("denied")
            return real_lstat(path)

        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.object(Path, "lstat", deny_record),
        ):
            self._check_idle(Path(tmp), prepare=lambda record: _write(record, b"1"))

    def test_installed_unknown_running_adds_no_reason(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sched = fx.FakeScheduler(
                default_reading=agent_scheduler.JobReading(
                    agent_scheduler.JobState.INSTALLED, None, ""
                )
            )
            host, _, _, _, _ = fx.make_host(Path(tmp), scheduler=sched)
            _install_valid_files(host.local_app_data)

            report = tk_status.check_tray(host, fx.sample_layout())

            self.assertEqual(report.exit_code, status_report.EXIT_HEALTHY)
            self.assertIn(("process", "unknown"), report.rows)

    def test_unknown_job_cannot_judge_and_still_checks_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sched = fx.FakeScheduler(
                default_reading=agent_scheduler.JobReading(
                    agent_scheduler.JobState.UNKNOWN, None, "query timed out"
                )
            )
            host, _, _, _, _ = fx.make_host(Path(tmp), scheduler=sched)
            _install_valid_files(host.local_app_data)

            report = tk_status.check_tray(host, fx.sample_layout())

            self.assertEqual(report.exit_code, status_report.EXIT_CANNOT_JUDGE)
            self.assertEqual(report.rows[0], ("task", "unknown"))
            self.assertIn(("app", "present"), report.rows)
            self.assertIn(("settings", "ok"), report.rows)

    def test_app_file_defects(self) -> None:
        layout = fx.sample_layout()
        with tempfile.TemporaryDirectory() as tmp:
            sched = fx.FakeScheduler(
                default_reading=agent_scheduler.JobReading(
                    agent_scheduler.JobState.INSTALLED, True, ""
                )
            )
            host, _, _, _, _ = fx.make_host(Path(tmp), scheduler=sched)
            _install_valid_files(host.local_app_data)
            paths = layout.paths(host.local_app_data)

            # Missing executable
            paths.executable.unlink()
            report = tk_status.check_tray(host, layout)
            self.assertEqual(report.exit_code, status_report.EXIT_ATTENTION)
            self.assertIn(("app", "missing"), report.rows)

            # Symlink executable
            other = Path(tmp) / "other.exe"
            other.write_bytes(b"x")
            os.symlink(other, paths.executable)
            report = tk_status.check_tray(host, layout)
            self.assertIn(("app", "invalid"), report.rows)

            # Directory at executable path
            paths.executable.unlink()
            paths.executable.mkdir()
            report = tk_status.check_tray(host, layout)
            self.assertIn(("app", "invalid"), report.rows)

            # Symlinked ancestor directory under local_app_data
            paths.executable.rmdir()
            paths.install_dir.rmdir()
            outside = Path(tmp) / "outside_install"
            outside.mkdir()
            (outside / layout.exe_name).write_bytes(b"exe")
            os.symlink(outside, paths.install_dir)
            report = tk_status.check_tray(host, layout)
            self.assertIn(("app", "invalid"), report.rows)
            paths.install_dir.unlink()
            paths.install_dir.mkdir()
            paths.executable.write_bytes(b"exe")

            # OSError during lstat
            with mock.patch.object(
                Path, "lstat", side_effect=PermissionError("denied")
            ):
                report = tk_status.check_tray(host, layout)
            self.assertEqual(report.exit_code, status_report.EXIT_CANNOT_JUDGE)
            self.assertIn(("app", "unreadable"), report.rows)

    def test_settings_file_defects_and_utf8_bom(self) -> None:
        layout = fx.sample_layout()
        with tempfile.TemporaryDirectory() as tmp:
            sched = fx.FakeScheduler(
                default_reading=agent_scheduler.JobReading(
                    agent_scheduler.JobState.INSTALLED, True, ""
                )
            )
            host, _, _, _, _ = fx.make_host(Path(tmp), scheduler=sched)
            _install_valid_files(host.local_app_data)
            paths = layout.paths(host.local_app_data)

            # UTF-8 BOM is allowed by the tray contract.
            paths.settings_file.write_bytes(
                b"\xef\xbb\xbf" + json.dumps(fx.sample_settings()).encode("utf-8")
            )
            report = tk_status.check_tray(host, layout)
            self.assertEqual(report.exit_code, status_report.EXIT_HEALTHY)

            # Missing settings
            paths.settings_file.unlink()
            report = tk_status.check_tray(host, layout)
            self.assertIn(("settings", "missing"), report.rows)

            # Symlink settings
            other = Path(tmp) / "other.json"
            other.write_bytes(b"{}")
            os.symlink(other, paths.settings_file)
            report = tk_status.check_tray(host, layout)
            self.assertIn(("settings", "invalid"), report.rows)
            paths.settings_file.unlink()

            # Non-UTF-8 settings
            paths.settings_file.write_bytes(b"\xff\xfe")
            report = tk_status.check_tray(host, layout)
            self.assertIn(("settings", "invalid"), report.rows)

            # Non-JSON / non-object / NaN / RecursionError / contract violation
            for raw in ("{bad", "[]", '{"format": NaN}', json.dumps({"format": 2})):
                paths.settings_file.write_bytes(raw.encode("utf-8"))
                report = tk_status.check_tray(host, layout)
                self.assertIn(("settings", "invalid"), report.rows)

            with mock.patch("json.loads", side_effect=RecursionError("too deep")):
                paths.settings_file.write_bytes(b"{}")
                report = tk_status.check_tray(host, layout)
            self.assertIn(("settings", "invalid"), report.rows)

            # OSError during read
            with mock.patch(
                "atomic_write.read_bytes_nofollow",
                side_effect=PermissionError("denied"),
            ):
                report = tk_status.check_tray(host, layout)
            self.assertEqual(report.exit_code, status_report.EXIT_CANNOT_JUDGE)
            self.assertIn(("settings", "unreadable"), report.rows)


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()
