"""Tests for Windows Task Scheduler install, uninstall, and status in linernotes."""

from __future__ import annotations

import dataclasses
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import _ln_fixtures  # noqa: E402, F401 - the tripwire, and src/ on sys.path
import _ln_host_fixtures  # noqa: E402
import agent_scheduler  # noqa: E402
import atomic_write  # noqa: E402
import launchd_agent  # noqa: E402
import linernotes  # noqa: E402
import ln_agents  # noqa: E402
import ln_cache  # noqa: E402
import ln_paths  # noqa: E402
import ln_status  # noqa: E402
import ln_win_agent  # noqa: E402
import os_schedule_gen  # noqa: E402
import schtasks_agent  # noqa: E402
import store_report  # noqa: E402

JobReading = agent_scheduler.JobReading
JobState = agent_scheduler.JobState
WATCH, DAILY = ln_win_agent.WATCH_TASK_NAME, ln_win_agent.DAILY_TASK_NAME
_REAL_PYTHONW = schtasks_agent.pythonw_beside
_WIN_PY, _WIN_PYW = r"C:\FakePython\python.exe", r"C:\FakePython\pythonw.exe"


class FakeScheduler:
    """In-memory `agent_scheduler.Scheduler` double; never touches Task Scheduler."""

    label: str = "Task Scheduler task"

    def __init__(
        self,
        *,
        readings: dict[str, JobReading] | None = None,
        read_sequence: dict[str, list[JobReading]] | None = None,
        install_error: Exception | None = None,
        enable_error: Exception | None = None,
        start_error: Exception | None = None,
        uninstall_error: Exception | None = None,
        events: list[str] | None = None,
    ) -> None:
        self.readings: dict[str, JobReading] = dict(readings or {})
        self.read_sequence: dict[str, list[JobReading]] = {
            k: list(v) for k, v in (read_sequence or {}).items()
        }
        self.install_error = install_error
        self.enable_error = enable_error
        self.start_error = start_error
        self.uninstall_error = uninstall_error
        self.events = events
        self.installed: list[agent_scheduler.JobSpec] = []
        self.uninstalled: list[str] = []
        self.started: list[str] = []
        self.enabled_calls: list[tuple[str, bool]] = []

    def install(self, job: agent_scheduler.JobSpec) -> None:
        if self.install_error is not None:
            raise self.install_error
        self.installed.append(job)
        self.readings[job.name] = JobReading(JobState.INSTALLED, False, "")

    def uninstall(self, name: str) -> None:
        if self.uninstall_error is not None:
            raise self.uninstall_error
        if self.events is not None:
            self.events.append(f"uninstall:{name}")
        self.uninstalled.append(name)
        self.readings[name] = JobReading(JobState.ABSENT, False, "")

    def read(self, name: str) -> JobReading:
        seq = self.read_sequence.get(name)
        if seq:
            return seq.pop(0) if len(seq) > 1 else seq[0]
        return self.readings.get(name, JobReading(JobState.ABSENT, False, ""))

    def set_enabled(self, name: str, enabled: bool) -> None:
        if self.enable_error is not None:
            raise self.enable_error
        self.enabled_calls.append((name, enabled))

    def start(self, name: str) -> None:
        if self.start_error is not None:
            raise self.start_error
        self.started.append(name)
        self.readings[name] = JobReading(JobState.INSTALLED, True, "")


def _make_fake_python(test: unittest.TestCase, *, with_pythonw: bool = True) -> str:
    """Return a fake Windows Python path and stub `pythonw.exe` presence for POSIX hosts."""

    def _stub(py: str) -> str:
        return _REAL_PYTHONW(py, is_file=lambda p: with_pythonw and str(p) == _WIN_PYW)

    test.enterContext(
        mock.patch.object(schtasks_agent, "pythonw_beside", side_effect=_stub)
    )
    return _WIN_PY


