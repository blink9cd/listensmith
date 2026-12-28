"""Tests for Windows Task Scheduler install, uninstall, and task status in relay."""

from __future__ import annotations

import dataclasses
import secrets
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import _rl_fixtures  # noqa: E402, F401 - the tripwire, and src/ on sys.path
import _rl_host_fixtures  # noqa: E402
import agent_scheduler  # noqa: E402
import atomic_write  # noqa: E402
import contract  # noqa: E402
import launchd_agent  # noqa: E402
import relay  # noqa: E402
import rl_config  # noqa: E402
import rl_status  # noqa: E402
import rl_win_agent  # noqa: E402
import schtasks_agent  # noqa: E402
import store_report  # noqa: E402
import store_token  # noqa: E402

_REAL_PYTHONW_BESIDE = schtasks_agent.pythonw_beside
_FAKE_WIN_PYTHON = r"C:\FakePython\python.exe"
_FAKE_WIN_PYTHONW = r"C:\FakePython\pythonw.exe"


class FakeScheduler:
    """In-memory `agent_scheduler.Scheduler` double; never touches Task Scheduler."""

    label: str = "Task Scheduler task"

    def __init__(
        self,
        *,
        reading: agent_scheduler.JobReading | None = None,
        install_error: Exception | None = None,
        start_error: Exception | None = None,
        uninstall_error: Exception | None = None,
    ) -> None:
        self.reading = (
            agent_scheduler.JobReading(agent_scheduler.JobState.ABSENT, False, "")
            if reading is None
            else reading
        )
        self.install_error = install_error
        self.start_error = start_error
        self.uninstall_error = uninstall_error
        self.installed: list[agent_scheduler.JobSpec] = []
        self.uninstalled: list[str] = []
        self.started: list[str] = []
        self.enabled_calls: list[tuple[str, bool]] = []

    def install(self, job: agent_scheduler.JobSpec) -> None:
        if self.install_error is not None:
            raise self.install_error
        self.installed.append(job)
        self.reading = agent_scheduler.JobReading(
            agent_scheduler.JobState.INSTALLED, False, ""
        )

    def uninstall(self, name: str) -> None:
        if self.uninstall_error is not None:
            raise self.uninstall_error
        self.uninstalled.append(name)
        self.reading = agent_scheduler.JobReading(
            agent_scheduler.JobState.ABSENT, False, ""
        )

    def read(self, name: str) -> agent_scheduler.JobReading:
        del name
        return self.reading

    def set_enabled(self, name: str, enabled: bool) -> None:
        self.enabled_calls.append((name, enabled))

    def start(self, name: str) -> None:
        if self.start_error is not None:
            raise self.start_error
        self.started.append(name)
        self.reading = agent_scheduler.JobReading(
            agent_scheduler.JobState.INSTALLED, True, ""
        )


def _write_token(home: Path) -> str:
    """Write a valid 64-hex store token file under *home*."""
    token = secrets.token_hex(32)
    path = store_token.token_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write.replace_bytes(path, f"{token}\n".encode("ascii"), mode=0o600)
    return token


def _windows_kit(test: unittest.TestCase) -> _rl_host_fixtures.Kit:
    """A fake host marked `win32` whose launchctl fails if ever called."""
    kit = _rl_host_fixtures.make_kit(test)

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
    host = dataclasses.replace(
        kit.host,
        uid=kit.host.uid,
        launchctl=win_launchctl,
        fstab=None,
        platform="win32",
    )
    return dataclasses.replace(kit, host=host)


def _make_fake_python(test: unittest.TestCase, *, with_pythonw: bool = True) -> str:
    """Return a fake Windows Python path and stub `pythonw.exe` presence for POSIX hosts."""
    test.enterContext(
        mock.patch.object(
            schtasks_agent,
            "pythonw_beside",
            side_effect=lambda py: _REAL_PYTHONW_BESIDE(
                py, is_file=lambda p: with_pythonw and str(p) == _FAKE_WIN_PYTHONW
            ),
        )
    )
    return _FAKE_WIN_PYTHON


