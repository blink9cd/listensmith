"""Host-isolated tests for Windows Task Scheduler install, uninstall, and task status."""

from __future__ import annotations

import dataclasses
import sys
import tempfile
import unittest
from dataclasses import dataclass, field
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_cli_fixtures as cli  # noqa: E402 - the suite's bootstrap
import _store_host_fixtures as kits  # noqa: E402
import agent_scheduler  # noqa: E402 - on sys.path once fixtures is imported
import launchd_agent  # noqa: E402 - on sys.path once fixtures is imported
import schtasks_agent  # noqa: E402 - on sys.path once fixtures is imported
import store_config  # noqa: E402 - on sys.path once fixtures is imported
import store_report  # noqa: E402 - on sys.path once fixtures is imported
import store_status  # noqa: E402 - on sys.path once fixtures is imported
import store_token  # noqa: E402 - on sys.path once fixtures is imported
import store_win_agent  # noqa: E402 - subject under test

_REAL_PYTHONW_BESIDE = schtasks_agent.pythonw_beside
_FAKE_WIN_PYTHON = r"C:\FakePython\python.exe"
_FAKE_WIN_PYTHONW = r"C:\FakePython\pythonw.exe"


@dataclass
class FakeScheduler:
    """In-memory Scheduler fake recording calls and returning scripted readings."""

    label: str = "Task Scheduler task"
    installed: list[agent_scheduler.JobSpec] = field(default_factory=list)
    uninstalled: list[str] = field(default_factory=list)
    enabled_calls: list[tuple[str, bool]] = field(default_factory=list)
    started: list[str] = field(default_factory=list)
    reading: agent_scheduler.JobReading = field(
        default_factory=lambda: agent_scheduler.JobReading(
            agent_scheduler.JobState.ABSENT, False, ""
        )
    )
    install_error: Exception | None = None
    uninstall_error: Exception | None = None
    start_error: Exception | None = None

    def install(self, job: agent_scheduler.JobSpec) -> None:
        if self.install_error is not None:
            raise self.install_error
        self.installed.append(job)

    def uninstall(self, name: str) -> None:
        if self.uninstall_error is not None:
            raise self.uninstall_error
        self.uninstalled.append(name)

    def read(self, name: str) -> agent_scheduler.JobReading:
        del name
        return self.reading

    def set_enabled(self, name: str, enabled: bool) -> None:
        self.enabled_calls.append((name, enabled))

    def start(self, name: str) -> None:
        if self.start_error is not None:
            raise self.start_error
        self.started.append(name)


def _windows_kit(
    test: unittest.TestCase, *, with_pythonw: bool = True
) -> tuple[kits.Kit, Path]:
    """A fake win32 host with a temp interpreter folder and script path."""
    kit = kits.make_kit(test)
    py_dir = tempfile.TemporaryDirectory()
    test.addCleanup(py_dir.cleanup)
    py_root = Path(py_dir.name).resolve()
    script = py_root / "listensmith" / "store" / "store.py"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_bytes(b"")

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
    # Use a Windows drive-letter path and inject is_file so the test runs on POSIX hosts too.
    test.enterContext(
        mock.patch.object(
            schtasks_agent,
            "pythonw_beside",
            side_effect=lambda py: _REAL_PYTHONW_BESIDE(
                py, is_file=lambda p: with_pythonw and str(p) == _FAKE_WIN_PYTHONW
            ),
        )
    )
    host = dataclasses.replace(
        kit.host,
        uid=kit.host.uid,
        python=_FAKE_WIN_PYTHON,
        script=script,
        launchctl=win_launchctl,
        fstab=None,
        platform="win32",
    )
    return dataclasses.replace(kit, host=host), py_root