def _windows_kit(
    test: unittest.TestCase, *, with_pythonw: bool = True
) -> _ln_host_fixtures.Kit:
    """A fake host marked `win32` whose launchctl fails if ever called."""
    kit = _ln_host_fixtures.make_kit(test)

    def forbid_launchctl(
        argv: object, timeout: float
    ) -> launchd_agent.Launchctl:  # pragma: no cover - must never run
        raise AssertionError(f"launchctl must not be called on Windows: {argv!r}")

    win_launchctl = launchd_agent.Launchctl(
        run=forbid_launchctl,  # type: ignore[arg-type]
        uid=0,
        clock=kit.launchd.clock,
        sleep=kit.launchd.sleep,
    )
    python_exe = _make_fake_python(test, with_pythonw=with_pythonw)
    script = kit.home.parent / "checkout" / "linernotes" / "linernotes.py"
    host = dataclasses.replace(
        kit.host,
        uid=kit.host.uid,
        python=python_exe,
        script=script,
        launchctl=win_launchctl,
        fstab=None,
        platform="win32",
    )
    return dataclasses.replace(kit, host=host)


class WindowsLinernotesInstallTest(unittest.TestCase):
    """Host-isolated tests for `ln_win_agent.install_windows_linernotes`."""

    def setUp(self) -> None:
        self.kit = _windows_kit(self)
        self.home = self.kit.home
        self.albums = self.home / "Albums"
        self.albums.mkdir()

    def test_install_registers_enables_starts_and_confirms_watch_task(self) -> None:
        scheduler = FakeScheduler(
            read_sequence={
                WATCH: [
                    JobReading(JobState.INSTALLED, False, ""),
                    JobReading(JobState.INSTALLED, True, ""),
                ]
            }
        )
        code = ln_win_agent.install_windows_linernotes(
            self.kit.host, scheduler=scheduler
        )
        self.assertEqual(code, 0, self.kit.err.getvalue())
        self.assertEqual(len(scheduler.installed), 1)
        job = scheduler.installed[0]
        self.assertEqual(job.name, "local.listensmith.linernotes.watch")
        self.assertTrue(job.program.lower().endswith("pythonw.exe"))
        self.assertEqual(Path(job.arguments[0]).name, "listensmith.py")
        self.assertEqual(job.arguments[1:], ("linernotes", "watch"))
        self.assertTrue(job.keep_running)
        self.assertTrue(job.at_login)
        self.assertIsNone(job.schedule)
        self.assertEqual(scheduler.enabled_calls, [(WATCH, True)])
        self.assertEqual(scheduler.started, [WATCH])
        self.assertIn("installed and running", self.kit.out.getvalue())

    def test_install_with_daily_and_albums_registers_both_tasks(self) -> None:
        scheduler = FakeScheduler()
        code = ln_win_agent.install_windows_linernotes(
            self.kit.host, albums=self.albums, daily=True, scheduler=scheduler
        )
        self.assertEqual(code, 0, self.kit.err.getvalue())
        self.assertEqual(len(scheduler.installed), 2)
        watch_spec, daily_spec = scheduler.installed
        self.assertEqual(watch_spec.name, WATCH)
        self.assertEqual(daily_spec.name, DAILY)
        self.assertEqual(
            daily_spec.schedule, os_schedule_gen.parse_daily_time(ln_agents.DAILY_TIME)
        )
        self.assertFalse(daily_spec.keep_running or daily_spec.at_login)
        self.assertEqual(
            daily_spec.arguments[1:],
            ("linernotes", "bulk", "--albums", str(self.albums.resolve())),
        )
        self.assertEqual(ln_paths.read_albums_dir(self.home), self.albums.resolve())
        self.assertEqual(scheduler.enabled_calls, [(WATCH, True), (DAILY, True)])

    def test_install_daily_uses_configured_albums_when_flag_omitted(self) -> None:
        ln_paths.write_albums_dir(self.home, self.albums)
        scheduler = FakeScheduler()
        code = ln_win_agent.install_windows_linernotes(
            self.kit.host, daily=True, scheduler=scheduler
        )
        self.assertEqual(code, 0, self.kit.err.getvalue())
        self.assertEqual(len(scheduler.installed), 2)
        self.assertEqual(scheduler.installed[1].arguments[1:], ("linernotes", "bulk"))

    def test_install_without_daily_removes_existing_daily_task(self) -> None:
        stopped: list[str] = []
        scheduler = FakeScheduler(
            readings={DAILY: JobReading(JobState.INSTALLED, False, "")}
        )
        code = ln_win_agent.install_windows_linernotes(
            self.kit.host, daily=False, scheduler=scheduler, end_task_fn=stopped.append
        )
        self.assertEqual(code, 0, self.kit.err.getvalue())
        self.assertEqual(stopped, [])
        self.assertEqual(scheduler.uninstalled, [DAILY])

    def test_install_without_daily_stops_running_daily_and_refuses_unknown(
        self,
    ) -> None:
        events: list[str] = []
        running_sched = FakeScheduler(
            readings={DAILY: JobReading(JobState.INSTALLED, True, "")}, events=events
        )
        code = ln_win_agent.install_windows_linernotes(
            self.kit.host,
            daily=False,
            scheduler=running_sched,
            end_task_fn=lambda name: events.append(f"end:{name}"),
        )
        self.assertEqual(code, 0, self.kit.err.getvalue())
        self.assertEqual(events, [f"end:{DAILY}", f"uninstall:{DAILY}"])

        kit2 = _windows_kit(self)
        unknown_sched = FakeScheduler(
            readings={DAILY: JobReading(JobState.UNKNOWN, None, "access denied")}
        )
        code2 = ln_win_agent.install_windows_linernotes(
            kit2.host, daily=False, scheduler=unknown_sched
        )
        self.assertEqual(code2, 2)
        self.assertEqual(unknown_sched.uninstalled, [])
        self.assertIn("access denied", kit2.err.getvalue())

    def test_install_returns_1_when_watch_task_does_not_report_running(self) -> None:
        sched = FakeScheduler(
            read_sequence={WATCH: [JobReading(JobState.INSTALLED, False, "")]}
        )
        self.assertEqual(
            ln_win_agent.install_windows_linernotes(self.kit.host, scheduler=sched), 1
        )
        self.assertIn("did not report running", self.kit.err.getvalue())

    def test_install_refuses_missing_albums_or_daily_without_albums(self) -> None:
        sched = FakeScheduler()
        install = ln_win_agent.install_windows_linernotes
        code = install(self.kit.host, albums=self.home / "NoSuch", scheduler=sched)
        self.assertEqual(code, 2)
        self.assertEqual(sched.installed, [])
        self.assertIn("does not exist", self.kit.err.getvalue())

        kit2 = _windows_kit(self)
        self.assertEqual(install(kit2.host, daily=True, scheduler=sched), 2)
        self.assertEqual(sched.installed, [])
        self.assertIn("--albums", kit2.err.getvalue())

    def test_install_refuses_missing_pythonw_or_scheduler_errors(self) -> None:
        install = ln_win_agent.install_windows_linernotes
        no_pyw = _windows_kit(self, with_pythonw=False)
        self.assertEqual(install(no_pyw.host, scheduler=FakeScheduler()), 2)
        self.assertIn("pythonw.exe", no_pyw.err.getvalue())

        err = agent_scheduler.SchedulerError
        cases = (
            ("install", FakeScheduler(install_error=err("install failed"))),
            ("enable", FakeScheduler(enable_error=err("enable failed"))),
            ("start", FakeScheduler(start_error=err("start failed"))),
        )
        for label, bad_sched in cases:
            with self.subTest(phase=label):
                kit = _windows_kit(self)
                self.assertEqual(install(kit.host, scheduler=bad_sched), 2)
                self.assertIn(f"{label} failed", kit.err.getvalue())


