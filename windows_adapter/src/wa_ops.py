"""Core operations for the Listensmith Windows SMTC adapter CLI.

Holds the path layout, injectable ``AdapterOps`` seams, ``build`` / ``serve`` /
``status`` / ``allow`` / ``ignore`` workflows, and ``status.json`` reader/formatter.
Separated from ``windows_adapter.py`` so the CLI parser and entry point stay small.

Entry point assumptions: imported by ``windows_adapter.py`` after ``store_libs`` puts
``atomic_write`` on ``sys.path``.
"""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, TextIO, cast

import atomic_write
import wa_swap

#: Exit codes shared with the CLI entry point.
EXIT_OK: Final = 0
EXIT_FAILED: Final = 1
EXIT_REFUSED: Final = 2

#: Maximum size of ``status.json`` and ``windows.json`` read into memory.
MAX_STATUS_BYTES: Final = 64 * 1024
MAX_CONFIG_BYTES: Final = 256 * 1024
#: Config file permissions: owner read/write only.
CONFIG_MODE: Final = 0o600

#: Display default for ``--config`` so ``--help`` never leaks a machine path.
DEFAULT_CONFIG_DISPLAY: Final = "~/.config/listensmith/windows.json"
#: Default ``dotnet build`` configuration and accepted choices.
DEFAULT_BUILD_CONFIG: Final = "Release"
BUILD_CONFIGURATIONS: Final = ("Release", "Debug")
#: .NET target framework and executable name for the Windows SMTC host.
HOST_TFM: Final = "net10.0-windows10.0.19041.0"
HOST_EXE_NAME: Final = "WindowsAdapter.Host.exe"
SLNX_NAME: Final = "WindowsAdapter.slnx"
#: Upper bound for a ``dotnet build`` invocation in seconds.
BUILD_TIMEOUT_S: Final = 300

#: Windows API constants for process liveness probing.
_PROCESS_QUERY_LIMITED_INFORMATION: Final = 0x1000
_STILL_ACTIVE: Final = 259
_ERROR_ACCESS_DENIED: Final = 5


class ConfigError(Exception):
    """Raised when ``windows.json`` cannot be read or parsed as a JSON object."""


@dataclass(frozen=True)
class AdapterHost:
    """Runtime host context (home folder, adapter folder, and output streams)."""

    home: Path
    adapter_dir: Path
    out: TextIO
    err: TextIO


def _default_run_command(
    argv: Sequence[str],
) -> int:  # pragma: no cover - real subprocess seam
    """Execute a bounded build command directly, returning its exit code."""
    completed = subprocess.run(list(argv), check=False, timeout=BUILD_TIMEOUT_S)
    return int(completed.returncode)


def _default_run_host(
    argv: Sequence[str],
) -> int:  # pragma: no cover - real subprocess seam
    """Run the foreground Windows SMTC host until it exits or is interrupted."""
    with subprocess.Popen(list(argv)) as proc:
        try:
            return int(proc.wait())
        except KeyboardInterrupt:
            proc.terminate()
            return int(proc.wait())