class StoreWinAgentInstallTests(unittest.TestCase):
    """`install_windows_store` registers, starts, and confirms the store task."""

    def test_install_creates_config_token_registers_task_and_polls_ready(self) -> None:
        kit, _ = _windows_kit(self)
        scheduler = FakeScheduler()
        probes = iter([False, True])

        code = store_win_agent.install_windows_store(
            kit.host,
            scheduler=scheduler,
            probe=lambda _port: next(probes),
        )

        self.assertEqual(code, 0)
        self.assertTrue(store_config.config_path(kit.home).is_file())
        self.assertTrue(store_token.token_path(kit.home).is_file())
        self.assertEqual(len(scheduler.installed), 1)
        job = scheduler.installed[0]
        self.assertEqual(job.name, "local.listensmith.store")
        self.assertTrue(job.keep_running)
        self.assertTrue(job.at_login)
        self.assertIsNone(job.schedule)
        self.assertTrue(job.program.lower().endswith("pythonw.exe"))
        self.assertEqual(list(job.arguments[-2:]), ["store", "serve"])
        self.assertTrue(job.arguments[0].endswith("listensmith.py"))
        self.assertEqual(scheduler.enabled_calls, [("local.listensmith.store", True)])
        self.assertEqual(scheduler.started, ["local.listensmith.store"])
        self.assertIn("local.listensmith.store", kit.out.getvalue())

        # Probe timeout returns exit 1 after deadline expires.
        kit_timeout, _ = _windows_kit(self)
        timeout_scheduler = FakeScheduler()
        timeout_code = store_win_agent.install_windows_store(
            kit_timeout.host,
            scheduler=timeout_scheduler,
            probe=lambda _port: False,
        )
        self.assertEqual(timeout_code, 1)
        self.assertIn("did not answer", kit_timeout.err.getvalue())

    def test_install_preserves_existing_config_and_honors_port_override(self) -> None:
        kit, _ = _windows_kit(self)
        initial = dataclasses.replace(kits.default_config(kit), port=47835)
        store_config.write_config(kit.home, initial)
        seen_ports: list[int] = []
        scheduler = FakeScheduler()

        def record_port(target: list[int], port: int) -> bool:
            target.append(port)
            return True

        code = store_win_agent.install_windows_store(
            kit.host,
            scheduler=scheduler,
            probe=lambda port: record_port(seen_ports, port),
        )
        self.assertEqual(code, 0)
        self.assertEqual(seen_ports, [47835])

        # Explicit port override updates config and probes the new port.
        override_ports: list[int] = []
        code_override = store_win_agent.install_windows_store(
            kit.host,
            port=47836,
            scheduler=scheduler,
            probe=lambda port: record_port(override_ports, port),
        )
        self.assertEqual(code_override, 0)
        self.assertEqual(override_ports, [47836])
        self.assertEqual(store_config.read_config_file(kit.home).port, 47836)

    def test_install_returns_exit_2_on_refusals_and_scheduler_errors(self) -> None:
        # Missing pythonw.exe
        kit_no_pyw, _ = _windows_kit(self, with_pythonw=False)
        code = store_win_agent.install_windows_store(
            kit_no_pyw.host, scheduler=FakeScheduler(), probe=lambda _port: True
        )
        self.assertEqual(code, 2)
        self.assertIn("ERROR:", kit_no_pyw.err.getvalue())

        # Non-Windows python path
        kit_bad_py, _ = _windows_kit(self)
        bad_py_host = dataclasses.replace(kit_bad_py.host, python="/usr/bin/python3")
        code_bad_py = store_win_agent.install_windows_store(
            bad_py_host, scheduler=FakeScheduler(), probe=lambda _port: True
        )
        self.assertEqual(code_bad_py, 2)
        self.assertIn("ERROR:", kit_bad_py.err.getvalue())

        # Invalid port refusal
        kit_bad_port, _ = _windows_kit(self)
        code_port = store_win_agent.install_windows_store(
            kit_bad_port.host,
            port=80,
            scheduler=FakeScheduler(),
            probe=lambda _port: True,
        )
        self.assertEqual(code_port, 2)
        self.assertIn("ERROR:", kit_bad_port.err.getvalue())

        # SchedulerError on install
        kit_sched, _ = _windows_kit(self)
        failing_scheduler = FakeScheduler(
            install_error=agent_scheduler.SchedulerError("schtasks failed")
        )
        code_sched = store_win_agent.install_windows_store(
            kit_sched.host, scheduler=failing_scheduler, probe=lambda _port: True
        )
        self.assertEqual(code_sched, 2)
        self.assertIn("schtasks failed", kit_sched.err.getvalue())

    def test_install_default_probe_uses_store_status_probe(self) -> None:
        kit, _ = _windows_kit(self)
        scheduler = FakeScheduler()
        with mock.patch.object(
            store_status, "probe", return_value=store_status.Answer.STORE
        ) as mocked_probe:
            code = store_win_agent.install_windows_store(kit.host, scheduler=scheduler)
        self.assertEqual(code, 0)
        mocked_probe.assert_called_once()


