"""Tests for `ls_tray_services`: service operations and `windows.json` mutations.

Covers `run_service_operation` (`stop`, `start`, `install`, `uninstall`), scheduler and
subprocess failure handling, `read_windows_config`, `remove_player_from_config`, and
`save_device_metadata` with host-isolated fakes and temp directories.
"""

from __future__ import annotations

import stat
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

_TRAY_DIR = Path(__file__).resolve().parents[1]
_REPO_ROOT = _TRAY_DIR.parent
_TRAY_KIT_TESTS = _REPO_ROOT / "tray_kit" / "tests"
for _entry in (str(_TRAY_DIR), str(_TRAY_KIT_TESTS)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

import _tk_fixtures  # noqa: E402 - after sys.path bootstrap
import tray  # noqa: E402, F401 - bootstraps src/ and shared libraries
import agent_scheduler  # noqa: E402 - on sys.path via tray
import atomic_write  # noqa: E402 - on sys.path via tray
import ls_tray_services  # noqa: E402 - module under test
import schtasks_agent  # noqa: E402 - on sys.path via tray
import wa_ops  # noqa: E402 - on sys.path via tray


class TestLsTrayServices(unittest.TestCase):
    """Behavior tests for `ls_tray_services` helpers and error branches."""

    def setUp(self) -> None:
        """Create an isolated temp home directory."""
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = self.tmp / "home"
        self.home.mkdir(parents=True, exist_ok=True)

    def test_service_operations_and_error_paths(self) -> None:
        """Covers stop, start, install, uninstall, scheduler errors, and CLI failures."""
        sched = _tk_fixtures.FakeScheduler()
        ended: list[str] = []

        # Stop when end_task fails on already-stopped task succeeds; on running raises.
        sched_stopped = _tk_fixtures.FakeScheduler(
            default_reading=agent_scheduler.JobReading(
                agent_scheduler.JobState.DISABLED, False, ""
            )
        )
        msg = ls_tray_services.run_service_operation(
            "store",
            "stop",
            home=self.home,
            scheduler=sched_stopped,
            end_task_fn=lambda _n: (_ for _ in ()).throw(
                schtasks_agent.SchtasksError("not running")
            ),
        )
        self.assertEqual(msg, "Stopped store.")

        sched_running = _tk_fixtures.FakeScheduler(
            default_reading=agent_scheduler.JobReading(
                agent_scheduler.JobState.INSTALLED, True, ""
            )
        )
        with self.assertRaises(ls_tray_services.ServiceActionError):
            ls_tray_services.run_service_operation(
                "store",
                "stop",
                home=self.home,
                scheduler=sched_running,
                end_task_fn=lambda _n: (_ for _ in ()).throw(
                    schtasks_agent.SchtasksError("stuck")
                ),
            )

        sched_unknown = _tk_fixtures.FakeScheduler(
            default_reading=agent_scheduler.JobReading(
                agent_scheduler.JobState.UNKNOWN, None, "unreadable"
            )
        )
        with self.assertRaises(ls_tray_services.ServiceActionError):
            ls_tray_services.run_service_operation(
                "store",
                "stop",
                home=self.home,
                scheduler=sched_unknown,
                end_task_fn=lambda _n: (_ for _ in ()).throw(
                    schtasks_agent.SchtasksError("access denied")
                ),
            )

        def _ok_run(cmd: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
            del timeout
            return subprocess.CompletedProcess(cmd, 0, stdout="ok\n", stderr="")

        self.assertEqual(
            ls_tray_services.run_service_operation(
                "relay", "install", home=self.home, run=_ok_run
            ),
            "Installed relay.",
        )
        self.assertEqual(
            ls_tray_services.run_service_operation(
                "relay", "uninstall", home=self.home, run=_ok_run
            ),
            "Uninstalled relay.",
        )

        # Default scheduler fallback seam when scheduler/end_task_fn omitted.
        with mock.patch.object(
            ls_tray_services,
            "default_scheduler_and_stopper",
            return_value=(sched, ended.append),
        ):
            self.assertEqual(
                ls_tray_services.run_service_operation(
                    "relay", "start", home=self.home
                ),
                "Started relay.",
            )

        # Validation and scheduler/CLI failure branches.
        with self.assertRaises(ls_tray_services.ServiceActionError):
            ls_tray_services.run_service_operation("bogus", "start", home=self.home)
        with self.assertRaises(ls_tray_services.ServiceActionError):
            ls_tray_services.run_service_operation("store", "reboot", home=self.home)

        sched_err = _tk_fixtures.FakeScheduler()
        with (
            mock.patch.object(
                sched_err,
                "set_enabled",
                side_effect=agent_scheduler.SchedulerError("denied"),
            ),
            self.assertRaises(ls_tray_services.ServiceActionError),
        ):
            ls_tray_services.run_service_operation(
                "store",
                "stop",
                home=self.home,
                scheduler=sched_err,
                end_task_fn=ended.append,
            )
        with (
            mock.patch.object(
                sched_err,
                "set_enabled",
                side_effect=agent_scheduler.SchedulerError("denied"),
            ),
            self.assertRaises(ls_tray_services.ServiceActionError),
        ):
            ls_tray_services.run_service_operation(
                "store",
                "start",
                home=self.home,
                scheduler=sched_err,
                end_task_fn=ended.append,
            )

        def _timeout(cmd: list[str], t: float) -> subprocess.CompletedProcess[str]:
            raise subprocess.TimeoutExpired(cmd, t)

        def _oserr(cmd: list[str], t: float) -> subprocess.CompletedProcess[str]:
            del cmd, t
            raise OSError("missing")

        with self.assertRaises(ls_tray_services.ServiceActionError):
            ls_tray_services.run_service_operation(
                "store", "install", home=self.home, run=_timeout
            )
        with self.assertRaises(ls_tray_services.ServiceActionError):
            ls_tray_services.run_service_operation(
                "store", "install", home=self.home, run=_oserr
            )
        with self.assertRaises(ls_tray_services.ServiceActionError):
            ls_tray_services.run_service_operation(
                "store",
                "install",
                home=self.home,
                run=lambda c, t: subprocess.CompletedProcess(
                    c, 2, stdout="", stderr="failed"
                ),
            )

    def test_windows_config_validation_and_symlink_refusal(self) -> None:
        """Covers device/player validation, malformed JSON, OSError, and symlink refusal."""
        with self.assertRaises(ls_tray_services.ServiceActionError):
            ls_tray_services.remove_player_from_config(self.home, app_id="   ")
        with self.assertRaises(ls_tray_services.ServiceActionError):
            ls_tray_services.save_device_metadata(
                self.home, device="bad\n", device_type=None
            )
        with self.assertRaises(ls_tray_services.ServiceActionError):
            ls_tray_services.save_device_metadata(
                self.home, device="x" * 65, device_type=None
            )
        with self.assertRaises(ls_tray_services.ServiceActionError):
            ls_tray_services.save_device_metadata(
                self.home, device=None, device_type="toaster"
            )

        cfg_path = wa_ops.default_config_path(self.home)
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write.replace_text(cfg_path, "{bad")
        with self.assertRaises(ls_tray_services.ServiceActionError):
            ls_tray_services.read_windows_config(self.home)
        atomic_write.replace_text(cfg_path, "[]")
        with self.assertRaises(ls_tray_services.ServiceActionError):
            ls_tray_services.read_windows_config(self.home)
        orig_lstat = Path.lstat

        def _reparse_lstat(path: Path) -> object:
            if path == cfg_path:
                return types.SimpleNamespace(
                    st_mode=stat.S_IFREG,
                    st_file_attributes=atomic_write.REPARSE_POINT,
                )
            return orig_lstat(path)

        with (
            mock.patch.object(Path, "lstat", autospec=True, side_effect=_reparse_lstat),
            self.assertRaises(ls_tray_services.ServiceActionError),
        ):
            ls_tray_services._write_windows_config(self.home, {})
        with (
            mock.patch("atomic_write.read_bytes_nofollow", side_effect=OSError("perm")),
            self.assertRaises(ls_tray_services.ServiceActionError),
        ):
            ls_tray_services.read_windows_config(self.home)


if __name__ == "__main__":  # pragma: no cover - direct test invocation
    unittest.main()