class WindowsRelayAgentTests(unittest.TestCase):
    """Host-isolated tests for `rl_win_agent` install, uninstall, and status."""

    def setUp(self) -> None:
        self.kit = _windows_kit(self)
        self.home = self.kit.home

    def test_install_refuses_when_store_token_missing(self) -> None:
        scheduler = FakeScheduler()
        code = rl_win_agent.install_windows_relay(
            self.kit.host,
            scheduler=scheduler,
            probe=lambda _port: True,
        )
        self.assertEqual(code, 2)
        self.assertEqual(scheduler.installed, [])
        self.assertIn("store install", self.kit.err.getvalue())

    def test_install_refuses_when_config_invalid(self) -> None:
        _write_token(self.home)
        cfg = rl_config.config_path(self.home)
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_bytes(b"port = [\n")
        scheduler = FakeScheduler()
        code = rl_win_agent.install_windows_relay(
            self.kit.host,
            scheduler=scheduler,
            probe=lambda _port: True,
        )
        self.assertEqual(code, 2)
        self.assertEqual(scheduler.installed, [])
        self.assertIn("relay.toml", self.kit.err.getvalue())

    def test_install_refuses_when_pythonw_missing(self) -> None:
        _write_token(self.home)
        scheduler = FakeScheduler()
        py_exe = _make_fake_python(self, with_pythonw=False)
        code = rl_win_agent.install_windows_relay(
            self.kit.host,
            scheduler=scheduler,
            probe=lambda _port: True,
            python_exe=py_exe,
        )
        self.assertEqual(code, 2)
        self.assertEqual(scheduler.installed, [])
        self.assertIn("pythonw.exe", self.kit.err.getvalue())

    def test_install_refuses_when_scheduler_raises(self) -> None:
        _write_token(self.home)
        py_exe = _make_fake_python(self, with_pythonw=True)
        for label, scheduler in (
            (
                "install",
                FakeScheduler(
                    install_error=agent_scheduler.SchedulerError("install failed")
                ),
            ),
            (
                "start",
                FakeScheduler(
                    start_error=agent_scheduler.SchedulerError("start failed")
                ),
            ),
        ):
            with self.subTest(phase=label):
                code = rl_win_agent.install_windows_relay(
                    self.kit.host,
                    scheduler=scheduler,
                    probe=lambda _port: True,
                    python_exe=py_exe,
                )
                self.assertEqual(code, 2)
                self.assertIn(f"{label} failed", self.kit.err.getvalue())

    def test_install_registers_task_and_polls_now(self) -> None:
        _write_token(self.home)
        py_exe = _make_fake_python(self, with_pythonw=True)
        scheduler = FakeScheduler()
        seen_ports: list[int] = []
        replies = iter((False, True))

        def fake_probe(port: int) -> bool:
            seen_ports.append(port)
            return next(replies)

        code = rl_win_agent.install_windows_relay(
            self.kit.host,
            scheduler=scheduler,
            probe=fake_probe,
            python_exe=py_exe,
        )
        self.assertEqual(code, 0, self.kit.err.getvalue())
        self.assertEqual(len(scheduler.installed), 1)
        job = scheduler.installed[0]
        self.assertEqual(job.name, rl_win_agent.RELAY_TASK_NAME)
        self.assertEqual(job.name, "local.listensmith.relay")
        self.assertTrue(job.keep_running)
        self.assertTrue(job.at_login)
        self.assertIsNone(job.schedule)
        self.assertTrue(job.program.lower().endswith("pythonw.exe"))
        self.assertEqual(Path(job.arguments[0]).name, "listensmith.py")
        self.assertEqual(job.arguments[1:], ("relay", "serve"))
        self.assertEqual(scheduler.started, ["local.listensmith.relay"])
        default_port = contract.load_defaults().relay_port
        self.assertEqual(seen_ports, [default_port, default_port])
        self.assertIn(f"http://127.0.0.1:{default_port}/", self.kit.out.getvalue())

        # Timeout returns 1 even though the task is registered and started.
        timeout_kit = _windows_kit(self)
        _write_token(timeout_kit.home)
        timeout_scheduler = FakeScheduler()
        timeout_code = rl_win_agent.install_windows_relay(
            timeout_kit.host,
            scheduler=timeout_scheduler,
            probe=lambda _port: False,
            python_exe=py_exe,
        )
        self.assertEqual(timeout_code, 1)
        self.assertEqual(timeout_scheduler.started, ["local.listensmith.relay"])
        self.assertIn("did not answer", timeout_kit.err.getvalue())

    def test_install_uses_configured_port_from_relay_toml(self) -> None:
        _write_token(self.home)
        custom_port = 48123
        config = rl_config.RelayConfig(
            port=custom_port,
            roots=(),
            local_name=None,
            idle_after_s=rl_config.DEFAULT_IDLE_AFTER_S,
            bind=rl_config.LOOPBACK_BIND,
        )
        rl_config.write_config(self.home, config, self.kit.git.run)
        py_exe = _make_fake_python(self, with_pythonw=True)
        scheduler = FakeScheduler()
        probed: list[int] = []

        def record_probe(port: int) -> bool:
            probed.append(port)
            return True

        code = rl_win_agent.install_windows_relay(
            self.kit.host,
            scheduler=scheduler,
            probe=record_probe,
            python_exe=py_exe,
        )
        self.assertEqual(code, 0)
        self.assertEqual(probed, [custom_port])
        self.assertIn(f"http://127.0.0.1:{custom_port}/", self.kit.out.getvalue())

    def test_uninstall_removes_task_and_keeps_config(self) -> None:
        cfg_path = rl_config.config_path(self.home)
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write.replace_text(cfg_path, "roots = []\n")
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
        code = rl_win_agent.uninstall_windows_relay(
            self.kit.host,
            scheduler=scheduler,
            end_task_fn=lambda name: events.append(f"end:{name}"),
        )
        self.assertEqual(code, 0)
        self.assertEqual(
            events,
            ["end:local.listensmith.relay", "uninstall:local.listensmith.relay"],
        )
        self.assertEqual(scheduler.uninstalled, ["local.listensmith.relay"])
        self.assertTrue(cfg_path.is_file())
        self.assertEqual(cfg_path.read_text(encoding="utf-8"), "roots = []\n")
        self.assertIn("uninstalled", self.kit.out.getvalue())

    def test_uninstall_skips_end_task_when_not_running(self) -> None:
        stopped: list[str] = []
        scheduler = FakeScheduler(
            reading=agent_scheduler.JobReading(
                agent_scheduler.JobState.INSTALLED, False, ""
            )
        )
        code = rl_win_agent.uninstall_windows_relay(
            self.kit.host,
            scheduler=scheduler,
            end_task_fn=stopped.append,
        )
        self.assertEqual(code, 0)
        self.assertEqual(stopped, [])
        self.assertEqual(scheduler.uninstalled, ["local.listensmith.relay"])

    def test_uninstall_returns_2_on_unreadable_state_stop_error_or_scheduler_error(
        self,
    ) -> None:
        # UNKNOWN state refuses before stopping or deleting.
        stopped: list[str] = []
        unknown_sched = FakeScheduler(
            reading=agent_scheduler.JobReading(
                agent_scheduler.JobState.UNKNOWN, None, "query denied"
            )
        )
        code_unknown = rl_win_agent.uninstall_windows_relay(
            self.kit.host,
            scheduler=unknown_sched,
            end_task_fn=stopped.append,
        )
        self.assertEqual(code_unknown, 2)
        self.assertEqual(stopped, [])
        self.assertEqual(unknown_sched.uninstalled, [])
        self.assertIn("query denied", self.kit.err.getvalue())

        # SchtasksError while stopping aborts before deleting the task.
        running_sched = FakeScheduler(
            reading=agent_scheduler.JobReading(
                agent_scheduler.JobState.INSTALLED, True, ""
            )
        )

        def fail_stop(_name: str) -> None:
            raise schtasks_agent.SchtasksError("stop failed")

        code_stop = rl_win_agent.uninstall_windows_relay(
            self.kit.host,
            scheduler=running_sched,
            end_task_fn=fail_stop,
        )
        self.assertEqual(code_stop, 2)
        self.assertEqual(running_sched.uninstalled, [])
        self.assertIn("stop failed", self.kit.err.getvalue())

        # SchedulerError during uninstall returns 2.
        scheduler = FakeScheduler(
            uninstall_error=agent_scheduler.SchedulerError("delete failed")
        )
        code = rl_win_agent.uninstall_windows_relay(self.kit.host, scheduler=scheduler)
        self.assertEqual(code, 2)
        self.assertIn("delete failed", self.kit.err.getvalue())

    def test_read_windows_task_state_maps_all_states(self) -> None:
        r, s = agent_scheduler.JobReading, agent_scheduler.JobState
        cases = (
            (r(s.INSTALLED, True, ""), "running"),
            (r(s.INSTALLED, False, ""), "ready"),
            (r(s.DISABLED, False, ""), "disabled"),
            (r(s.ABSENT, False, ""), "absent"),
            (r(s.UNKNOWN, None, "schtasks failed"), "unknown"),
        )
        for reading, expected in cases:
            with self.subTest(expected=expected):
                got = rl_win_agent.read_windows_task_state(
                    self.kit.host, scheduler=FakeScheduler(reading=reading)
                )
                self.assertEqual(got, expected)

    def test_windows_status_includes_task_row(self) -> None:
        reading_cls = agent_scheduler.JobReading
        state_cls = agent_scheduler.JobState
        cases = (
            (
                reading_cls(state_cls.INSTALLED, True, ""),
                rl_status.Answer.RELAY,
                "running",
                store_report.EXIT_HEALTHY,
            ),
            (
                reading_cls(state_cls.DISABLED, False, ""),
                rl_status.Answer.SILENT,
                "disabled",
                store_report.EXIT_HEALTHY,
            ),
            (
                reading_cls(state_cls.ABSENT, False, ""),
                rl_status.Answer.SILENT,
                "absent",
                store_report.EXIT_ATTENTION,
            ),
        )
        for reading, answer, expected_task, expected_exit in cases:
            with (
                self.subTest(task=expected_task),
                mock.patch.object(rl_status, "probe_patiently", return_value=answer),
            ):
                report = rl_status.gather(
                    self.kit.host, scheduler=FakeScheduler(reading=reading)
                )
                self.assertEqual(report.exit_code, expected_exit)
                self.assertEqual(dict(report.rows)["task"], expected_task)
                rows_json = rl_status.report_json(report)["rows"]
                assert isinstance(rows_json, list)
                self.assertIn(["task", expected_task], rows_json)

    def test_cli_install_and_uninstall_delegate_to_win_agent_on_win32(self) -> None:
        with mock.patch.object(
            rl_win_agent, "install_windows_relay", return_value=0
        ) as m:
            self.assertEqual(
                relay.main(["install"], prog="listensmith relay", host=self.kit.host), 0
            )
        m.assert_called_once_with(self.kit.host)
        with mock.patch.object(
            rl_win_agent, "uninstall_windows_relay", return_value=0
        ) as m:
            self.assertEqual(
                relay.main(["uninstall"], prog="listensmith relay", host=self.kit.host),
                0,
            )
        m.assert_called_once_with(self.kit.host)

    def test_cli_install_refuses_unsupported_flags_on_win32(self) -> None:
        cases = (
            (["install", "--music-root", str(self.home)], ("--music-root",)),
            (["install", "--local-name", "example.local"], ("--local-name",)),
            (["install", "--bind", "127.0.0.1"], ("--bind",)),
            (["install", "--bind", ""], ("--bind",)),
            (["install", "--scrobbler", str(self.home / "s.py")], ("--scrobbler",)),
            (
                ["install", "--music-root", str(self.home), "--bind", "127.0.0.1"],
                ("--music-root", "--bind"),
            ),
        )
        for argv, expected_flags in cases:
            with self.subTest(argv=argv):
                kit = _windows_kit(self)
                with mock.patch.object(
                    rl_win_agent, "install_windows_relay", return_value=0
                ) as m:
                    code = relay.main(argv, prog="listensmith relay", host=kit.host)
                self.assertEqual(code, 2)
                m.assert_not_called()
                err = kit.err.getvalue()
                self.assertIn("ERROR:", err)
                for flag in expected_flags:
                    self.assertIn(flag, err)

    def test_default_probe_delegates_to_rl_status_probe(self) -> None:
        with mock.patch.object(
            rl_status, "probe", return_value=rl_status.Answer.RELAY
        ) as m:
            self.assertTrue(rl_win_agent._default_probe(47832))
        m.assert_called_once_with(47832, rl_win_agent.INSTALL_PROBE_TIMEOUT_S)
        with mock.patch.object(
            rl_status, "probe", return_value=rl_status.Answer.SILENT
        ):
            self.assertFalse(rl_win_agent._default_probe(47832))


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
