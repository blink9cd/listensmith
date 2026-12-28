r"""Windows Task Scheduler install, uninstall, and status for the listen store.

Registers `local.listensmith.store` under `\LocalAgents\` through
`agent_scheduler` (`keep_running=True`, `at_login=True`, `schedule=None`),
running `pythonw.exe <listensmith.py> store serve` so the store stays up without a
console window. `install_windows_store` ensures `store.toml` and `token` exist,
registers, enables, and starts the task, and polls loopback `/1/validate-token` until
the server answers or the deadline expires. `uninstall_windows_store` removes the
scheduled task while keeping the database, config, and token untouched.

Entry point assumptions: imported by `store_cli` and `store_status`, with `src/` on
`sys.path`.
"""

from __future__ import annotations

import dataclasses
import os
from collections.abc import Callable
from typing import Final

import store_libs  # noqa: F401 - puts agent_scheduler, schtasks_agent, and bounded_run on sys.path
import agent_scheduler
import schtasks_agent
import store_config
import store_server
import store_token
from agent_scheduler import JobSpec, JobState, Scheduler
from bounded_run import run_bounded
from store_host import Host

#: Task Scheduler job name under `\LocalAgents\`.
STORE_TASK_NAME: Final = "local.listensmith.store"
#: Human-readable description written into the Task Scheduler XML.
STORE_TASK_DESCRIPTION: Final = "ListenSmith local listen store HTTP server"
#: Maximum wait in seconds for the newly started store to answer its loopback probe.
READY_DEADLINE_S: Final = 15.0
#: Pause in seconds between loopback readiness probes.
READY_POLL_S: Final = 0.5
#: Exit codes for Windows install and uninstall.
EXIT_OK: Final = 0
EXIT_NOT_READY: Final = 1
EXIT_CANNOT: Final = 2


def _default_scheduler(host: Host) -> Scheduler:  # pragma: no cover - real host seam
    """Build the Windows Task Scheduler backend for `host`."""
    return agent_scheduler.select_scheduler(
        "win32",
        home=host.home,
        environ=os.environ,
        run=lambda argv, timeout: run_bounded(argv, timeout=timeout, hide_window=True),
        clock=host.launchctl.clock,
        sleep=host.launchctl.sleep,
    )


def _default_end_task(job_name: str) -> None:  # pragma: no cover - real host seam
    """Stop a running Windows Task Scheduler job via ``schtasks /End``."""
    ctl = schtasks_agent.real_schtasks(os.environ)
    schtasks_agent.end_task(ctl, task_name=agent_scheduler.task_path(job_name))


def _default_probe(port: int) -> bool:
    """Return True when the store answers `/1/validate-token` on loopback `port`."""
    import store_status

    return (
        store_status.probe(port, store_status.PROBE_TIMEOUT_S)
        is store_status.Answer.STORE
    )


def _store_job_spec(host: Host, pythonw: str) -> JobSpec:
    """Build the `JobSpec` for `local.listensmith.store`."""
    dispatcher = host.script.parent.parent / "listensmith.py"
    return JobSpec(
        name=STORE_TASK_NAME,
        program=pythonw,
        arguments=(str(dispatcher), "store", "serve"),
        description=STORE_TASK_DESCRIPTION,
        schedule=None,
        at_login=True,
        keep_running=True,
        working_directory=str(dispatcher.parent),
    )


def _prepare_install_config(host: Host, port: int | None) -> store_config.StoreConfig:
    """Load, validate, and persist `store.toml` when absent or when `port` overrides it."""
    config = store_config.load_config(host.home, host.run, with_relay=port is None)
    if port is not None:
        config = dataclasses.replace(config, port=port)
        store_config.check_config(
            config,
            host.run,
            source="install",
            relay_port=store_config.relay_port(host.home),
        )
    if port is not None or not store_config.config_path(host.home).exists():
        store_config.write_config(host.home, config)
    return config


def install_windows_store(
    host: Host,
    *,
    port: int | None = None,
    scheduler: Scheduler | None = None,
    probe: Callable[[int], bool] | None = None,
) -> int:
    """Install, enable, and start the Windows store task, then poll loopback readiness.

    Returns 0 when the store answers on loopback, 1 when installed but not yet answering
    within `READY_DEADLINE_S`, and 2 on refusal or scheduler error.
    """
    try:
        pythonw = schtasks_agent.pythonw_beside(host.python)
        job = _store_job_spec(host, pythonw)
        config = _prepare_install_config(host, port)
        store_token.ensure_token(store_token.token_path(host.home), uid=host.uid)
        sched = _default_scheduler(host) if scheduler is None else scheduler
        sched.install(job)
        sched.set_enabled(STORE_TASK_NAME, True)
        sched.start(STORE_TASK_NAME)
    except (
        ValueError,
        store_config.ConfigError,
        store_token.TokenError,
        schtasks_agent.SchtasksError,
        agent_scheduler.SchedulerError,
    ) as error:
        print(f"ERROR: {error}", file=host.err)
        return EXIT_CANNOT

    check_ready = _default_probe if probe is None else probe
    clock = host.launchctl.clock
    sleep = host.launchctl.sleep
    deadline = clock() + READY_DEADLINE_S
    where = f"{store_server.LOOPBACK_HOST}:{config.port}"
    while True:
        if check_ready(config.port):
            print(f"installed and running: {STORE_TASK_NAME} on {where}", file=host.out)
            return EXIT_OK
        if clock() >= deadline:
            print(
                f"installed {STORE_TASK_NAME}, but the server did not answer on {where} "
                f"within {READY_DEADLINE_S:g} s",
                file=host.err,
            )
            return EXIT_NOT_READY
        sleep(READY_POLL_S)


def uninstall_windows_store(
    host: Host,
    *,
    scheduler: Scheduler | None = None,
    end_task_fn: Callable[[str], None] | None = None,
) -> int:
    """Stop and remove `local.listensmith.store`; keep data, config, and token."""
    sched = _default_scheduler(host) if scheduler is None else scheduler
    stop_task = _default_end_task if end_task_fn is None else end_task_fn
    reading = sched.read(STORE_TASK_NAME)
    if reading.state is JobState.UNKNOWN:
        why = reading.why or "unknown state"
        print(f"ERROR: cannot read current {sched.label}: {why}", file=host.err)
        return EXIT_CANNOT
    if reading.running is True:
        try:
            stop_task(STORE_TASK_NAME)
        except (schtasks_agent.SchtasksError, OSError) as error:
            print(f"ERROR: could not stop task: {error}", file=host.err)
            return EXIT_CANNOT
    try:
        sched.uninstall(STORE_TASK_NAME)
    except agent_scheduler.SchedulerError as error:
        print(f"ERROR: {error}", file=host.err)
        return EXIT_CANNOT
    print(
        f"uninstalled {STORE_TASK_NAME}; data, config, and token kept",
        file=host.out,
    )
    return EXIT_OK


def read_windows_task_state(
    host: Host,
    *,
    scheduler: Scheduler | None = None,
) -> str:
    """Read `local.listensmith.store` from Task Scheduler as a flat status string.

    Returns one of `"running"`, `"ready"`, `"disabled"`, `"absent"`, or `"unknown"`.
    """
    sched = _default_scheduler(host) if scheduler is None else scheduler
    reading = sched.read(STORE_TASK_NAME)
    if reading.state is JobState.DISABLED:
        return "disabled"
    if reading.state is JobState.ABSENT:
        return "absent"
    if reading.state is JobState.INSTALLED:
        return "running" if reading.running else "ready"
    return "unknown"
