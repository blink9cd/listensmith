"""Install and uninstall a Windows tray: publish, replace the old copy, register, start.

Every refusal happens before any file is written or any process is stopped: `settings`
must pass the tray contract, `dotnet_exe` must be an absolute local ``.exe`` path,
`shell_project` must exist, none of `data_dir`, `settings.json`, `install_dir`, the
Start-menu ``.lnk``, or their ancestors under ``%LOCALAPPDATA%`` / ``%APPDATA%`` may be a
symlink/reparse point, and the `JobSpec` must validate cleanly.

Install stages the `dotnet publish` output (framework-dependent, ``win-x64``) in a fresh
sibling folder next to `install_dir`. A build failure leaves the running install, its
settings, its Start-menu shortcut, and its Task Scheduler registration untouched. Only
once the staged executable is in place does install switch the old task off, so its timer
cannot relaunch the old copy mid-update, read the task again and stop a running copy via
`schtasks_agent.end_task`, rename the old install aside and the staged folder in, write
`settings.json` atomically, create or update the Start-menu ``.lnk`` with
``PKEY_AppUserModel_ID = layout.job_name`` and arguments that name ``settings.json``,
delete the record a Quit left, register the `keep_running=True, at_login=True,
schedule=None` job (which switches the task on), remove the old backup, start the job, and
poll until it reads running (exit 0) or times out (exit 1). A failure before the job is
registered puts the old copy back, and switches the old task on again if it was on.

`uninstall_tray` refuses symlinked shortcuts or an unknown scheduler state before stopping
a running copy if needed, removes the Task Scheduler task and Start-menu ``.lnk``, and
keeps the tool's data folder and settings intact.

Entry point assumptions: imported with ``src/`` and the shared libraries on ``sys.path``
(arranged by ``tray_kit.py``).
"""

from __future__ import annotations

import functools
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Final, TextIO

import agent_scheduler
import atomic_write
import bounded_run
import schtasks_agent
from tk_layout import (
    LayoutError,
    TrayLayout,
    TrayPaths,
    is_absolute_local_path,
    validate_settings,
)
from tk_shortcut import (
    RemoveShortcut,
    ShortcutError,
    WriteShortcut,
    has_link_under,
    open_arguments,
    real_remove_shortcut,
    real_write_shortcut,
    shortcut_path,
)
import tk_swap
from tk_swap import (
    cleanup_backup,
    clear_closed_record,
    restore_backup,
    rmtree_no_junctions,
    swap_in,
    temp_sibling,
)
from tk_task import (
    SCHEDULER_FAILURES,
    stop_old_copy,
    switch_back_on,
    unreadable,
)

#: Default absolute path to the Windows dotnet CLI executable.
DEFAULT_DOTNET_EXE: Final = r"C:\Program Files\dotnet\dotnet.exe"
#: Bound on ``dotnet publish`` in seconds.
PUBLISH_TIMEOUT_S: Final = 180.0
#: Generated Start-menu icon filename inside ``install_dir``.
ICO_NAME: Final = "app.ico"
#: Bound on the staged executable's ``--make-ico`` invocation in seconds.
ICON_TIMEOUT_S: Final = 30.0
#: File mode for settings.json (owner-only on POSIX; NTFS ACLs apply on Windows).
SETTINGS_MODE: Final = 0o600
#: How long install polls after start for the tray process to report running.
RUNNING_DEADLINE_S: Final = 10.0
#: Escalating wait intervals between status reads while confirming running.
RUNNING_WAITS_S: Final = (0.25, 0.5, 1.0, 2.0)
#: Exit codes returned by install_tray and uninstall_tray.
EXIT_OK: Final = 0
EXIT_NOT_RUNNING: Final = 1
EXIT_ERROR: Final = 2


@dataclass(frozen=True)
class TrayHost:
    """Injected OS seams for installing, checking, and switching a Windows tray."""

    #: Resolved %LOCALAPPDATA% and %APPDATA% directories.
    local_app_data: Path
    app_data: Path
    #: Path to the C# Shell .csproj or project folder passed to ``dotnet publish``.
    shell_project: Path
    #: Scheduler backend (``select_scheduler("win32", ...)`` in production).
    scheduler: agent_scheduler.Scheduler
    #: Bounded command runner for ``dotnet publish``.
    run: agent_scheduler.RunCmd
    #: Stops a running tray task by job name (wraps ``schtasks_agent.end_task``).
    stop_task: Callable[[str], None]
    #: Monotonic clock and sleep callables in seconds.
    clock: Callable[[], float]
    sleep: Callable[[float], None]
    #: Human-readable stdout and stderr streams.
    out: TextIO
    err: TextIO
    #: Absolute path to dotnet.exe (never a bare name or .bat/.cmd wrapper).
    dotnet_exe: str = DEFAULT_DOTNET_EXE
    #: Start-menu .lnk writer and remover for AUMID registration.
    write_shortcut: WriteShortcut = real_write_shortcut
    remove_shortcut: RemoveShortcut = real_remove_shortcut


