"""Host-isolated tests for ``wa_win_agent`` (install, rollback, uninstall, task state).

All tests inject a fake ``Scheduler``, fake publish/stop/readiness seams, and temporary
directories so nothing touches real Task Scheduler, ``dotnet``, or ``%LOCALAPPDATA%``.

Entry point assumptions: loaded via ``test_windows_adapter.py`` or ``unittest``.
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

_TESTS_DIR = Path(__file__).resolve().parent
_ADAPTER_DIR = _TESTS_DIR.parent
if str(_ADAPTER_DIR) not in sys.path:
    sys.path.insert(0, str(_ADAPTER_DIR))

import windows_adapter  # noqa: E402 - bootstraps src/ and shared libs on sys.path
import agent_scheduler  # noqa: E402 - scheduler contract types
import schtasks_agent  # noqa: E402 - SchtasksError for fallback test
import wa_ops  # noqa: E402 - host and ops dataclasses
import wa_win_agent  # noqa: E402 - subject under test


class FakeScheduler:
    """In-memory ``agent_scheduler.Scheduler`` recording every call."""

    label = "Task Scheduler task"

    def __init__(
        self,
        initial: agent_scheduler.JobReading | None = None,
        *,
        fail_install: Exception | None = None,
        fail_uninstall: Exception | None = None,
        fail_start: Exception | None = None,
        fail_disable: Exception | None = None,
        fail_reenable: Exception | None = None,
        read_after_disable: agent_scheduler.JobReading | None = None,
    ) -> None:
        self.reading = initial or agent_scheduler.JobReading(
            agent_scheduler.JobState.ABSENT, False, ""
        )
        self.fail_install = fail_install
        self.fail_uninstall = fail_uninstall
        self.fail_start = fail_start
        self.fail_disable = fail_disable
        self.fail_reenable = fail_reenable
        self.read_after_disable = read_after_disable
        self.installed_specs: list[agent_scheduler.JobSpec] = []
        self.events: list[tuple[str, object]] = []

    def read(self, name: str) -> agent_scheduler.JobReading:
        self.events.append(("read", name))
        return self.reading

    def install(self, job: agent_scheduler.JobSpec) -> None:
        self.events.append(("install", job.name))
        if self.fail_install is not None:
            raise self.fail_install
        self.installed_specs.append(job)
        self.reading = agent_scheduler.JobReading(
            agent_scheduler.JobState.INSTALLED, False, ""
        )

    def uninstall(self, name: str) -> None:
        self.events.append(("uninstall", name))
        if self.fail_uninstall is not None:
            raise self.fail_uninstall
        self.reading = agent_scheduler.JobReading(
            agent_scheduler.JobState.ABSENT, False, ""
        )

    def set_enabled(self, name: str, enabled: bool) -> None:
        self.events.append(("set_enabled", (name, enabled)))
        if not enabled and self.fail_disable is not None:
            raise self.fail_disable
        if enabled and self.fail_reenable is not None:
            raise self.fail_reenable
        if not enabled and self.read_after_disable is not None:
            self.reading = self.read_after_disable
            return
        state = (
            agent_scheduler.JobState.INSTALLED
            if enabled
            else agent_scheduler.JobState.DISABLED
        )
        self.reading = agent_scheduler.JobReading(state, self.reading.running, "")

    def start(self, name: str) -> None:
        self.events.append(("start", name))
        if self.fail_start is not None:
            raise self.fail_start
        self.reading = agent_scheduler.JobReading(
            agent_scheduler.JobState.INSTALLED, True, ""
        )


def make_host(
    home: Path, adapter_dir: Path
) -> tuple[wa_ops.AdapterHost, io.StringIO, io.StringIO]:
    """Create an isolated ``AdapterHost`` capturing stdout and stderr."""
    out, err = io.StringIO(), io.StringIO()
    host = wa_ops.AdapterHost(home=home, adapter_dir=adapter_dir, out=out, err=err)
    return host, out, err


def create_csproj(adapter_dir: Path) -> Path:
    """Create a placeholder ``WindowsAdapter.Host.csproj`` under ``adapter_dir``."""
    csproj = adapter_dir / "app" / "Host" / "WindowsAdapter.Host.csproj"
    csproj.parent.mkdir(parents=True, exist_ok=True)
    csproj.write_text("<Project />\n", encoding="utf-8", newline="\n")
    return csproj


def write_exe(folder: Path, content: bytes = b"exe") -> Path:
    """Write a dummy ``WindowsAdapter.Host.exe`` inside ``folder``."""
    folder.mkdir(parents=True, exist_ok=True)
    exe = folder / wa_ops.HOST_EXE_NAME
    exe.write_bytes(content)
    return exe


def publish_stub(staging: Path) -> int:
    """Fake ``publish_fn`` that writes ``WindowsAdapter.Host.exe`` and exits 0."""
    write_exe(staging, b"published")
    return 0


class InstallWindowsAdapterTest(unittest.TestCase):
    """Staged WinExe publish, atomic swap, Task Scheduler registration, and rollback."""

    def test_install_publishes_winexe_swaps_atomically_and_registers_task(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            adapter_dir = root / "adapter"
            csproj = create_csproj(adapter_dir)
            local_app_data = root / "localappdata"
            write_exe(
                local_app_data / "listensmith" / "windows_adapter.staging", b"stale"
            )
            write_exe(local_app_data / "listensmith" / "windows_adapter", b"old")
            host, out, err = make_host(root / "home", adapter_dir)
            sched = FakeScheduler(
                initial=agent_scheduler.JobReading(
                    agent_scheduler.JobState.INSTALLED, True, ""
                )
            )
            stopped: list[str] = []
            seen_argv: list[list[str]] = []

            def fake_run(argv: Sequence[str]) -> int:
                seen_argv.append(list(argv))
                write_exe(Path(argv[list(argv).index("-o") + 1]), b"new-winexe")
                return 0

            code = wa_win_agent.install_windows_adapter(
                host,
                scheduler=sched,
                end_task_fn=stopped.append,
                wait_ready=lambda: True,
                local_app_data=local_app_data,
                ops=wa_ops.AdapterOps(run_command=fake_run),
            )
            self.assertEqual(code, wa_ops.EXIT_OK, msg=err.getvalue())
            self.assertIn(wa_win_agent.ADAPTER_TASK_NAME, out.getvalue())

            staging = local_app_data / "listensmith" / "windows_adapter.staging"
            installed_exe = (
                local_app_data
                / "listensmith"
                / "windows_adapter"
                / wa_ops.HOST_EXE_NAME
            )
            self.assertEqual(
                seen_argv,
                [
                    [
                        "dotnet",
                        "publish",
                        str(csproj),
                        "-c",
                        "Release",
                        "-r",
                        "win-x64",
                        "--no-self-contained",
                        "-p:RestoreLockedMode=true",
                        "-p:OutputType=WinExe",
                        "-o",
                        str(staging),
                    ]
                ],
            )
            self.assertFalse(staging.exists())
            self.assertEqual(installed_exe.read_bytes(), b"new-winexe")
            self.assertEqual(stopped, [wa_win_agent.ADAPTER_TASK_NAME])
            job = sched.installed_specs[0]
            self.assertEqual(job.name, wa_win_agent.ADAPTER_TASK_NAME)
            self.assertEqual(job.program, str(installed_exe))
            self.assertEqual(job.arguments, ())
            self.assertTrue(job.keep_running)
            self.assertTrue(job.at_login)
            self.assertIsNone(job.schedule)

    def test_install_passes_custom_config_and_polls_status_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            custom_data = root / "data"
            custom_cfg = root / "custom.json"
            custom_cfg.write_text(
                json.dumps({"data_dir": str(custom_data)}) + "\n",
                encoding="utf-8",
                newline="\n",
            )
            status_file = custom_data / "state" / "status.json"
            host, _out, err = make_host(root / "home", root / "adapter")
            sched = FakeScheduler()
            polls, now = {"n": 0}, {"t": 0.0}
            payloads = [
                "{not-json",
                "[" * 1500 + "]" * 1500,
                "[1, 2]",
                '{"running": true, "pid": true}',
                f'{{"running": true, "pid": {wa_ops.MAX_PID + 1}, "started_at": 1700000100}}',
                '{"running": true, "pid": 5150}',
                '{"running": true, "pid": 5150, "started_at": true}',
                '{"running": true, "pid": 5150, "started_at": Infinity}',
                '{"running": true, "pid": 5150, "started_at": 1700000099}',
                '{"running": true, "pid": 5150, "started_at": 1700000100}',
            ]

            def fake_sleep(dt: float) -> None:
                now["t"] += dt
                polls["n"] += 1
                status_file.parent.mkdir(parents=True, exist_ok=True)
                idx = min(polls["n"] - 1, len(payloads) - 1)
                status_file.write_text(
                    payloads[idx] + "\n", encoding="utf-8", newline="\n"
                )

            code = wa_win_agent.install_windows_adapter(
                host,
                config_arg=str(custom_cfg),
                scheduler=sched,
                end_task_fn=lambda _n: None,
                publish_fn=publish_stub,
                local_app_data=root / "localappdata",
                ops=wa_ops.AdapterOps(is_pid_alive=lambda pid: pid == 5150),
                clock=lambda: now["t"],
                wall_clock=lambda: 1700000100.5,
                sleep=fake_sleep,
            )
            self.assertEqual(code, wa_ops.EXIT_OK, msg=err.getvalue())
            self.assertEqual(
                sched.installed_specs[0].arguments, ("--config", str(custom_cfg))
            )

            # Relative --config is normalized to an absolute path in JobSpec.
            rel_sched = FakeScheduler()
            rel_code = wa_win_agent.install_windows_adapter(
                host,
                config_arg="relative_win.json",
                scheduler=rel_sched,
                end_task_fn=lambda _n: None,
                publish_fn=publish_stub,
                wait_ready=lambda: True,
                local_app_data=root / "localappdata",
            )
            self.assertEqual(rel_code, wa_ops.EXIT_OK)
            self.assertEqual(
                rel_sched.installed_specs[0].arguments,
                ("--config", str(Path("relative_win.json").absolute())),
            )

    def test_install_rolls_back_backup_and_reenables_on_scheduler_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local_app_data = root / "localappdata"
            install_dir = local_app_data / "listensmith" / "windows_adapter"
            prev_dir = local_app_data / "listensmith" / "windows_adapter.prev"
            write_exe(install_dir, b"old-good-exe")
            host, _out, err = make_host(root / "home", root / "adapter")
            sched = FakeScheduler(
                initial=agent_scheduler.JobReading(
                    agent_scheduler.JobState.INSTALLED, False, ""
                ),
                fail_install=agent_scheduler.SchedulerError("schtasks create failed"),
            )
            code = wa_win_agent.install_windows_adapter(
                host,
                scheduler=sched,
                end_task_fn=lambda _n: None,
                publish_fn=publish_stub,
                wait_ready=lambda: True,
                local_app_data=local_app_data,
            )
            self.assertEqual(code, wa_ops.EXIT_REFUSED)
            self.assertIn("schtasks create failed", err.getvalue())
            self.assertEqual(
                (install_dir / wa_ops.HOST_EXE_NAME).read_bytes(), b"old-good-exe"
            )
            self.assertFalse(prev_dir.exists())
            self.assertIn(
                ("set_enabled", (wa_win_agent.ADAPTER_TASK_NAME, True)), sched.events
            )
            self.assertNotIn(("start", wa_win_agent.ADAPTER_TASK_NAME), sched.events)

    def test_install_refuses_symlink_or_reparse_target(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local_app_data = root / "localappdata"
            (local_app_data / "listensmith").mkdir(parents=True)
            host, _out, err = make_host(root / "home", root / "adapter")
            published = False

            def fake_publish(_staging: Path) -> int:
                nonlocal published
                published = True
                return 0

            with mock.patch("atomic_write.is_link_like", return_value=True):
                code = wa_win_agent.install_windows_adapter(
                    host,
                    scheduler=FakeScheduler(),
                    end_task_fn=lambda _n: None,
                    publish_fn=fake_publish,
                    local_app_data=local_app_data,
                )
            self.assertEqual(code, wa_ops.EXIT_REFUSED)
            self.assertFalse(published)
            self.assertIn("symbolic link", err.getvalue().lower())

    def test_install_warns_when_fresh_rollback_cleanup_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local_app_data = root / "localappdata"
            host, _out, err = make_host(root / "home", root / "adapter")
            sched = FakeScheduler(
                fail_install=agent_scheduler.SchedulerError("register failed")
            )
            with mock.patch(
                "wa_swap.rmtree_no_junctions", side_effect=OSError("locked")
            ):
                code = wa_win_agent.install_windows_adapter(
                    host,
                    scheduler=sched,
                    end_task_fn=lambda _n: None,
                    publish_fn=publish_stub,
                    wait_ready=lambda: True,
                    local_app_data=local_app_data,
                )
            self.assertEqual(code, wa_ops.EXIT_REFUSED)
            self.assertIn(
                "WARNING: could not remove failed install folder", err.getvalue()
            )
            self.assertIn("register failed", err.getvalue())


class UninstallAndStatusTaskStateTest(unittest.TestCase):
    """``uninstall``, ``read_windows_task_state``, and ``status --json``."""

    def test_uninstall_stops_and_removes_task_keeping_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            installed_exe = write_exe(
                root / "localappdata" / "listensmith" / "windows_adapter", b"keep"
            )
            cfg = wa_ops.default_config_path(home)
            cfg.parent.mkdir(parents=True, exist_ok=True)
            cfg.write_text('{"device": "Desk"}\n', encoding="utf-8", newline="\n")
            host, out, err = make_host(home, root / "adapter")
            sched = FakeScheduler(
                initial=agent_scheduler.JobReading(
                    agent_scheduler.JobState.INSTALLED, True, ""
                )
            )
            stopped: list[str] = []
            code = wa_win_agent.uninstall_windows_adapter(
                host, scheduler=sched, end_task_fn=stopped.append
            )
            self.assertEqual(code, wa_ops.EXIT_OK, msg=err.getvalue())
            self.assertEqual(stopped, [wa_win_agent.ADAPTER_TASK_NAME])
            self.assertTrue(installed_exe.is_file() and cfg.is_file())
            self.assertIn(wa_win_agent.ADAPTER_TASK_NAME, out.getvalue())

    def test_read_windows_task_state_maps_all_states_and_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            host, _o, _e = make_host(root / "home", root / "adapter")
            cases = (
                (agent_scheduler.JobState.INSTALLED, True, "running"),
                (agent_scheduler.JobState.INSTALLED, False, "ready"),
                (agent_scheduler.JobState.DISABLED, False, "disabled"),
                (agent_scheduler.JobState.ABSENT, False, "absent"),
                (agent_scheduler.JobState.UNKNOWN, None, "unknown"),
            )
            for state, running, expected in cases:
                reading = agent_scheduler.JobReading(state, running, "")
                self.assertEqual(
                    wa_win_agent.read_windows_task_state(
                        host, scheduler=FakeScheduler(initial=reading)
                    ),
                    expected,
                )
            with mock.patch(
                "wa_win_agent._default_scheduler_and_stopper",
                side_effect=schtasks_agent.SchtasksError("non-win"),
            ):
                self.assertEqual(wa_win_agent.read_windows_task_state(host), "unknown")

    def test_status_json_includes_task_state_and_preserves_status_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            status_path = (
                home
                / ".local"
                / "share"
                / "listensmith"
                / "windows"
                / "state"
                / "status.json"
            )
            status_path.parent.mkdir(parents=True, exist_ok=True)
            status_path.write_text(
                json.dumps(
                    {
                        "running": True,
                        "pid": 4242,
                        "version": "0.1.0",
                        "started_at": 1700000000.0,
                        "updated_at": 1700000110.0,
                        "queue_depth": 0,
                        "refused_count": 0,
                        "active_players": [],
                        "unknown_players": [],
                        "last_store_ok_at": 1700000100.0,
                        "last_relay_ok_at": 1700000105.0,
                        "last_error": None,
                    }
                )
                + "\n",
                encoding="utf-8",
                newline="\n",
            )
            host, out, _e = make_host(home, root / "adapter")
            ops = wa_ops.AdapterOps(
                is_pid_alive=lambda pid: pid == 4242,
                read_task_state=lambda _h: "running",
            )
            self.assertEqual(
                windows_adapter.main(["status", "--json"], host=host, ops=ops),
                wa_ops.EXIT_OK,
            )
            parsed = json.loads(out.getvalue())
            self.assertEqual(
                set(parsed.keys()),
                {
                    "status_file_present",
                    "running",
                    "pid",
                    "version",
                    "started_at",
                    "updated_at",
                    "queue_depth",
                    "refused_count",
                    "active_players",
                    "unknown_players",
                    "last_store_ok_at",
                    "last_relay_ok_at",
                    "last_error",
                    "task_state",
                },
            )
            self.assertEqual(parsed["task_state"], "running")

            status_path.unlink()
            host2, out2, _e2 = make_host(home, root / "adapter")
            with mock.patch(
                "wa_win_agent.read_windows_task_state", return_value="disabled"
            ):
                self.assertEqual(
                    windows_adapter.main(["status", "--json"], host=host2),
                    wa_ops.EXIT_REFUSED,
                )
            self.assertEqual(json.loads(out2.getvalue())["task_state"], "disabled")


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
