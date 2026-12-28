r"""Windows Task Scheduler install, uninstall, and task-state reading for the relay.

Registers the relay under `\\LocalAgents\\local.listensmith.relay` through
`agent_scheduler` (`keep_running=True, at_login=True, schedule=None`), running
`pythonw.exe <listensmith.py> relay serve` windowless. `install_windows_relay` verifies the
store token first, registers and starts the task, and polls loopback `GET /now` until the
relay answers (exit 0) or the readiness deadline expires (exit 1). `uninstall_windows_relay`
removes the task while leaving `relay.toml` intact. `read_windows_task_state` maps the
scheduler's `JobReading` into a single status string (`running`, `ready`, `disabled`,
`absent`, or `unknown`) for `rl_status`.

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable
from typing import Final

import rl_config
import rl_libs  # noqa: F401 - puts agent_scheduler, schtasks_agent, and store libs on sys.path
from rl_host import Host

import agent_scheduler
import contract
import schtasks_agent
import store_report
import store_token
from bounded_run import run_bounded

#: Task Scheduler job name under `\LocalAgents\`.
RELAY_TASK_NAME: Final = "local.listensmith.relay"
#: Human-readable description recorded in the Task Scheduler XML.
RELAY_TASK_DESCRIPTION: Final = "Listensmith now-playing relay"
#: Exit codes for Windows install and uninstall.
EXIT_OK: Final = 0
EXIT_NOT_READY: Final = 1
EXIT_CANNOT: Final = 2
#: Readiness polling bounds after starting the task.
INSTALL_READY_TIMEOUT_S: Final = 15.0
INSTALL_READY_POLL_S: Final = 0.25
INSTALL_PROBE_TIMEOUT_S: Final = 2.0


def _say(host: Host, line: str) -> None:
    """Write one status line to `host.out`."""
    print(line, file=host.out)


def _complain(host: Host, line: str) -> None:
    """Write one `ERROR:` line to `host.err` with `host.home` redacted."""
    print(f"ERROR: {store_report.redact_home(line, host.home)}", file=host.err)


def _default_scheduler(
    host: Host,
) -> agent_scheduler.Scheduler:  # pragma: no cover - real host seam
    """Build the real Windows Task Scheduler backend for `host`."""
    return agent_scheduler.select_scheduler(
        "win32",
        home=host.home,
        environ=os.environ,
        run=lambda argv, timeout: run_bounded(argv, timeout=timeout, hide_window=True),
        clock=time.monotonic,
        sleep=time.sleep,
    )


def _default_end_task(job_name: str) -> None:  # pragma: no cover - real host seam
    """Stop a running Windows Task Scheduler job via ``schtasks /End``."""
    ctl = schtasks_agent.real_schtasks(os.environ)
    schtasks_agent.end_task(ctl, task_name=agent_scheduler.task_path(job_name))


def _default_probe(port: int) -> bool:
    """True when loopback `GET /now` on `port` answers as the relay."""
    import rl_status  # lazy import avoids a cycle with rl_status -> rl_win_agent

    return rl_status.probe(port, INSTALL_PROBE_TIMEOUT_S) is rl_status.Answer.RELAY


def _poll_ready(
    host: Host,
    port: int,
    check: Callable[[int], bool],
) -> bool:
    """Poll `check(port)` until it returns True or `INSTALL_READY_TIMEOUT_S` expires."""
    clock = host.launchctl.clock
    sleep = host.launchctl.sleep
    deadline = clock() + INSTALL_READY_TIMEOUT_S
    while True:
        if check(port):
            return True
        if clock() >= deadline:
            return False
        sleep(INSTALL_READY_POLL_S)


def install_windows_relay(
    host: Host,
    *,
    scheduler: agent_scheduler.Scheduler | None = None,
    probe: Callable[[int], bool] | None = None,
    python_exe: str | None = None,
) -> int:
    """Register and start `local.listensmith.relay` on Windows, then confirm `/now`.

    Returns `0` when registered and answering on loopback, `1` when registered and started
    but `/now` did not answer before the deadline, and `2` when prerequisites or registration
    fail.
    """
    try:
        store_token.read_token(store_token.token_path(host.home), uid=host.uid)
    except store_token.TokenError as error:
        _complain(
            host,
            f"store token missing or unreadable ({error}); "
            f"run '{contract.DISPATCHER_COMMAND} store install' first",
        )
        return EXIT_CANNOT

    try:
        loaded = rl_config.load_config(host.home, host.run)
    except rl_config.RelayConfigError as error:
        _complain(host, str(error))
        return EXIT_CANNOT
    config = rl_config.default_serve_config() if loaded is None else loaded

    exe = sys.executable if python_exe is None else python_exe
    try:
        program = schtasks_agent.pythonw_beside(exe)
    except (ValueError, schtasks_agent.SchtasksError) as error:
        _complain(host, str(error))
        return EXIT_CANNOT

    dispatcher = host.script.parent.parent / "listensmith.py"
    job = agent_scheduler.JobSpec(
        name=RELAY_TASK_NAME,
        program=program,
        arguments=(str(dispatcher), "relay", "serve"),
        description=RELAY_TASK_DESCRIPTION,
        schedule=None,
        at_login=True,
        keep_running=True,
    )

    sched = _default_scheduler(host) if scheduler is None else scheduler
    try:
        sched.install(job)
        sched.start(RELAY_TASK_NAME)
    except (agent_scheduler.SchedulerError, ValueError, OSError) as error:
        _complain(host, f"failed to register or start {RELAY_TASK_NAME}: {error}")
        return EXIT_CANNOT

    check = _default_probe if probe is None else probe
    if _poll_ready(host, config.port, check):
        _say(host, f"installed: {RELAY_TASK_NAME}")
        _say(host, f"page: http://{rl_config.LOOPBACK_BIND}:{config.port}/")
        return EXIT_OK

    _say(host, f"installed: {RELAY_TASK_NAME}")
    _complain(
        host,
        f"task {RELAY_TASK_NAME} is registered, but the relay did not answer on "
        f"{rl_config.LOOPBACK_BIND}:{config.port} in time",
    )
    return EXIT_NOT_READY


def uninstall_windows_relay(
    host: Host,
    *,
    scheduler: agent_scheduler.Scheduler | None = None,
    end_task_fn: Callable[[str], None] | None = None,
) -> int:
    """Stop and remove `local.listensmith.relay` while keeping `relay.toml`."""
    sched = _default_scheduler(host) if scheduler is None else scheduler
    stop_task = _default_end_task if end_task_fn is None else end_task_fn
    reading = sched.read(RELAY_TASK_NAME)
    if reading.state is agent_scheduler.JobState.UNKNOWN:
        why = reading.why or "unknown state"
        _complain(host, f"cannot read current {sched.label}: {why}")
        return EXIT_CANNOT
    if reading.running is True:
        try:
            stop_task(RELAY_TASK_NAME)
        except (schtasks_agent.SchtasksError, OSError) as error:
            _complain(host, f"could not stop task {RELAY_TASK_NAME}: {error}")
            return EXIT_CANNOT
    try:
        sched.uninstall(RELAY_TASK_NAME)
    except agent_scheduler.SchedulerError as error:
        _complain(host, f"failed to uninstall {RELAY_TASK_NAME}: {error}")
        return EXIT_CANNOT
    _say(host, f"uninstalled: {RELAY_TASK_NAME}; config kept")
    return EXIT_OK


def read_windows_task_state(
    host: Host,
    *,
    scheduler: agent_scheduler.Scheduler | None = None,
) -> str:
    """Return `running`, `ready`, `disabled`, `absent`, or `unknown` for the relay task."""
    sched = _default_scheduler(host) if scheduler is None else scheduler
    reading = sched.read(RELAY_TASK_NAME)
    if reading.state is agent_scheduler.JobState.DISABLED:
        return "disabled"
    if reading.state is agent_scheduler.JobState.ABSENT:
        return "absent"
    if reading.state is agent_scheduler.JobState.INSTALLED:
        return "running" if reading.running else "ready"
    return "unknown"
