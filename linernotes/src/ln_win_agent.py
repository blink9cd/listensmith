r"""Windows Task Scheduler install, uninstall, and status for linernotes.

Registers `local.listensmith.linernotes.watch` under `\LocalAgents\` through
`agent_scheduler` (`keep_running=True`, `at_login=True`, `schedule=None`),
running `pythonw.exe <listensmith.py> linernotes watch` without a console window, and
optionally `local.listensmith.linernotes.daily` on a daily schedule running
`linernotes bulk [--albums ...]`. `install_windows_linernotes` writes `linernotes.toml`
when `--albums` is given, registers, enables, and starts the watch task, and polls Task
Scheduler until it reports running or the deadline expires. `uninstall_windows_linernotes`
stops any running tasks and removes both scheduled tasks while keeping the cache database,
`overrides.toml`, and config intact.

Entry point assumptions: imported by `ln_cli` and `ln_status`, with `src/` on `sys.path`.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Final

import ln_agents
import ln_libs  # noqa: F401 - puts agent_scheduler, schtasks_agent, and bounded_run on sys.path
import ln_paths
from ln_host import Host

import agent_scheduler
import os_schedule_gen
import schtasks_agent
import store_config
from agent_scheduler import JobSpec, JobState, Scheduler
from bounded_run import run_bounded

#: Task Scheduler job names under `\LocalAgents\`.
WATCH_TASK_NAME: Final = "local.listensmith.linernotes.watch"
DAILY_TASK_NAME: Final = "local.listensmith.linernotes.daily"
#: Human-readable descriptions written into the Task Scheduler XML.
WATCH_TASK_DESCRIPTION: Final = "ListenSmith liner notes watch loop"
DAILY_TASK_DESCRIPTION: Final = "ListenSmith liner notes daily bulk fetch"
#: Maximum wait in seconds for the newly started watch task to report running.
READY_DEADLINE_S: Final = 15.0
#: Pause in seconds between readiness polls.
READY_POLL_S: Final = 0.5
#: Exit codes for Windows install and uninstall.
EXIT_OK: Final = 0
EXIT_NOT_READY: Final = 1
EXIT_CANNOT: Final = 2


def _query_timeout_cap(budget_s: float | None) -> float | None:
    """Per-call subprocess timeout ceiling so two schtasks queries fit within `budget_s`."""
    if budget_s is None:
        return None
    return max(1.0, min(schtasks_agent.SCHTASKS_TIMEOUT_S, budget_s / 2))


def _default_scheduler(
    host: Host, *, budget_s: float | None = None
) -> Scheduler:  # pragma: no cover - real host seam
    """Build the Windows Task Scheduler backend for `host`."""
    cap = _query_timeout_cap(budget_s)
    return agent_scheduler.select_scheduler(
        "win32",
        home=host.home,
        environ=os.environ,
        run=lambda argv, timeout: run_bounded(
            argv,
            timeout=timeout if cap is None else min(timeout, cap),
            hide_window=True,
        ),
        clock=host.launchctl.clock,
        sleep=host.launchctl.sleep,
    )


def _default_end_task(job_name: str) -> None:  # pragma: no cover - real host seam
    """Stop a running Windows Task Scheduler job via ``schtasks /End``."""
    ctl = schtasks_agent.real_schtasks(os.environ)
    schtasks_agent.end_task(ctl, task_name=agent_scheduler.task_path(job_name))


def _watch_job_spec(host: Host, pythonw: str) -> JobSpec:
    """Build the `JobSpec` for `local.listensmith.linernotes.watch`."""
    dispatcher = host.script.parent.parent / "listensmith.py"
    return JobSpec(
        name=WATCH_TASK_NAME,
        program=pythonw,
        arguments=(str(dispatcher), "linernotes", "watch"),
        description=WATCH_TASK_DESCRIPTION,
        schedule=None,
        at_login=True,
        keep_running=True,
        working_directory=str(dispatcher.parent),
    )


def _daily_job_spec(host: Host, pythonw: str, albums: Path | None) -> JobSpec:
    """Build the `JobSpec` for `local.listensmith.linernotes.daily`."""
    dispatcher = host.script.parent.parent / "listensmith.py"
    schedule = os_schedule_gen.parse_daily_time(ln_agents.DAILY_TIME)
    assert schedule is not None  # a constant in ln_agents, pinned by a test
    args: tuple[str, ...] = (str(dispatcher), "linernotes", "bulk")
    if albums is not None:
        args = (*args, "--albums", str(albums))
    return JobSpec(
        name=DAILY_TASK_NAME,
        program=pythonw,
        arguments=args,
        description=DAILY_TASK_DESCRIPTION,
        schedule=schedule,
        at_login=False,
        keep_running=False,
        working_directory=str(dispatcher.parent),
    )


def _validate_albums(host: Host, albums: Path | None, *, daily: bool) -> Path | None:
    """Resolve and validate `albums`, and require a configured folder when `daily` is set."""
    resolved = None if albums is None else ln_agents.absolute_albums(host, albums)
    if resolved is not None and not resolved.is_dir():
        raise ValueError("the albums folder does not exist")
    if daily and resolved is None and ln_paths.read_albums_dir(host.home) is None:
        raise ValueError("the daily bulk run needs an albums folder: give --albums DIR")
    return resolved


def install_windows_linernotes(
    host: Host,
    *,
    albums: Path | None = None,
    daily: bool = False,
    scheduler: Scheduler | None = None,
    end_task_fn: Callable[[str], None] | None = None,
) -> int:
    """Register, enable, and start the Windows linernotes watch task (and optional daily task).

    Returns 0 when the watch task reports running, 1 when installed and started but not
    yet reporting running within `READY_DEADLINE_S`, and 2 on refusal or scheduler error.
    """
    sched = _default_scheduler(host) if scheduler is None else scheduler
    stop_task = _default_end_task if end_task_fn is None else end_task_fn
    try:
        resolved_albums = _validate_albums(host, albums, daily=daily)
        pythonw = schtasks_agent.pythonw_beside(host.python)
        watch_spec = _watch_job_spec(host, pythonw)
        daily_spec = _daily_job_spec(host, pythonw, resolved_albums) if daily else None
        if resolved_albums is not None:
            ln_paths.write_albums_dir(host.home, resolved_albums)
        paths = ln_paths.paths_for(host.home)
        store_config.make_private_folder(paths.root)
        sched.install(watch_spec)
        sched.set_enabled(WATCH_TASK_NAME, True)
        sched.start(WATCH_TASK_NAME)
        if daily_spec is not None:
            sched.install(daily_spec)
            sched.set_enabled(DAILY_TASK_NAME, True)
        else:
            daily_reading = sched.read(DAILY_TASK_NAME)
            if daily_reading.state is JobState.UNKNOWN:
                why = daily_reading.why or "unknown state"
                print(
                    f"ERROR: cannot read current {sched.label} ({DAILY_TASK_NAME}): {why}",
                    file=host.err,
                )
                return EXIT_CANNOT
            if daily_reading.state in (JobState.INSTALLED, JobState.DISABLED):
                if daily_reading.running is True:
                    stop_task(DAILY_TASK_NAME)
                sched.uninstall(DAILY_TASK_NAME)
    except (
        ValueError,
        OSError,
        store_config.ConfigError,
        schtasks_agent.SchtasksError,
        agent_scheduler.SchedulerError,
    ) as error:
        print(f"ERROR: {error}", file=host.err)
        return EXIT_CANNOT

    clock = host.launchctl.clock
    sleep = host.launchctl.sleep
    deadline = clock() + READY_DEADLINE_S
    while True:
        reading = sched.read(WATCH_TASK_NAME)
        if reading.state is JobState.INSTALLED and reading.running is True:
            print(f"installed and running: {WATCH_TASK_NAME}", file=host.out)
            return EXIT_OK
        if clock() >= deadline:
            print(
                f"installed {WATCH_TASK_NAME}, but the task did not report running "
                f"within {READY_DEADLINE_S:g} s",
                file=host.err,
            )
            return EXIT_NOT_READY
        sleep(READY_POLL_S)


def uninstall_windows_linernotes(
    host: Host,
    *,
    scheduler: Scheduler | None = None,
    end_task_fn: Callable[[str], None] | None = None,
) -> int:
    """Stop and remove both linernotes tasks; keep cache DB, overrides, and config."""
    sched = _default_scheduler(host) if scheduler is None else scheduler
    stop_task = _default_end_task if end_task_fn is None else end_task_fn
    for task_name in (DAILY_TASK_NAME, WATCH_TASK_NAME):
        reading = sched.read(task_name)
        if reading.state is JobState.UNKNOWN:
            why = reading.why or "unknown state"
            print(
                f"ERROR: cannot read current {sched.label} ({task_name}): {why}",
                file=host.err,
            )
            return EXIT_CANNOT
        if reading.running is True:
            try:
                stop_task(task_name)
            except (schtasks_agent.SchtasksError, OSError) as error:
                print(
                    f"ERROR: could not stop task {task_name}: {error}",
                    file=host.err,
                )
                return EXIT_CANNOT
        try:
            sched.uninstall(task_name)
        except agent_scheduler.SchedulerError as error:
            print(f"ERROR: {error}", file=host.err)
            return EXIT_CANNOT
    print(
        f"uninstalled {WATCH_TASK_NAME} and {DAILY_TASK_NAME}; "
        "cache, overrides, and config kept",
        file=host.out,
    )
    return EXIT_OK


def read_windows_task_state(
    host: Host,
    *,
    scheduler: Scheduler | None = None,
    budget_s: float | None = None,
) -> str:
    """Read `local.listensmith.linernotes.watch` as a flat status string.

    Returns one of `"running"`, `"ready"`, `"disabled"`, `"absent"`, or `"unknown"`.
    When `budget_s` is provided, `_default_scheduler` clamps each subprocess timeout so
    two `schtasks /Query` calls fit within the budget.
    """
    sched = (
        _default_scheduler(host, budget_s=budget_s) if scheduler is None else scheduler
    )
    reading = sched.read(WATCH_TASK_NAME)
    if reading.state is JobState.DISABLED:
        return "disabled"
    if reading.state is JobState.ABSENT:
        return "absent"
    if reading.state is JobState.INSTALLED:
        return "running" if reading.running else "ready"
    return "unknown"