def stop_tray_task(ctl: schtasks_agent.Schtasks, job_name: str) -> None:
    """Stop a running tray task via ``schtasks_agent.end_task``."""
    schtasks_agent.end_task(ctl, task_name=agent_scheduler.task_path(job_name))


def publish_argv(host: TrayHost, layout: TrayLayout, staging: Path) -> list[str]:
    """``dotnet publish`` argv into *staging*; locked, or it rewrites the lock files."""
    return [
        host.dotnet_exe,
        "publish",
        str(host.shell_project),
        "-c",
        "Release",
        "-r",
        "win-x64",
        "--no-self-contained",
        "-p:RestoreLockedMode=true",
        f"-p:AssemblyName={Path(layout.exe_name).stem}",
        f"-p:Product={layout.display_name}",
        f"-p:AssemblyTitle={layout.display_name}",
        "-o",
        str(staging),
    ]


def _validate_dotnet_exe(dotnet_exe: str) -> None:
    """Refuse bare names, relative/UNC paths, and non-``.exe`` wrappers for dotnet."""
    if not is_absolute_local_path(dotnet_exe) or not dotnet_exe.lower().endswith(
        ".exe"
    ):
        raise LayoutError(
            f"dotnet_exe must be an absolute local .exe path: {dotnet_exe!r}"
        )


def _refuse_linked_paths(host: TrayHost, paths: TrayPaths, lnk: Path) -> None:
    """Refuse symlinks or reparse points on any target path or its ancestors."""
    for label, root, target in (
        ("settings path", host.local_app_data, paths.settings_file),
        ("data_dir", host.local_app_data, paths.data_dir),
        ("install_dir", host.local_app_data, paths.install_dir),
        ("shortcut path", host.app_data, lnk),
    ):
        if has_link_under(root, target):
            raise LayoutError(
                f"{label} or an ancestor is a symbolic link or reparse point: {target}"
            )


def _preflight(
    host: TrayHost,
    layout: TrayLayout,
    paths: TrayPaths,
    settings: Mapping[str, object],
) -> agent_scheduler.JobSpec:
    """Run every refusal check before any write or process action; return the JobSpec."""
    _validate_dotnet_exe(host.dotnet_exe)
    validate_settings(settings, expected_job=layout.job_name)
    if not host.shell_project.exists():
        raise LayoutError(f"shell project does not exist: {host.shell_project}")
    lnk = shortcut_path(host.app_data, layout.display_name)
    _refuse_linked_paths(host, paths, lnk)
    return agent_scheduler.JobSpec(
        name=layout.job_name,
        program=str(paths.executable),
        arguments=("--settings", str(paths.settings_file)),
        description=f"{layout.display_name} tray",
        schedule=None,
        at_login=True,
        keep_running=True,
        working_directory=str(paths.data_dir),
    )


def _run_staged(host: TrayHost, argv: list[str], timeout_s: float, label: str) -> None:
    """Run one bounded command during staging, raising RuntimeError on failure."""
    try:
        done = host.run(argv, timeout_s)
    except subprocess.TimeoutExpired as error:
        raise RuntimeError(f"{label} timed out after {timeout_s:g} s") from error
    except OSError as error:
        raise RuntimeError(f"{label} could not run: {error}") from error
    if done.returncode != 0:
        detail = (done.stderr or done.stdout).strip() or f"exit {done.returncode}"
        raise RuntimeError(f"{label} failed (exit {done.returncode}): {detail}")


def _publish_staged(host: TrayHost, layout: TrayLayout, staging: Path) -> None:
    """Publish the Shell into *staging* and verify the expected executable landed."""
    argv = publish_argv(host, layout, staging)
    _run_staged(host, argv, PUBLISH_TIMEOUT_S, "dotnet publish")
    if not (staging / layout.exe_name).is_file():
        raise RuntimeError(
            f"dotnet publish did not produce expected executable {layout.exe_name}"
        )


def _stage_icon(
    host: TrayHost, layout: TrayLayout, staging: Path, settings: Mapping[str, object]
) -> None:
    """Build staged ``app.ico`` via ``--make-ico`` when icon paths are configured."""
    if "icon_small" not in settings:
        return
    argv = [
        str(staging / layout.exe_name),
        "--make-ico",
        str(settings["icon_small"]),
        str(settings["icon_large"]),
        str(staging / ICO_NAME),
    ]
    _run_staged(host, argv, ICON_TIMEOUT_S, "--make-ico")