class WindowsLinernotesUninstallTest(unittest.TestCase):
    """Host-isolated tests for `ln_win_agent.uninstall_windows_linernotes`."""

    def setUp(self) -> None:
        self.kit = _windows_kit(self)
        self.home = self.kit.home

    def test_uninstall_stops_running_tasks_before_delete_and_keeps_data(self) -> None:
        paths = ln_paths.paths_for(self.home)
        ln_cache.open_cache(paths.cache_db).close()
        atomic_write.replace_text(paths.overrides_file, "# kept\n")
        events: list[str] = []
        scheduler = FakeScheduler(
            readings={
                DAILY: JobReading(JobState.INSTALLED, True, ""),
                WATCH: JobReading(JobState.INSTALLED, True, ""),
            },
            events=events,
        )
        code = ln_win_agent.uninstall_windows_linernotes(
            self.kit.host,
            scheduler=scheduler,
            end_task_fn=lambda name: events.append(f"end:{name}"),
        )
        self.assertEqual(code, 0)
        want = [
            f"end:{DAILY}",
            f"uninstall:{DAILY}",
            f"end:{WATCH}",
            f"uninstall:{WATCH}",
        ]
        self.assertEqual(events, want)
        self.assertTrue(paths.cache_db.is_file())
        self.assertTrue(paths.overrides_file.is_file())
        self.assertIn("uninstalled", self.kit.out.getvalue())

    def test_uninstall_skips_end_task_when_tasks_not_running(self) -> None:
        stopped: list[str] = []
        scheduler = FakeScheduler(
            readings={WATCH: JobReading(JobState.INSTALLED, False, "")}
        )
        code = ln_win_agent.uninstall_windows_linernotes(
            self.kit.host, scheduler=scheduler, end_task_fn=stopped.append
        )
        self.assertEqual(code, 0)
        self.assertEqual(stopped, [])
        self.assertEqual(scheduler.uninstalled, [DAILY, WATCH])

    def test_uninstall_returns_2_on_unknown_stop_error_or_uninstall_error(self) -> None:
        uninstall = ln_win_agent.uninstall_windows_linernotes
        stopped: list[str] = []
        unknown = FakeScheduler(
            readings={WATCH: JobReading(JobState.UNKNOWN, None, "access denied")}
        )
        self.assertEqual(
            uninstall(self.kit.host, scheduler=unknown, end_task_fn=stopped.append), 2
        )
        self.assertEqual(stopped, [])
        self.assertIn("access denied", self.kit.err.getvalue())

        running = FakeScheduler(
            readings={WATCH: JobReading(JobState.INSTALLED, True, "")}
        )

        def fail_stop(_name: str) -> None:
            raise schtasks_agent.SchtasksError("stop failed")

        kit2 = _windows_kit(self)
        self.assertEqual(
            uninstall(kit2.host, scheduler=running, end_task_fn=fail_stop), 2
        )
        self.assertNotIn(WATCH, running.uninstalled)
        self.assertIn("stop failed", kit2.err.getvalue())

        kit3 = _windows_kit(self)
        err_sched = FakeScheduler(
            uninstall_error=agent_scheduler.SchedulerError("delete failed")
        )
        self.assertEqual(uninstall(kit3.host, scheduler=err_sched), 2)
        self.assertIn("delete failed", kit3.err.getvalue())