class StoreWinAgentUninstallAndStatusTests(unittest.TestCase):
    """Uninstall removes the task while keeping data; status reports task state."""

    def test_uninstall_removes_task_and_preserves_data(self) -> None:
        kit, _ = _windows_kit(self)
        config = kits.default_config(kit)
        store_config.write_config(kit.home, config)
        store_token.ensure_token(store_token.token_path(kit.home), uid=kit.host.uid)
        db_path = store_config.database_path(config)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        db_path.write_bytes(b"sqlite-placeholder")

        scheduler = FakeScheduler()
        code = store_win_agent.uninstall_windows_store(kit.host, scheduler=scheduler)

        self.assertEqual(code, 0)
        self.assertEqual(scheduler.uninstalled, ["local.listensmith.store"])
        self.assertTrue(db_path.is_file())
        self.assertTrue(store_config.config_path(kit.home).is_file())
        self.assertTrue(store_token.token_path(kit.home).is_file())

        # SchedulerError during uninstall returns exit 2.
        failing = FakeScheduler(
            uninstall_error=agent_scheduler.SchedulerError("delete failed")
        )
        fail_code = store_win_agent.uninstall_windows_store(kit.host, scheduler=failing)
        self.assertEqual(fail_code, 2)
        self.assertIn("delete failed", kit.err.getvalue())

    def test_uninstall_ends_running_task_before_deleting(self) -> None:
        kit, _ = _windows_kit(self)
        events: list[str] = []

        class RecordingScheduler(FakeScheduler):
            def uninstall(self, name: str) -> None:
                events.append(f"uninstall:{name}")
                super().uninstall(name)

        scheduler = RecordingScheduler(
            reading=agent_scheduler.JobReading(
                agent_scheduler.JobState.INSTALLED, True, ""
            )
        )
        code = store_win_agent.uninstall_windows_store(
            kit.host,
            scheduler=scheduler,
            end_task_fn=lambda name: events.append(f"end:{name}"),
        )
        self.assertEqual(code, 0)
        self.assertEqual(
            events,
            ["end:local.listensmith.store", "uninstall:local.listensmith.store"],
        )

        # Ready (not running) task skips end_task_fn and still uninstalls.
        idle_kit, _ = _windows_kit(self)
        stopped_calls: list[str] = []
        idle_scheduler = FakeScheduler(
            reading=agent_scheduler.JobReading(
                agent_scheduler.JobState.INSTALLED, False, ""
            )
        )
        idle_code = store_win_agent.uninstall_windows_store(
            idle_kit.host,
            scheduler=idle_scheduler,
            end_task_fn=stopped_calls.append,
        )
        self.assertEqual(idle_code, 0)
        self.assertEqual(stopped_calls, [])
        self.assertEqual(idle_scheduler.uninstalled, ["local.listensmith.store"])

    def test_uninstall_refuses_on_unreadable_state_or_stop_error(self) -> None:
        # UNKNOWN task state refuses before stopping or deleting.
        kit_unknown, _ = _windows_kit(self)
        stopped_unknown: list[str] = []
        unknown_sched = FakeScheduler(
            reading=agent_scheduler.JobReading(
                agent_scheduler.JobState.UNKNOWN, None, "schtasks denied"
            )
        )
        code_unknown = store_win_agent.uninstall_windows_store(
            kit_unknown.host,
            scheduler=unknown_sched,
            end_task_fn=stopped_unknown.append,
        )
        self.assertEqual(code_unknown, 2)
        self.assertEqual(stopped_unknown, [])
        self.assertEqual(unknown_sched.uninstalled, [])
        self.assertIn("schtasks denied", kit_unknown.err.getvalue())

        # SchtasksError while stopping aborts before deleting the task.
        kit_stop_err, _ = _windows_kit(self)
        running_sched = FakeScheduler(
            reading=agent_scheduler.JobReading(
                agent_scheduler.JobState.INSTALLED, True, ""
            )
        )

        def fail_stop(_name: str) -> None:
            raise schtasks_agent.SchtasksError("end timed out")

        code_stop = store_win_agent.uninstall_windows_store(
            kit_stop_err.host,
            scheduler=running_sched,
            end_task_fn=fail_stop,
        )
        self.assertEqual(code_stop, 2)
        self.assertEqual(running_sched.uninstalled, [])
        self.assertIn("end timed out", kit_stop_err.err.getvalue())

    def test_read_windows_task_state_maps_all_job_readings(self) -> None:
        kit, _ = _windows_kit(self)
        cases = (
            (
                agent_scheduler.JobReading(
                    agent_scheduler.JobState.INSTALLED, True, ""
                ),
                "running",
            ),
            (
                agent_scheduler.JobReading(
                    agent_scheduler.JobState.INSTALLED, False, ""
                ),
                "ready",
            ),
            (
                agent_scheduler.JobReading(
                    agent_scheduler.JobState.DISABLED, False, ""
                ),
                "disabled",
            ),
            (
                agent_scheduler.JobReading(agent_scheduler.JobState.DISABLED, True, ""),
                "disabled",
            ),
            (
                agent_scheduler.JobReading(agent_scheduler.JobState.ABSENT, False, ""),
                "absent",
            ),
            (
                agent_scheduler.JobReading(
                    agent_scheduler.JobState.UNKNOWN, None, "err"
                ),
                "unknown",
            ),
        )
        for reading, expected in cases:
            with self.subTest(expected=expected, running=reading.running):
                scheduler = FakeScheduler(reading=reading)
                self.assertEqual(
                    store_win_agent.read_windows_task_state(
                        kit.host, scheduler=scheduler
                    ),
                    expected,
                )

    def test_windows_status_includes_task_row(self) -> None:
        kit, _ = _windows_kit(self)
        cli.write_config(kit, destination=None)
        cases = (
            ("running", store_status.Answer.STORE, store_report.EXIT_HEALTHY),
            ("running", store_status.Answer.SILENT, store_report.EXIT_ATTENTION),
            ("disabled", store_status.Answer.SILENT, store_report.EXIT_HEALTHY),
            ("absent", store_status.Answer.SILENT, store_report.EXIT_ATTENTION),
            ("absent", store_status.Answer.STORE, store_report.EXIT_HEALTHY),
            ("unknown", store_status.Answer.STORE, store_report.EXIT_CANNOT_JUDGE),
        )
        for task_state, answer, expected_exit in cases:
            with self.subTest(task_state=task_state, answer=answer):
                with (
                    mock.patch.object(
                        store_win_agent,
                        "read_windows_task_state",
                        return_value=task_state,
                    ),
                    mock.patch.object(
                        store_status, "probe_patiently", return_value=answer
                    ),
                ):
                    report = store_status.gather_status(kit.host)
                self.assertEqual(report.exit_code, expected_exit)
                self.assertEqual(dict(report.rows)["task"], task_state)

    def test_cli_install_and_uninstall_delegate_to_win_agent_on_win32(self) -> None:
        kit, _ = _windows_kit(self)
        with mock.patch.object(
            store_win_agent, "install_windows_store", return_value=0
        ) as mocked_install:
            ran_install = cli.run_cli(kit, "install", "--port", "47835")
        self.assertEqual(ran_install.code, 0)
        mocked_install.assert_called_once_with(kit.host, port=47835)

        with mock.patch.object(
            store_win_agent, "uninstall_windows_store", return_value=0
        ) as mocked_uninstall:
            ran_uninstall = cli.run_cli(kit, "uninstall")
        self.assertEqual(ran_uninstall.code, 0)
        mocked_uninstall.assert_called_once_with(kit.host)

    def test_cli_install_refuses_unsupported_flags_on_win32(self) -> None:
        cases = (
            (["--export-destination", "exports"], ("--export-destination",)),
            (["--data-dir", "data"], ("--data-dir",)),
            (["--export-time", "04:00"], ("--export-time",)),
            (
                [
                    "--export-destination",
                    "exports",
                    "--data-dir",
                    "data",
                    "--export-time",
                    "04:00",
                ],
                ("--export-destination", "--data-dir", "--export-time"),
            ),
        )
        for extra_args, expected_flags in cases:
            with self.subTest(extra_args=extra_args):
                kit, _ = _windows_kit(self)
                with mock.patch.object(
                    store_win_agent, "install_windows_store", return_value=0
                ) as mocked_install:
                    ran = cli.run_cli(kit, "install", *extra_args)
                self.assertEqual(ran.code, 2)
                mocked_install.assert_not_called()
                self.assertIn("ERROR:", ran.err)
                for flag in expected_flags:
                    self.assertIn(flag, ran.err)


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