def _confirm_running(host: TrayHost, job_name: str) -> tuple[bool, str]:
    """Poll the scheduler until *job_name* reads running, or the deadline expires."""
    deadline = host.clock() + RUNNING_DEADLINE_S
    step = 0
    while True:
        reading = host.scheduler.read(job_name)
        if reading.running is True:
            return True, "running"
        if host.clock() >= deadline:
            detail = reading.why or (
                f"{reading.state.value}, running={reading.running}"
            )
            return False, detail
        wait_s = RUNNING_WAITS_S[min(step, len(RUNNING_WAITS_S) - 1)]
        step += 1
        host.sleep(wait_s)


def _error(host: TrayHost, message: object) -> int:
    """Write one ERROR line to *host.err* and return ``EXIT_ERROR``."""
    print(f"ERROR: {message}", file=host.err)
    return EXIT_ERROR


@dataclass(frozen=True)
class _Update:
    """One install's validated inputs, and the folder its new copy is staged in."""

    layout: TrayLayout
    paths: TrayPaths
    settings: Mapping[str, object]
    spec: agent_scheduler.JobSpec
    staging: Path


def _commit_cutover(host: TrayHost, update: _Update) -> str | None:
    """Write settings and shortcut, clear the closed record, register; return error or None."""
    layout, paths = update.layout, update.paths
    lnk = shortcut_path(host.app_data, layout.display_name)
    try:
        _refuse_linked_paths(host, paths, lnk)
        paths.data_dir.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(dict(update.settings), indent=2, allow_nan=False) + "\n"
        atomic_write.replace_text(paths.settings_file, payload, mode=SETTINGS_MODE)
    except (LayoutError, ValueError, OSError) as error:
        return f"could not write settings.json: {error}"

    icon_path = (
        paths.install_dir / ICO_NAME if "icon_small" in update.settings else None
    )
    try:
        _refuse_linked_paths(host, paths, lnk)
        host.write_shortcut(
            lnk_path=lnk,
            target=paths.executable,
            working_dir=paths.data_dir,
            app_id=layout.job_name,
            description=f"{layout.display_name} tray",
            arguments=open_arguments(paths.settings_file),
            icon_path=icon_path,
        )
    except (LayoutError, ShortcutError, OSError) as error:
        return f"could not write Start-menu shortcut: {error}"

    # Before registering, which switches the timer on: a start that found the record exits.
    try:
        clear_closed_record(host.local_app_data, paths)
    except (LayoutError, OSError) as error:
        return f"could not delete {paths.closed_file}: {error}"

    try:
        host.scheduler.install(update.spec)
    except SCHEDULER_FAILURES as error:
        return str(error)
    return None


def _swap_and_commit(host: TrayHost, update: _Update) -> str | None:
    """Swap the staged copy in and commit the cutover, undoing the swap on failure."""
    paths = update.paths
    lnk = shortcut_path(host.app_data, update.layout.display_name)
    try:
        _refuse_linked_paths(host, paths, lnk)
        backup = swap_in(
            update.staging,
            paths.install_dir,
            host.err,
            clock=host.clock,
            sleep=host.sleep,
        )
    except (LayoutError, OSError) as error:
        return f"could not swap staged tray into place: {error}"
    prev_settings = tk_swap.snapshot_file(paths.settings_file)
    cutover_error = _commit_cutover(host, update)
    if cutover_error is None:
        cleanup_backup(backup, host.err, clock=host.clock, sleep=host.sleep)
    else:
        tk_swap.restore_file(paths.settings_file, prev_settings, mode=SETTINGS_MODE)
        if backup is not None:
            restore_backup(backup, paths.install_dir, host.err)
    return cutover_error


def _replace_old_copy(host: TrayHost, update: _Update) -> str | None:
    """Switch the old task off, stop it, and replace it; return an error or None.

    On any failure a task that was on is switched on again, last. Success needs no switch,
    because registering the new task turns it on.
    """
    job_name = update.layout.job_name
    reading = host.scheduler.read(job_name)
    failure = unreadable(host.scheduler, reading)
    if failure is not None:
        return failure
    was_on = reading.state is agent_scheduler.JobState.INSTALLED
    replaced = False
    try:
        failure = stop_old_copy(
            host.scheduler, host.stop_task, job_name, reading, was_on=was_on
        )
        if failure is None:
            failure = _swap_and_commit(host, update)
        replaced = failure is None
        return failure
    finally:
        # Also after a failed switch-off, which may have taken effect before it failed.
        if was_on and not replaced:
            switch_back_on(host.scheduler, job_name, host.err)


