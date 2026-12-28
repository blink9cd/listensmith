"""Service control and `windows.json` configuration helpers for ListenSmith's tray.

Executes `store`, `relay`, `windows_adapter`, and `linernotes` service operations (`install`,
`uninstall`, `start`, `stop`) via `agent_scheduler`, `schtasks_agent.end_task`, and the
`listensmith.py` dispatcher, and atomically updates `windows.json` for device metadata
and player removal.

Entry point assumptions: imported by `ls_tray_actions.py` after `tray.py` bootstraps
`src/` and shared workspace libraries.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unicodedata
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Final

import agent_scheduler
import atomic_write
import ls_tray_check
import ls_tray_config
import schtasks_agent
import wa_ops
import wa_swap

#: Service key -> Windows Task Scheduler job name.
SERVICE_TASKS: Final[Mapping[str, str]] = {
    "store": "local.listensmith.store",
    "relay": "local.listensmith.relay",
    "windows_adapter": "local.listensmith.windows-adapter",
    "linernotes": "local.listensmith.linernotes.watch",
}
#: Service key -> `listensmith.py` CLI role name.
SERVICE_ROLES: Final[Mapping[str, str]] = {
    "store": "store",
    "relay": "relay",
    "windows_adapter": "windows",
    "linernotes": "linernotes",
}
#: Allowed `service-action` operations.
VALID_OPERATIONS: Final = frozenset({"install", "uninstall", "start", "stop"})
#: Allowed `device_type` values for `windows.json`.
VALID_DEVICE_TYPES: Final = frozenset({"desktop", "laptop", "phone", "tablet", "other"})
#: Maximum trimmed length for `device` label.
MAX_DEVICE_LEN: Final = 64
#: Subprocess timeouts for service `install` and `uninstall`.
INSTALL_TIMEOUT_S: Final = 300.0
UNINSTALL_TIMEOUT_S: Final = 60.0
_CONTROL_CATEGORIES: Final = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})


class ServiceActionError(Exception):
    """Raised when a service operation or config update is refused or fails."""


def default_scheduler_and_stopper(
    home: Path, environ: Mapping[str, str] | None = None
) -> tuple[
    agent_scheduler.Scheduler, Callable[[str], None]
]:  # pragma: no cover - real Windows Task Scheduler seam
    """Build the real Windows Task Scheduler backend and `end_task` stopper."""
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


def _output_tail(completed: subprocess.CompletedProcess[str]) -> str:
    """Return a short single-line summary from stderr or stdout."""
    raw = (completed.stderr or "").strip() or (completed.stdout or "").strip()
    return ls_tray_check.sanitize_text(raw, limit=200) if raw else ""


def run_service_operation(
    service: str,
    operation: str,
    *,
    home: Path,
    interpreter: str = sys.executable,
    run: ls_tray_check.RunFn = ls_tray_check.default_run,
    scheduler: agent_scheduler.Scheduler | None = None,
    end_task_fn: Callable[[str], None] | None = None,
) -> str:
    """Run one validated service operation and return a concise outcome message."""
    if service not in SERVICE_TASKS:
        raise ServiceActionError(f"unsupported service: {service!r}")
    if operation not in VALID_OPERATIONS:
        raise ServiceActionError(f"unsupported operation: {operation!r}")

    task_name = SERVICE_TASKS[service]
    if operation in ("start", "stop"):
        if scheduler is None or end_task_fn is None:
            default_sched, default_stop = default_scheduler_and_stopper(home)
            active_sched = default_sched if scheduler is None else scheduler
            active_stop = default_stop if end_task_fn is None else end_task_fn
        else:
            active_sched = scheduler
            active_stop = end_task_fn

        if operation == "stop":
            try:
                active_sched.set_enabled(task_name, False)
            except agent_scheduler.SchedulerError as error:
                raise ServiceActionError(
                    f"could not disable {task_name}: {error}"
                ) from error
            try:
                active_stop(task_name)
            except (schtasks_agent.SchtasksError, OSError) as error:
                reading = active_sched.read(task_name)
                if reading.running is not False:
                    raise ServiceActionError(
                        f"could not stop {task_name}: {error}"
                    ) from error
            return f"Stopped {service}."

        try:
            active_sched.set_enabled(task_name, True)
            active_sched.start(task_name)
        except agent_scheduler.SchedulerError as error:
            raise ServiceActionError(f"could not start {task_name}: {error}") from error
        return f"Started {service}."

    role = SERVICE_ROLES[service]
    timeout = INSTALL_TIMEOUT_S if operation == "install" else UNINSTALL_TIMEOUT_S
    cmd = [interpreter, str(ls_tray_config.DISPATCHER_SCRIPT), role, operation]
    try:
        completed = run(cmd, timeout)
    except subprocess.TimeoutExpired as error:
        raise ServiceActionError(
            f"{service} {operation} timed out after {timeout:g}s"
        ) from error
    except OSError as error:
        raise ServiceActionError(
            f"could not run {service} {operation}: {error}"
        ) from error

    tail = _output_tail(completed)
    if completed.returncode != 0:
        detail = f": {tail}" if tail else f" (exit {completed.returncode})"
        raise ServiceActionError(f"{service} {operation} failed{detail}")
    verb = "Installed" if operation == "install" else "Uninstalled"
    return f"{verb} {service}."


def read_windows_config(home: Path) -> dict[str, object]:
    """Read `~/.config/listensmith/windows.json` safely, returning `{}` if absent."""
    config_path = wa_ops.default_config_path(home)
    try:
        raw = atomic_write.read_bytes_nofollow(
            config_path, max_bytes=wa_ops.MAX_CONFIG_BYTES
        ).data
    except FileNotFoundError:
        return {}
    except OSError as error:
        raise ServiceActionError(f"windows.json is unreadable: {error}") from error
    try:
        loaded = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ServiceActionError(f"windows.json is malformed: {error}") from error
    if not isinstance(loaded, dict):
        raise ServiceActionError("windows.json root must be a JSON object")
    return loaded


def _write_windows_config(home: Path, config: dict[str, object]) -> None:
    """Atomically write *config* to `~/.config/listensmith/windows.json`, refusing symlinks."""
    config_path = wa_ops.default_config_path(home)
    if wa_swap.is_link_if_present(config_path):
        raise ServiceActionError(
            f"{config_path} is a symbolic link or reparse point; refusing to overwrite it"
        )
    config_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(config, indent=2, sort_keys=True) + "\n"
    atomic_write.replace_text(config_path, payload, mode=wa_ops.CONFIG_MODE)


def remove_player_from_config(home: Path, *, app_id: str) -> None:
    """Remove *app_id* from user `allowed_players` and `ignored_players` atomically."""
    cleaned = app_id.strip()
    if not cleaned:
        raise ServiceActionError("app_id must not be empty")
    config = read_windows_config(home)
    key = cleaned.casefold()
    config["allowed_players"] = wa_ops._without_player(
        config.get("allowed_players"), key
    )
    config["ignored_players"] = wa_ops._without_player(
        config.get("ignored_players"), key
    )
    _write_windows_config(home, config)


def save_device_metadata(
    home: Path, *, device: str | None, device_type: str | None
) -> None:
    """Validate and atomically save `device` and `device_type` in `windows.json`."""
    if device is not None:
        if any(unicodedata.category(ch) in _CONTROL_CATEGORIES for ch in device):
            raise ServiceActionError("device must not contain control characters")
        trimmed_device = device.strip()
        if len(trimmed_device) > MAX_DEVICE_LEN:
            raise ServiceActionError(
                f"device must be at most {MAX_DEVICE_LEN} characters"
            )
        normalized_device: str | None = trimmed_device or None
    else:
        normalized_device = None

    if device_type is not None:
        trimmed_type = device_type.strip().lower()
        if trimmed_type and trimmed_type not in VALID_DEVICE_TYPES:
            raise ServiceActionError(f"unsupported device_type: {device_type!r}")
        normalized_type: str | None = trimmed_type or None
    else:
        normalized_type = None

    config = read_windows_config(home)
    if normalized_device is None:
        config.pop("device", None)
    else:
        config["device"] = normalized_device
    if normalized_type is None:
        config.pop("device_type", None)
    else:
        config["device_type"] = normalized_type
    _write_windows_config(home, config)
