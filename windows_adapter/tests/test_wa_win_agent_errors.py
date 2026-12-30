"""Error-path and rollback branch tests for ``wa_win_agent``.

All tests use injected fakes and temporary directories; nothing touches real Task
Scheduler, ``dotnet``, or ``%LOCALAPPDATA%``.

Entry point assumptions: loaded via ``test_windows_adapter.py`` or ``unittest``.
"""

from __future__ import annotations

import os
import subprocess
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
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))

import windows_adapter  # noqa: E402, F401 - bootstraps src/ and shared libs
import agent_scheduler  # noqa: E402 - scheduler contract types
import schtasks_agent  # noqa: E402 - SchtasksError for stop-failure tests
import test_wa_win_agent  # noqa: E402 - shared FakeScheduler and helpers
import wa_ops  # noqa: E402 - host and ops dataclasses
import wa_win_agent  # noqa: E402 - subject under test

FakeScheduler = test_wa_win_agent.FakeScheduler
create_csproj = test_wa_win_agent.create_csproj
make_host = test_wa_win_agent.make_host
publish_stub = test_wa_win_agent.publish_stub


class InstallErrorBranchesTest(unittest.TestCase):
    """Covers preflight, publish, stop, swap, start, and readiness error branches."""

    def test_install_returns_1_on_readiness_timeout_or_start_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local_app_data = root / "localappdata"
            host, _o, err = make_host(root / "home", root / "adapter")
            now = {"t": 0.0}
            code = wa_win_agent.install_windows_adapter(
                host,
                scheduler=FakeScheduler(),
                end_task_fn=lambda _n: None,
                publish_fn=publish_stub,
                local_app_data=local_app_data,
                clock=lambda: now["t"],
                sleep=lambda dt: now.__setitem__("t", now["t"] + dt),
            )
            self.assertEqual(code, wa_ops.EXIT_FAILED)
            self.assertIn("not confirmed running", err.getvalue().lower())

            host2, _o2, err2 = make_host(root / "home", root / "adapter")
            sched2 = FakeScheduler(
                fail_start=agent_scheduler.SchedulerError("start timeout")
            )
            code2 = wa_win_agent.install_windows_adapter(
                host2,
                scheduler=sched2,
                end_task_fn=lambda _n: None,
                publish_fn=publish_stub,
                wait_ready=lambda: True,
                local_app_data=local_app_data,
            )
            self.assertEqual(code2, wa_ops.EXIT_FAILED)
            self.assertIn("start timeout", err2.getvalue())

    def test_install_handles_preflight_and_publish_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local_app_data = root / "localappdata"
            sched = FakeScheduler()

            host_env, _o, err_env = make_host(root / "home", root / "adapter")
            with mock.patch.dict(os.environ, {}, clear=True):
                self.assertEqual(
                    wa_win_agent.install_windows_adapter(
                        host_env, scheduler=sched, end_task_fn=lambda _n: None
                    ),
                    wa_ops.EXIT_REFUSED,
                )
            self.assertIn("LOCALAPPDATA", err_env.getvalue())

            bad_cfg = root / "bad.json"
            bad_cfg.write_text("{broken", encoding="utf-8", newline="\n")
            host, _o, _e = make_host(root / "home", root / "adapter")
            self.assertEqual(
                wa_win_agent.install_windows_adapter(
                    host,
                    config_arg=str(bad_cfg),
                    scheduler=sched,
                    end_task_fn=lambda _n: None,
                    local_app_data=local_app_data,
                ),
                wa_ops.EXIT_REFUSED,
            )
            host_rel, _o_rel, err_rel = make_host(root / "home", root / "adapter")
            self.assertEqual(
                wa_win_agent.install_windows_adapter(
                    host_rel,
                    scheduler=sched,
                    end_task_fn=lambda _n: None,
                    publish_fn=publish_stub,
                    local_app_data=Path("relative_dir"),
                ),
                wa_ops.EXIT_REFUSED,
            )
            self.assertIn("absolute", err_rel.getvalue())

            with mock.patch(
                "agent_scheduler.JobSpec",
                side_effect=ValueError("invalid job configuration"),
            ):
                self.assertEqual(
                    wa_win_agent.install_windows_adapter(
                        host,
                        scheduler=sched,
                        end_task_fn=lambda _n: None,
                        publish_fn=publish_stub,
                        local_app_data=local_app_data,
                    ),
                    wa_ops.EXIT_REFUSED,
                )

            with mock.patch(
                "wa_win_agent._default_scheduler_and_stopper",
                side_effect=schtasks_agent.SchtasksError("no schtasks"),
            ):
                self.assertEqual(
                    wa_win_agent.install_windows_adapter(
                        host, local_app_data=local_app_data
                    ),
                    wa_ops.EXIT_REFUSED,
                )

            blocker = root / "file_not_dir"
            blocker.write_text("x\n", encoding="utf-8", newline="\n")
            self.assertEqual(
                wa_win_agent.install_windows_adapter(
                    host,
                    scheduler=sched,
                    end_task_fn=lambda _n: None,
                    local_app_data=blocker,
                ),
                wa_ops.EXIT_REFUSED,
            )

            # Missing csproj, publish exit != 0, missing exe, publish timeout
            self.assertEqual(
                wa_win_agent.install_windows_adapter(
                    host,
                    scheduler=sched,
                    end_task_fn=lambda _n: None,
                    local_app_data=local_app_data,
                ),
                wa_ops.EXIT_REFUSED,
            )
            self.assertEqual(
                wa_win_agent.install_windows_adapter(
                    host,
                    scheduler=sched,
                    end_task_fn=lambda _n: None,
                    publish_fn=lambda _s: 1,
                    local_app_data=local_app_data,
                ),
                wa_ops.EXIT_REFUSED,
            )
            self.assertEqual(
                wa_win_agent.install_windows_adapter(
                    host,
                    scheduler=sched,
                    end_task_fn=lambda _n: None,
                    publish_fn=lambda _s: 0,
                    local_app_data=local_app_data,
                ),
                wa_ops.EXIT_REFUSED,
            )
            adapter_err = root / "adapter_err"
            create_csproj(adapter_err)
            host_to, _o, _e = make_host(root / "home", adapter_err)

            def timeout_run(_argv: Sequence[str]) -> int:
                raise subprocess.TimeoutExpired("dotnet", 180)

            self.assertEqual(
                wa_win_agent.install_windows_adapter(
                    host_to,
                    scheduler=sched,
                    end_task_fn=lambda _n: None,
                    local_app_data=local_app_data,
                    ops=wa_ops.AdapterOps(run_command=timeout_run),
                ),
                wa_ops.EXIT_REFUSED,
            )

    def test_install_handles_task_stop_swap_and_fresh_rollback_failures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local_app_data = root / "localappdata"
            host, _o, err = make_host(root / "home", root / "adapter")

            # Rollback without prior backup removes newly swapped install_dir.
            fresh_local = root / "fresh_local"
            sched_fail = FakeScheduler(
                fail_install=agent_scheduler.SchedulerError("boom")
            )
            self.assertEqual(
                wa_win_agent.install_windows_adapter(
                    host,
                    scheduler=sched_fail,
                    end_task_fn=lambda _n: None,
                    publish_fn=publish_stub,
                    local_app_data=fresh_local,
                ),
                wa_ops.EXIT_REFUSED,
            )
            self.assertFalse((fresh_local / "listensmith" / "windows_adapter").exists())

            # Rollback restarts a previously running task.
            sched_running = FakeScheduler(
                initial=agent_scheduler.JobReading(
                    agent_scheduler.JobState.INSTALLED, True, ""
                ),
                fail_install=agent_scheduler.SchedulerError("schtasks create failed"),
            )
            self.assertEqual(
                wa_win_agent.install_windows_adapter(
                    host,
                    scheduler=sched_running,
                    end_task_fn=lambda _n: None,
                    publish_fn=publish_stub,
                    wait_ready=lambda: True,
                    local_app_data=local_app_data,
                ),
                wa_ops.EXIT_REFUSED,
            )
            self.assertIn(
                ("set_enabled", (wa_win_agent.ADAPTER_TASK_NAME, True)),
                sched_running.events,
            )
            self.assertIn(
                ("start", wa_win_agent.ADAPTER_TASK_NAME), sched_running.events
            )

            sched_u = FakeScheduler(
                initial=agent_scheduler.JobReading(
                    agent_scheduler.JobState.UNKNOWN, None, "err"
                )
            )
            self.assertEqual(
                wa_win_agent.install_windows_adapter(
                    host,
                    scheduler=sched_u,
                    end_task_fn=lambda _n: None,
                    publish_fn=publish_stub,
                    local_app_data=local_app_data,
                ),
                wa_ops.EXIT_REFUSED,
            )

            sched_df = FakeScheduler(
                initial=agent_scheduler.JobReading(
                    agent_scheduler.JobState.INSTALLED, False, ""
                ),
                fail_disable=agent_scheduler.SchedulerError("disable denied"),
                fail_reenable=agent_scheduler.SchedulerError("reenable denied"),
            )
            self.assertEqual(
                wa_win_agent.install_windows_adapter(
                    host,
                    scheduler=sched_df,
                    end_task_fn=lambda _n: None,
                    publish_fn=publish_stub,
                    local_app_data=local_app_data,
                ),
                wa_ops.EXIT_REFUSED,
            )
            self.assertIn("WARNING:", err.getvalue())

            sched_uad = FakeScheduler(
                initial=agent_scheduler.JobReading(
                    agent_scheduler.JobState.INSTALLED, False, ""
                ),
                read_after_disable=agent_scheduler.JobReading(
                    agent_scheduler.JobState.UNKNOWN, None, "lost"
                ),
            )
            self.assertEqual(
                wa_win_agent.install_windows_adapter(
                    host,
                    scheduler=sched_uad,
                    end_task_fn=lambda _n: None,
                    publish_fn=publish_stub,
                    local_app_data=local_app_data,
                ),
                wa_ops.EXIT_REFUSED,
            )

            sched_run = FakeScheduler(
                initial=agent_scheduler.JobReading(
                    agent_scheduler.JobState.DISABLED, True, ""
                )
            )
            self.assertEqual(
                wa_win_agent.install_windows_adapter(
                    host,
                    scheduler=sched_run,
                    end_task_fn=mock.Mock(
                        side_effect=schtasks_agent.SchtasksError("stop denied")
                    ),
                    publish_fn=publish_stub,
                    local_app_data=local_app_data,
                ),
                wa_ops.EXIT_REFUSED,
            )

            with mock.patch(
                "wa_swap.refuse_linked_paths", side_effect=[None, "link appeared"]
            ):
                self.assertEqual(
                    wa_win_agent.install_windows_adapter(
                        host,
                        scheduler=FakeScheduler(),
                        end_task_fn=lambda _n: None,
                        publish_fn=publish_stub,
                        local_app_data=local_app_data,
                    ),
                    wa_ops.EXIT_REFUSED,
                )
            with mock.patch("wa_swap.swap_in", side_effect=OSError("swap locked")):
                self.assertEqual(
                    wa_win_agent.install_windows_adapter(
                        host,
                        scheduler=FakeScheduler(),
                        end_task_fn=lambda _n: None,
                        publish_fn=publish_stub,
                        local_app_data=local_app_data,
                    ),
                    wa_ops.EXIT_REFUSED,
                )

    def test_uninstall_error_branches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            host, _o, _e = make_host(root / "home", root / "adapter")
            with mock.patch(
                "wa_win_agent._default_scheduler_and_stopper",
                return_value=(FakeScheduler(), lambda _n: None),
            ):
                self.assertEqual(
                    wa_win_agent.uninstall_windows_adapter(host), wa_ops.EXIT_OK
                )
            with mock.patch(
                "wa_win_agent._default_scheduler_and_stopper",
                side_effect=schtasks_agent.SchtasksError("no schtasks"),
            ):
                self.assertEqual(
                    wa_win_agent.uninstall_windows_adapter(host), wa_ops.EXIT_REFUSED
                )
            sched_u = FakeScheduler(
                initial=agent_scheduler.JobReading(
                    agent_scheduler.JobState.UNKNOWN, None, "timeout"
                )
            )
            self.assertEqual(
                wa_win_agent.uninstall_windows_adapter(
                    host, scheduler=sched_u, end_task_fn=lambda _n: None
                ),
                wa_ops.EXIT_REFUSED,
            )
            sched_run = FakeScheduler(
                initial=agent_scheduler.JobReading(
                    agent_scheduler.JobState.INSTALLED, True, ""
                )
            )
            self.assertEqual(
                wa_win_agent.uninstall_windows_adapter(
                    host,
                    scheduler=sched_run,
                    end_task_fn=mock.Mock(
                        side_effect=schtasks_agent.SchtasksError("end fail")
                    ),
                ),
                wa_ops.EXIT_REFUSED,
            )
            sched_del = FakeScheduler(
                fail_uninstall=agent_scheduler.SchedulerError("del fail")
            )
            self.assertEqual(
                wa_win_agent.uninstall_windows_adapter(
                    host, scheduler=sched_del, end_task_fn=lambda _n: None
                ),
                wa_ops.EXIT_REFUSED,
            )


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