def install_tray(
    host: TrayHost, layout: TrayLayout, settings: Mapping[str, object]
) -> int:
    """Publish, switch the old task off and replace its copy, register, and start."""
    paths = layout.paths(host.local_app_data)
    try:
        spec = _preflight(host, layout, paths, settings)
    except (LayoutError, OSError, ValueError) as error:
        return _error(host, error)

    try:
        paths.install_dir.parent.mkdir(parents=True, exist_ok=True)
        staging = temp_sibling(paths.install_dir, "staging")
        staging.mkdir()
    except OSError as error:
        return _error(host, f"could not create staging folder: {error}")

    try:
        try:
            _publish_staged(host, layout, staging)
            _stage_icon(host, layout, staging, settings)
        except RuntimeError as error:
            return _error(host, error)
        failure = _replace_old_copy(
            host, _Update(layout, paths, settings, spec, staging)
        )
    finally:
        if staging.exists():
            try:
                rmtree_no_junctions(staging)
            except OSError:  # pragma: no cover - best-effort staging cleanup
                pass
    if failure is not None:
        return _error(host, failure)

    try:
        host.scheduler.start(layout.job_name)
        running, detail = _confirm_running(host, layout.job_name)
    except agent_scheduler.SchedulerError as error:
        running, detail = False, str(error)
    if not running:
        print(
            f"ERROR: {layout.display_name}: installed; not confirmed running ({detail})",
            file=host.err,
        )
        return EXIT_NOT_RUNNING

    print(f"{layout.display_name}: installed and running", file=host.out)
    return EXIT_OK


def uninstall_tray(host: TrayHost, layout: TrayLayout) -> int:
    """Stop any running copy, remove the task and shortcut; keep the data folder."""
    lnk = shortcut_path(host.app_data, layout.display_name)
    try:
        if has_link_under(host.app_data, lnk):
            msg = f"shortcut or an ancestor is a symbolic link or reparse point: {lnk}"
            return _error(host, msg)
    except OSError as error:
        return _error(host, error)
    reading = host.scheduler.read(layout.job_name)
    failure = unreadable(host.scheduler, reading)
    if failure is not None:
        return _error(host, failure)
    try:
        if reading.running is True:
            host.stop_task(layout.job_name)
        host.scheduler.uninstall(layout.job_name)
        host.remove_shortcut(lnk)
    except (*SCHEDULER_FAILURES, ShortcutError, OSError) as error:
        return _error(host, error)
    print(f"{layout.display_name}: uninstalled", file=host.out)
    return EXIT_OK


def _resolve_default_dotnet(
    env: Mapping[str, str],
) -> str:  # pragma: no cover - host seam
    """Resolve dotnet.exe under ProgramFiles when available, else DEFAULT_DOTNET_EXE."""
    program_files = env.get("ProgramFiles") or env.get("PROGRAMFILES", "")
    if program_files and is_absolute_local_path(program_files):
        return str(PureWindowsPath(program_files) / "dotnet" / "dotnet.exe")
    return DEFAULT_DOTNET_EXE


def real_host(
    shell_project: Path,
    *,
    environ: Mapping[str, str] | None = None,
    home: Path | None = None,
    out: TextIO = sys.stdout,
    err: TextIO = sys.stderr,
    dotnet_exe: str | None = None,
) -> TrayHost:  # pragma: no cover - real host seam
    """Build a TrayHost wired to the real Windows host (Task Scheduler and dotnet)."""
    env = os.environ if environ is None else environ
    local_app_data_raw = env.get("LOCALAPPDATA", "")
    if not local_app_data_raw:
        raise LayoutError("LOCALAPPDATA is not set")
    app_data_raw = env.get("APPDATA", "")
    if not app_data_raw:
        raise LayoutError("APPDATA is not set")
    ctl = schtasks_agent.real_schtasks(env)
    scheduler = agent_scheduler.select_scheduler(
        "win32",
        home=Path.home() if home is None else home,
        environ=env,
        run=ctl.run,
        clock=ctl.clock,
        sleep=ctl.sleep,
    )
    resolved_dotnet = _resolve_default_dotnet(env) if dotnet_exe is None else dotnet_exe
    return TrayHost(
        local_app_data=Path(local_app_data_raw),
        app_data=Path(app_data_raw),
        shell_project=shell_project,
        scheduler=scheduler,
        run=lambda argv, timeout: bounded_run.run_bounded(
            argv, timeout=timeout, hide_window=True
        ),
        stop_task=lambda name: stop_tray_task(ctl, name),
        clock=time.monotonic,
        sleep=time.sleep,
        out=out,
        err=err,
        dotnet_exe=resolved_dotnet,
        write_shortcut=functools.partial(real_write_shortcut, environ=env),
        remove_shortcut=real_remove_shortcut,
    )