def _default_is_pid_alive(pid: int) -> bool:  # pragma: no cover - real OS liveness seam
    """Return True if process ``pid`` is currently running on this host."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return ctypes.get_last_error() == _ERROR_ACCESS_DENIED
        try:
            exit_code = ctypes.c_ulong(0)
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return exit_code.value == _STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


@dataclass(frozen=True)
class AdapterOps:
    """Injectable seams for subprocess execution, PID liveness, and task state."""

    run_command: Callable[[Sequence[str]], int] = _default_run_command
    run_host: Callable[[Sequence[str]], int] = _default_run_host
    is_pid_alive: Callable[[int], bool] = _default_is_pid_alive
    read_task_state: Callable[[AdapterHost], str] | None = None


DEFAULT_OPS: Final = AdapterOps()


def default_config_path(home: Path) -> Path:
    """Return the default ``windows.json`` path under ``home``."""
    return home / ".config" / "listensmith" / "windows.json"


def default_data_dir(home: Path) -> Path:
    """Return the default runtime data directory under ``home``."""
    return home / ".local" / "share" / "listensmith" / "windows"


def resolve_config_path(raw: str | None, home: Path) -> Path:
    """Resolve ``--config`` against ``home`` without reading the real host profile."""
    if raw is None or raw == DEFAULT_CONFIG_DISPLAY:
        return default_config_path(home)
    if raw.startswith(("~/", "~\\")):
        return home / raw[2:]
    return Path(raw)


def _read_config_dict(config_path: Path) -> dict[str, object]:
    """Read ``config_path`` safely via no-follow IO, returning ``{}`` if absent."""
    try:
        raw_bytes = atomic_write.read_bytes_nofollow(
            config_path, max_bytes=MAX_CONFIG_BYTES
        ).data
    except FileNotFoundError:
        return {}
    except OSError as error:
        raise ConfigError(str(error)) from error

    try:
        loaded = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as error:
        raise ConfigError(str(error)) from error
    if not isinstance(loaded, dict):
        raise ConfigError("configuration root must be a JSON object")
    return loaded


def resolve_data_dir(config_path: Path, home: Path) -> Path:
    """Read ``data_dir`` from ``config_path``, falling back to ``default_data_dir``."""
    config = _read_config_dict(config_path)
    configured = config.get("data_dir")
    if isinstance(configured, str) and configured.strip():
        return Path(configured.strip())
    return default_data_dir(home)


def build_adapter(
    host: AdapterHost,
    *,
    configuration: str,
    ops: AdapterOps,
) -> int:
    """Run ``dotnet build`` on ``app/WindowsAdapter.slnx`` with ``-warnaserror``."""
    slnx = host.adapter_dir / "app" / SLNX_NAME
    if not slnx.is_file():
        print(f"ERROR: solution file not found: {slnx}", file=host.err)
        return EXIT_FAILED
    cmd = ["dotnet", "build", str(slnx), "-c", configuration, "-warnaserror"]
    try:
        code = ops.run_command(cmd)
    except (OSError, subprocess.SubprocessError) as error:
        print(f"ERROR: dotnet build failed: {error}", file=host.err)
        return EXIT_FAILED
    if code != 0:
        print(f"ERROR: dotnet build failed with exit code {code}", file=host.err)
        return EXIT_FAILED
    print(f"built WindowsAdapter ({configuration}): {slnx}", file=host.out)
    return EXIT_OK


def locate_host_exe(adapter_dir: Path) -> Path | None:
    """Return the built ``WindowsAdapter.Host.exe`` path (Release first, then Debug)."""
    for cfg in BUILD_CONFIGURATIONS:
        candidate = (
            adapter_dir / "app" / "Host" / "bin" / cfg / HOST_TFM / HOST_EXE_NAME
        )
        if candidate.is_file():
            return candidate
    return None


def serve_adapter(
    host: AdapterHost,
    *,
    config_arg: str | None,
    prog: str,
    ops: AdapterOps,
) -> int:
    """Locate ``WindowsAdapter.Host.exe`` and execute it with ``--config``."""
    exe = locate_host_exe(host.adapter_dir)
    if exe is None:
        print(
            f"ERROR: {HOST_EXE_NAME} not found. Build it first with: {prog} build",
            file=host.err,
        )
        return EXIT_REFUSED
    config_path = resolve_config_path(config_arg, host.home)
    cmd = [str(exe), "--config", str(config_path)]
    try:
        return ops.run_host(cmd)
    except OSError as error:
        print(f"ERROR: failed to launch {HOST_EXE_NAME}: {error}", file=host.err)
        return EXIT_FAILED


def _normalize_status(raw: dict[str, object], ops: AdapterOps) -> dict[str, object]:
    """Normalize ``status.json`` fields and verify ``pid`` liveness."""
    raw_pid = raw.get("pid")
    pid = (
        raw_pid if isinstance(raw_pid, int) and not isinstance(raw_pid, bool) else None
    )
    running = bool(raw.get("running", False))
    if pid is None or pid <= 0 or not ops.is_pid_alive(pid):
        running = False

    active = raw.get("active_players")
    unknown = raw.get("unknown_players")
    return {
        "status_file_present": True,
        "running": running,
        "pid": pid,
        "version": raw.get("version"),
        "started_at": raw.get("started_at"),
        "updated_at": raw.get("updated_at"),
        "queue_depth": raw.get("queue_depth", 0),
        "refused_count": raw.get("refused_count", 0),
        "active_players": active if isinstance(active, list) else [],
        "unknown_players": unknown if isinstance(unknown, list) else [],
        "last_store_ok_at": raw.get("last_store_ok_at"),
        "last_relay_ok_at": raw.get("last_relay_ok_at"),
        "last_error": raw.get("last_error"),
    }


def _is_healthy(status: dict[str, object]) -> bool:
    """Return True when the adapter is running with zero refusals and no error."""
    return (
        status["running"] is True
        and status["refused_count"] == 0
        and status["last_error"] is None
    )


def _unknown_app_id(entry: object) -> str | None:
    """Extract the player ``app_id`` from an ``unknown_players`` entry."""
    if isinstance(entry, str) and entry.strip():
        return entry.strip()
    if isinstance(entry, dict):
        app_id = entry.get("app_id")
        if isinstance(app_id, str) and app_id.strip():
            return app_id.strip()
    return None


def _format_status_lines(
    status: dict[str, object], *, healthy: bool, prog: str
) -> list[str]:
    """Format a human-readable status summary with allow/ignore hints."""
    verdict = "HEALTHY" if healthy else "DEGRADED"
    lines = [f"listensmith windows: {verdict}"]
    for key in (
        "task_state",
        "running",
        "pid",
        "version",
        "queue_depth",
        "refused_count",
        "active_players",
        "last_store_ok_at",
        "last_relay_ok_at",
        "last_error",
        "updated_at",
    ):
        lines.append(f"  {key}: {status[key]}")
    unknown_players = cast(list[object], status["unknown_players"])
    for entry in unknown_players:
        app_id = _unknown_app_id(entry)
        if app_id is not None:
            lines.append(f"  unknown player: {app_id}")
            lines.append(f"    allow:  {prog} allow --player {app_id}")
            lines.append(f"    ignore: {prog} ignore --player {app_id}")
    return lines


def _report_status_error(
    as_json: bool, host: AdapterHost, reason: str, task_state: str
) -> int:
    """Emit an unreadable/corrupt status error in JSON or text form and return exit 1."""
    if as_json:
        payload = {
            "status_file_present": True,
            "error": reason,
            "task_state": task_state,
        }
        print(json.dumps(payload, sort_keys=True), file=host.out)
    else:
        print(f"ERROR: status file is unreadable: {reason}", file=host.err)
    return EXIT_FAILED


def report_status(
    host: AdapterHost,
    *,
    as_json: bool,
    config_arg: str | None,
    prog: str,
    ops: AdapterOps,
    task_state: str | None = None,
) -> int:
    """Read ``status.json``, verify PID liveness, and print text or JSON output."""
    config_path = resolve_config_path(config_arg, host.home)
    try:
        data_dir = resolve_data_dir(config_path, host.home)
    except ConfigError as error:
        print(f"ERROR: configuration is unreadable: {error}", file=host.err)
        return EXIT_FAILED

    resolved_state = (
        task_state
        if task_state is not None
        else (
            ops.read_task_state(host) if ops.read_task_state is not None else "unknown"
        )
    )
    status_file = data_dir / "state" / "status.json"
    try:
        raw_bytes = atomic_write.read_bytes_nofollow(
            status_file, max_bytes=MAX_STATUS_BYTES
        ).data
    except FileNotFoundError:
        if as_json:
            missing = {
                "status_file_present": False,
                "error": "status file not found",
                "task_state": resolved_state,
            }
            print(json.dumps(missing, sort_keys=True), file=host.out)
        else:
            print(
                "listensmith windows: not running (status file not found)",
                file=host.out,
            )
            print(f"  task_state: {resolved_state}", file=host.out)
        return EXIT_REFUSED
    except OSError as error:
        return _report_status_error(as_json, host, str(error), resolved_state)

    try:
        loaded = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as error:
        return _report_status_error(as_json, host, str(error), resolved_state)
    if not isinstance(loaded, dict):
        return _report_status_error(
            as_json, host, "status JSON must be an object", resolved_state
        )

    status = _normalize_status(loaded, ops)
    status["task_state"] = resolved_state
    healthy = _is_healthy(status)
    if as_json:
        print(json.dumps(status, sort_keys=True), file=host.out)
    else:
        for line in _format_status_lines(status, healthy=healthy, prog=prog):
            print(line, file=host.out)
    return EXIT_OK if healthy else EXIT_FAILED


def _entry_app_id(entry: object) -> str | None:
    """Return the normalized ``app_id`` of an allowed/ignored player entry."""
    if isinstance(entry, str):
        return entry.strip()
    if isinstance(entry, dict) and isinstance(entry.get("app_id"), str):
        return str(entry["app_id"]).strip()
    return None


def _without_player(entries: object, target_key: str) -> list[object]:
    """Return ``entries`` as a list with any case-insensitive match removed."""
    if not isinstance(entries, list):
        return []
    kept: list[object] = []
    for item in entries:
        item_id = _entry_app_id(item)
        if item_id is not None and item_id.casefold() == target_key:
            continue
        kept.append(item)
    return kept


def _update_player_list(
    host: AdapterHost,
    *,
    player: str,
    name: str | None,
    config_arg: str | None,
    allow: bool,
) -> int:
    """Add ``player`` to ``allowed_players`` or ``ignored_players`` atomically."""
    app_id = player.strip()
    if not app_id:
        print("ERROR: --player must not be empty", file=host.err)
        return EXIT_REFUSED

    config_path = resolve_config_path(config_arg, host.home)
    if wa_swap.has_linked_path(config_path, under=host.home):
        print(
            f"ERROR: {config_path} or its parent directory is a symbolic link or "
            "reparse point; refusing to overwrite it",
            file=host.err,
        )
        return EXIT_REFUSED

    try:
        config = _read_config_dict(config_path)
    except ConfigError as error:
        print(f"ERROR: configuration is unreadable: {error}", file=host.err)
        return EXIT_FAILED

    key = app_id.casefold()
    allowed = _without_player(config.get("allowed_players"), key)
    ignored = _without_player(config.get("ignored_players"), key)
    if allow:
        trimmed_name = name.strip() if name is not None else ""
        entry: object = (
            {"app_id": app_id, "name": trimmed_name} if trimmed_name else app_id
        )
        allowed.append(entry)
    else:
        ignored.append(app_id)

    config["allowed_players"] = allowed
    config["ignored_players"] = ignored
    config_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    payload = json.dumps(config, indent=2, sort_keys=True)
    atomic_write.replace_text(config_path, f"{payload}\n", mode=CONFIG_MODE)

    verb = "allowed" if allow else "ignored"
    print(f"{verb} player {app_id} in {config_path}", file=host.out)
    return EXIT_OK


def allow_player(
    host: AdapterHost,
    *,
    player: str,
    name: str | None,
    config_arg: str | None,
) -> int:
    """Add ``player`` (with optional display ``name``) to ``allowed_players``."""
    return _update_player_list(
        host, player=player, name=name, config_arg=config_arg, allow=True
    )


def ignore_player(
    host: AdapterHost,
    *,
    player: str,
    config_arg: str | None,
) -> int:
    """Add ``player`` to ``ignored_players`` and remove it from ``allowed_players``."""
    return _update_player_list(
        host, player=player, name=None, config_arg=config_arg, allow=False
    )
