r"""Windows Task Scheduler install, uninstall, and task-state reader for ``windows_adapter``.

Publishes ``WindowsAdapter.Host.csproj`` with ``-p:OutputType=WinExe`` into
``%LOCALAPPDATA%\listensmith\windows_adapter.staging``, refuses symlinks or reparse
points before any write, stops any running ``local.listensmith.windows-adapter`` task,
swaps the staged folder into ``%LOCALAPPDATA%\listensmith\windows_adapter`` (with
``.prev`` backup rollback and prior-task re-enable on failure), registers a
``keep_running=True, at_login=True`` Task Scheduler job, starts it, and polls
``<data_dir>/state/status.json`` until the adapter reports ``running == true`` with a
live PID.

Entry point assumptions: imported by ``windows_adapter.py`` after ``store_libs`` puts
``atomic_write``, ``agent_scheduler``, ``schtasks_agent``, and ``bounded_run`` on
``sys.path``.
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Final, TextIO

import agent_scheduler
import atomic_write
import schtasks_agent
import wa_ops
import wa_swap

#: Task Scheduler job name registered under ``\LocalAgents\``.
ADAPTER_TASK_NAME: Final = "local.listensmith.windows-adapter"
#: Relative folder names under ``%LOCALAPPDATA%`` for staged install and swap.
INSTALL_PARENT_NAME: Final = "listensmith"
INSTALL_DIR_NAME: Final = "windows_adapter"
STAGING_DIR_NAME: Final = "windows_adapter.staging"
BACKUP_DIR_NAME: Final = "windows_adapter.prev"
#: Relative path to the C# host project file under ``adapter_dir``.
HOST_CSPROJ_REL: Final = Path("app") / "Host" / "WindowsAdapter.Host.csproj"
#: Readiness polling bounds after starting the registered task.
READY_DEADLINE_S: Final = 15.0
READY_WAITS_S: Final = (0.25, 0.5, 1.0, 2.0)
#: Exception tuple caught on scheduler calls.
_SCHEDULER_FAILURES: Final = (agent_scheduler.SchedulerError, ValueError, OSError)


def _default_scheduler_and_stopper(
    home: Path, environ: Mapping[str, str] | None = None
) -> tuple[
    agent_scheduler.Scheduler, Callable[[str], None]
]:  # pragma: no cover - real host seam
    """Build the real Windows Task Scheduler backend and task stopper."""
    env = os.environ if environ is None else environ
    ctl = schtasks_agent.real_schtasks(env)
    sched = agent_scheduler.select_scheduler(
        "win32",
        home=home,
        environ=env,
        run=ctl.run,
        clock=ctl.clock,
        sleep=ctl.sleep,
    )

    def _stop(job_name: str) -> None:
        schtasks_agent.end_task(ctl, task_name=agent_scheduler.task_path(job_name))

    return sched, _stop


def _resolve_local_app_data(
    local_app_data: Path | None, environ: Mapping[str, str] | None
) -> Path | None:
    """Resolve ``%LOCALAPPDATA%`` from the override or ``environ``."""
    if local_app_data is not None:
        return local_app_data
    env = os.environ if environ is None else environ
    raw = env.get("LOCALAPPDATA", "").strip()
    return Path(raw) if raw else None


def publish_argv(adapter_dir: Path, staging_dir: Path) -> list[str]:
    """Return the ``dotnet publish`` argv for windowless ``WinExe`` staging."""
    return [
        "dotnet",
        "publish",
        str(adapter_dir / HOST_CSPROJ_REL),
        "-c",
        "Release",
        "-r",
        "win-x64",
        "--no-self-contained",
        "-p:RestoreLockedMode=true",
        "-p:OutputType=WinExe",
        "-o",
        str(staging_dir),
    ]


def _run_publish(
    host: wa_ops.AdapterHost,
    staging_dir: Path,
    *,
    publish_fn: Callable[[Path], int] | None,
    ops: wa_ops.AdapterOps,
) -> str | None:
    """Publish ``WindowsAdapter.Host.exe`` into ``staging_dir``; return error or None."""
    if publish_fn is not None:
        code = publish_fn(staging_dir)
    else:
        csproj = host.adapter_dir / HOST_CSPROJ_REL
        if not csproj.is_file():
            return f"host project not found: {csproj}"
        try:
            code = ops.run_command(publish_argv(host.adapter_dir, staging_dir))
        except (OSError, subprocess.SubprocessError) as error:
            return f"dotnet publish failed: {error}"
    if code != 0:
        return f"dotnet publish failed with exit code {code}"
    if not (staging_dir / wa_ops.HOST_EXE_NAME).is_file():
        return (
            f"dotnet publish did not produce expected executable {wa_ops.HOST_EXE_NAME}"
        )
    return None


def _unreadable_state(
    scheduler: agent_scheduler.Scheduler, reading: agent_scheduler.JobReading
) -> str | None:
    """Return an error string if ``reading`` is UNKNOWN, else None."""
    if reading.state is not agent_scheduler.JobState.UNKNOWN:
        return None
    return f"cannot read current {scheduler.label}: {reading.why or 'unknown state'}"


def _stop_old_task(
    scheduler: agent_scheduler.Scheduler,
    stop_task: Callable[[str], None],
    reading: agent_scheduler.JobReading,
    *,
    was_on: bool,
) -> str | None:
    """Disable any enabled task and stop a running copy before swapping binaries."""
    if was_on:
        try:
            scheduler.set_enabled(ADAPTER_TASK_NAME, False)
        except _SCHEDULER_FAILURES as error:
            return f"could not disable existing task: {error}"
        reading = scheduler.read(ADAPTER_TASK_NAME)
        failure = _unreadable_state(scheduler, reading)
        if failure is not None:
            return failure
    if reading.running is True:
        try:
            stop_task(ADAPTER_TASK_NAME)
        except (schtasks_agent.SchtasksError, OSError) as error:
            return f"could not stop running task: {error}"
    return None


def _switch_back_on(
    scheduler: agent_scheduler.Scheduler, err: TextIO, *, was_running: bool = False
) -> None:
    """Re-enable (and restart if previously running) a task after a failed install."""
    try:
        scheduler.set_enabled(ADAPTER_TASK_NAME, True)
        if was_running:
            scheduler.start(ADAPTER_TASK_NAME)
    except _SCHEDULER_FAILURES as error:
        print(
            f"WARNING: could not restore {scheduler.label} "
            f"{ADAPTER_TASK_NAME}: {error}",
            file=err,
        )


def _swap_and_register(
    host: wa_ops.AdapterHost,
    *,
    scheduler: agent_scheduler.Scheduler,
    job: agent_scheduler.JobSpec,
    staging_dir: Path,
    install_dir: Path,
    backup_dir: Path,
    guarded_paths: Sequence[Path],
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> str | None:
    """Atomically swap ``staging_dir`` into ``install_dir`` and register ``job``."""
    link_err = wa_swap.refuse_linked_paths(guarded_paths)
    if link_err is not None:
        return link_err
    try:
        has_backup = wa_swap.swap_in(
            staging_dir, install_dir, backup_dir, host.err, clock=clock, sleep=sleep
        )
    except OSError as error:
        return f"could not swap staged adapter into place: {error}"

    try:
        scheduler.install(job)
    except _SCHEDULER_FAILURES as error:
        if has_backup:
            wa_swap.restore_backup(backup_dir, install_dir, host.err)
        else:
            try:
                wa_swap.rmtree_no_junctions(install_dir)
            except OSError as cleanup_error:
                print(
                    f"WARNING: could not remove failed install folder "
                    f"{install_dir}: {cleanup_error}",
                    file=host.err,
                )
        return str(error)

    if has_backup:
        wa_swap.cleanup_backup(backup_dir, host.err, clock=clock, sleep=sleep)
    return None


def _is_status_ready(
    status_file: Path, ops: wa_ops.AdapterOps, *, start_floor: float
) -> bool:
    """Return True when ``status_file`` reports a fresh run with a live PID."""
    try:
        raw_bytes = atomic_write.read_bytes_nofollow(
            status_file, max_bytes=wa_ops.MAX_STATUS_BYTES
        ).data
        loaded = json.loads(raw_bytes.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        return False
    if not isinstance(loaded, dict):
        return False
    raw_pid = loaded.get("pid")
    if not wa_ops.is_valid_pid(raw_pid):
        return False
    raw_started = loaded.get("started_at")
    if (
        isinstance(raw_started, bool)
        or not isinstance(raw_started, (int, float))
        or not math.isfinite(raw_started)
        or not (raw_started >= start_floor)
    ):
        return False
    return bool(loaded.get("running", False)) and ops.is_pid_alive(raw_pid)


def _poll_status_ready(
    data_dir: Path,
    *,
    ops: wa_ops.AdapterOps,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
    start_floor: float,
) -> bool:
    """Poll ``<data_dir>/state/status.json`` until running with a live PID or timeout."""
    status_file = data_dir / "state" / "status.json"
    deadline = clock() + READY_DEADLINE_S
    step = 0
    while True:
        if _is_status_ready(status_file, ops, start_floor=start_floor):
            return True
        if clock() >= deadline:
            return False
        wait_s = READY_WAITS_S[min(step, len(READY_WAITS_S) - 1)]
        step += 1
        sleep(wait_s)


def _error(host: wa_ops.AdapterHost, message: object, code: int) -> int:
    """Write one ERROR line to ``host.err`` and return ``code``."""
    print(f"ERROR: {message}", file=host.err)
    return code


def _resolve_scheduler(
    host: wa_ops.AdapterHost,
    scheduler: agent_scheduler.Scheduler | None,
    end_task_fn: Callable[[str], None] | None,
    environ: Mapping[str, str] | None,
) -> tuple[agent_scheduler.Scheduler, Callable[[str], None]] | None:
    """Return ``(scheduler, end_task_fn)``, or None after writing an error."""
    if scheduler is not None and end_task_fn is not None:
        return scheduler, end_task_fn
    try:
        default_sched, default_stop = _default_scheduler_and_stopper(host.home, environ)
    except (agent_scheduler.SchedulerError, schtasks_agent.SchtasksError) as error:
        _error(host, error, wa_ops.EXIT_REFUSED)
        return None
    return (
        default_sched if scheduler is None else scheduler,
        default_stop if end_task_fn is None else end_task_fn,
    )


def install_windows_adapter(
    host: wa_ops.AdapterHost,
    *,
    config_arg: str | None = None,
    scheduler: agent_scheduler.Scheduler | None = None,
    end_task_fn: Callable[[str], None] | None = None,
    publish_fn: Callable[[Path], int] | None = None,
    wait_ready: Callable[[], bool] | None = None,
    local_app_data: Path | None = None,
    ops: wa_ops.AdapterOps = wa_ops.DEFAULT_OPS,
    clock: Callable[[], float] = time.monotonic,
    wall_clock: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
    environ: Mapping[str, str] | None = None,
) -> int:
    """Publish, swap, register, start, and verify ``local.listensmith.windows-adapter``.

    Returns ``0`` when installed and confirmed running, ``1`` when installed but not
    confirmed running in time, and ``2`` on refusal, publish, swap, or scheduler error.
    """
    resolved_local = _resolve_local_app_data(local_app_data, environ)
    if resolved_local is None:
        return _error(host, "LOCALAPPDATA is not set", wa_ops.EXIT_REFUSED)
    if not resolved_local.is_absolute():
        return _error(
            host,
            f"LOCALAPPDATA must be absolute: {resolved_local}",
            wa_ops.EXIT_REFUSED,
        )

    parent_dir = resolved_local / INSTALL_PARENT_NAME
    install_dir = parent_dir / INSTALL_DIR_NAME
    staging_dir = parent_dir / STAGING_DIR_NAME
    backup_dir = parent_dir / BACKUP_DIR_NAME
    guarded_paths = (resolved_local, parent_dir, install_dir, staging_dir, backup_dir)

    link_err = wa_swap.refuse_linked_paths(guarded_paths)
    if link_err is not None:
        return _error(host, link_err, wa_ops.EXIT_REFUSED)

    config_path = wa_ops.resolve_config_path(config_arg, host.home).absolute()
    try:
        data_dir = wa_ops.resolve_data_dir(config_path, host.home)
    except wa_ops.ConfigError as error:
        return _error(
            host, f"configuration is unreadable: {error}", wa_ops.EXIT_REFUSED
        )

    custom_config = (
        config_arg is not None and config_arg != wa_ops.DEFAULT_CONFIG_DISPLAY
    )
    installed_exe = install_dir / wa_ops.HOST_EXE_NAME
    try:
        job = agent_scheduler.JobSpec(
            name=ADAPTER_TASK_NAME,
            program=str(installed_exe),
            arguments=("--config", str(config_path)) if custom_config else (),
            description="Listensmith Windows SMTC adapter",
            schedule=None,
            at_login=True,
            keep_running=True,
        )
    except ValueError as error:
        return _error(host, error, wa_ops.EXIT_REFUSED)

    resolved = _resolve_scheduler(host, scheduler, end_task_fn, environ)
    if resolved is None:
        return wa_ops.EXIT_REFUSED
    active_sched, stop_task = resolved

    try:
        parent_dir.mkdir(parents=True, exist_ok=True)
        if os.path.lexists(staging_dir):
            wa_swap.rmtree_no_junctions(staging_dir)
        staging_dir.mkdir()
    except OSError as error:
        return _error(
            host, f"could not prepare staging folder: {error}", wa_ops.EXIT_REFUSED
        )

    try:
        publish_err = _run_publish(host, staging_dir, publish_fn=publish_fn, ops=ops)
        if publish_err is not None:
            return _error(host, publish_err, wa_ops.EXIT_REFUSED)

        reading = active_sched.read(ADAPTER_TASK_NAME)
        failure = _unreadable_state(active_sched, reading)
        if failure is not None:
            return _error(host, failure, wa_ops.EXIT_REFUSED)

        was_on = reading.state is agent_scheduler.JobState.INSTALLED
        was_running = reading.running is True
        replaced = False
        try:
            failure = _stop_old_task(active_sched, stop_task, reading, was_on=was_on)
            if failure is None:
                failure = _swap_and_register(
                    host,
                    scheduler=active_sched,
                    job=job,
                    staging_dir=staging_dir,
                    install_dir=install_dir,
                    backup_dir=backup_dir,
                    guarded_paths=guarded_paths,
                    clock=clock,
                    sleep=sleep,
                )
            replaced = failure is None
        finally:
            if was_on and not replaced:
                _switch_back_on(active_sched, host.err, was_running=was_running)
    finally:
        if os.path.lexists(staging_dir):
            try:
                wa_swap.rmtree_no_junctions(staging_dir)
            except OSError:  # pragma: no cover - best-effort staging cleanup
                pass

    if failure is not None:
        return _error(host, failure, wa_ops.EXIT_REFUSED)

    start_floor = math.floor(wall_clock())
    try:
        active_sched.start(ADAPTER_TASK_NAME)
    except agent_scheduler.SchedulerError as error:
        return _error(
            host,
            f"listensmith windows: installed; failed to start ({error})",
            wa_ops.EXIT_FAILED,
        )

    ready = (
        wait_ready()
        if wait_ready is not None
        else _poll_status_ready(
            data_dir, ops=ops, clock=clock, sleep=sleep, start_floor=start_floor
        )
    )
    if not ready:
        msg = "listensmith windows: installed; not confirmed running in status.json"
        return _error(host, msg, wa_ops.EXIT_FAILED)

    print(f"installed and running {ADAPTER_TASK_NAME} ({installed_exe})", file=host.out)
    return wa_ops.EXIT_OK


def uninstall_windows_adapter(
    host: wa_ops.AdapterHost,
    *,
    scheduler: agent_scheduler.Scheduler | None = None,
    end_task_fn: Callable[[str], None] | None = None,
    environ: Mapping[str, str] | None = None,
) -> int:
    """Stop and remove ``local.listensmith.windows-adapter``, keeping files intact."""
    resolved = _resolve_scheduler(host, scheduler, end_task_fn, environ)
    if resolved is None:
        return wa_ops.EXIT_REFUSED
    active_sched, stop_task = resolved

    reading = active_sched.read(ADAPTER_TASK_NAME)
    failure = _unreadable_state(active_sched, reading)
    if failure is not None:
        return _error(host, failure, wa_ops.EXIT_REFUSED)

    if reading.running is True:
        try:
            stop_task(ADAPTER_TASK_NAME)
        except (schtasks_agent.SchtasksError, OSError) as error:
            return _error(host, f"could not stop task: {error}", wa_ops.EXIT_REFUSED)

    try:
        active_sched.uninstall(ADAPTER_TASK_NAME)
    except _SCHEDULER_FAILURES as error:
        return _error(host, error, wa_ops.EXIT_REFUSED)

    print(f"uninstalled {ADAPTER_TASK_NAME}", file=host.out)
    return wa_ops.EXIT_OK


def read_windows_task_state(
    host: wa_ops.AdapterHost,
    *,
    scheduler: agent_scheduler.Scheduler | None = None,
    environ: Mapping[str, str] | None = None,
) -> str:
    """Return ``running``, ``ready``, ``disabled``, ``absent``, or ``unknown``."""
    if scheduler is None:
        try:
            active_sched, _ = _default_scheduler_and_stopper(host.home, environ)
        except (agent_scheduler.SchedulerError, schtasks_agent.SchtasksError):
            return "unknown"
    else:
        active_sched = scheduler

    reading = active_sched.read(ADAPTER_TASK_NAME)
    if reading.state is agent_scheduler.JobState.ABSENT:
        return "absent"
    if reading.state is agent_scheduler.JobState.DISABLED:
        return "disabled"
    if reading.state is agent_scheduler.JobState.INSTALLED:
        return "running" if reading.running is True else "ready"
    return "unknown"