class WindowsLinernotesStatusAndCliTest(unittest.TestCase):
    """Tests for `read_windows_task_state`, `ln_status` on win32, and CLI dispatch."""

    def setUp(self) -> None:
        self.kit = _windows_kit(self)
        self.home = self.kit.home

    def test_read_windows_task_state_maps_all_five_states(self) -> None:
        cases = (
            (JobReading(JobState.INSTALLED, True, ""), "running"),
            (JobReading(JobState.INSTALLED, False, ""), "ready"),
            (JobReading(JobState.DISABLED, False, ""), "disabled"),
            (JobReading(JobState.ABSENT, False, ""), "absent"),
            (JobReading(JobState.UNKNOWN, None, "query error"), "unknown"),
        )
        for reading, expected in cases:
            with self.subTest(expected=expected):
                sched = FakeScheduler(readings={WATCH: reading})
                got = ln_win_agent.read_windows_task_state(
                    self.kit.host, scheduler=sched
                )
                self.assertEqual(got, expected)

    def test_windows_status_reports_task_states_and_treats_disabled_as_healthy(
        self,
    ) -> None:
        ok, attn, cannot = (
            store_report.EXIT_HEALTHY,
            store_report.EXIT_ATTENTION,
            store_report.EXIT_CANNOT_JUDGE,
        )
        cases = (
            (JobReading(JobState.INSTALLED, True, ""), "running", ok),
            (JobReading(JobState.DISABLED, False, ""), "disabled", ok),
            (JobReading(JobState.INSTALLED, False, ""), "ready", attn),
            (JobReading(JobState.ABSENT, False, ""), "absent", attn),
            (JobReading(JobState.UNKNOWN, None, "denied"), "unknown", cannot),
        )
        for reading, expected_task, expected_exit in cases:
            with self.subTest(task=expected_task):
                scheduler = FakeScheduler(readings={WATCH: reading})
                report = ln_status.gather(self.kit.host, scheduler=scheduler)
                self.assertEqual(report.exit_code, expected_exit, report.reasons)
                rows = dict(report.rows)
                self.assertEqual(rows["task"], expected_task)
                self.assertIn("overrides", rows)
                self.assertIn("cache", rows)

    def test_windows_session_lines_absent_is_silent_and_budget_propagates(self) -> None:
        with mock.patch.object(
            ln_win_agent, "read_windows_task_state", return_value="absent"
        ) as read_mock:
            self.assertEqual(ln_status.session_lines(self.kit.host), [])
        read_mock.assert_called_once_with(
            self.kit.host, budget_s=store_report.SESSION_BUDGET_S
        )

        with mock.patch.object(
            ln_win_agent, "read_windows_task_state", return_value="running"
        ) as gather_mock:
            report = ln_status.gather(self.kit.host, budget_s=20.0)
        self.assertEqual(report.exit_code, store_report.EXIT_HEALTHY)
        self.assertEqual(gather_mock.call_args.kwargs["budget_s"], 20.0)

    def test_read_windows_task_state_clamps_timeout_to_budget(self) -> None:
        cap = ln_win_agent._query_timeout_cap
        self.assertIsNone(cap(None))
        self.assertEqual(cap(20.0), 10.0)
        self.assertEqual(cap(100.0), schtasks_agent.SCHTASKS_TIMEOUT_S)
        self.assertEqual(cap(0.5), 1.0)
        fake = FakeScheduler(readings={WATCH: JobReading(JobState.INSTALLED, True, "")})
        with mock.patch.object(
            ln_win_agent, "_default_scheduler", return_value=fake
        ) as sched_mock:
            state = ln_win_agent.read_windows_task_state(self.kit.host, budget_s=12.0)
        self.assertEqual(state, "running")
        sched_mock.assert_called_once_with(self.kit.host, budget_s=12.0)

    def test_windows_status_checks_config_overrides_and_cache(self) -> None:
        scheduler = FakeScheduler(
            readings={WATCH: JobReading(JobState.INSTALLED, True, "")}
        )
        cfg = ln_paths.config_path(self.home)
        cfg.parent.mkdir(parents=True, exist_ok=True)
        atomic_write.replace_text(cfg, "albums = 3\n")
        report_bad_cfg = ln_status.gather(self.kit.host, scheduler=scheduler)
        self.assertEqual(report_bad_cfg.exit_code, store_report.EXIT_CANNOT_JUDGE)

        cfg.unlink()
        paths = ln_paths.paths_for(self.home)
        paths.root.mkdir(parents=True, exist_ok=True)
        atomic_write.replace_text(
            paths.overrides_file, '[artist."Invented"]\nmbid = "not-a-uuid"\n'
        )
        report_bad_ov = ln_status.gather(self.kit.host, scheduler=scheduler)
        self.assertEqual(report_bad_ov.exit_code, store_report.EXIT_ATTENTION)
        self.assertEqual(dict(report_bad_ov.rows)["overrides"], "refused")

        with mock.patch.object(
            ln_win_agent, "read_windows_task_state", return_value="running"
        ):
            lines = ln_status.session_lines(self.kit.host)
        self.assertTrue(lines)
        self.assertIn("overrides file is refused", lines[0])

    def test_cli_install_and_uninstall_delegate_to_win_agent_on_win32(self) -> None:
        albums = self.home / "Albums"
        albums.mkdir()
        with mock.patch.object(
            ln_win_agent, "install_windows_linernotes", return_value=0
        ) as install_mock:
            code = linernotes.main(
                ["install", "--albums", str(albums), "--daily"],
                prog="listensmith linernotes",
                host=self.kit.host,
            )
        self.assertEqual(code, 0)
        install_mock.assert_called_once_with(self.kit.host, albums=albums, daily=True)

        with mock.patch.object(
            ln_win_agent, "uninstall_windows_linernotes", return_value=0
        ) as uninstall_mock:
            code = linernotes.main(
                ["uninstall"], prog="listensmith linernotes", host=self.kit.host
            )
        self.assertEqual(code, 0)
        uninstall_mock.assert_called_once_with(self.kit.host)


if __name__ == "__main__":  # pragma: no cover - direct entry point
    unittest.main()
