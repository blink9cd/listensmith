"""PageAppWindow backend action dispatcher for ListenSmith's Windows tray.

Implements all pinned `page-app.json` actions (`schema: 1`), delegating loopback relay
HTTP calls to `ls_tray_relay`, store play editing and record validation to
`ls_tray_store_edit`, and liner-notes workflows to `ls_tray_linernotes`, and refreshing
`tray.json` immediately after every mutation.

Entry point assumptions: imported by `tray.py` after `src/` and shared workspace
libraries are on `sys.path`.
"""

from __future__ import annotations

import datetime
import io
import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Final, TextIO

import agent_scheduler
import atomic_write
import ls_tray_check
import ls_tray_config
import ls_tray_linernotes
import ls_tray_relay
import ls_tray_services
import ls_tray_store_edit
import wa_ops

#: Subprocess and HTTP seams re-exported for callers and tests.
RunFn = ls_tray_check.RunFn
HttpFn = ls_tray_relay.HttpFn
HttpReply = ls_tray_relay.HttpReply
default_http = ls_tray_relay.default_http

#: Envelope schema version required by `TrayKit.Core.PageAppReplyShaper`.
SCHEMA_VERSION: Final = ls_tray_relay.SCHEMA_VERSION
#: Exit codes for `--mode action`.
EXIT_OK: Final = 0
EXIT_ERROR: Final = 2
#: Bounds on request files and sibling CLI timeouts.
MAX_REQUEST_BYTES: Final = ls_tray_relay.MAX_REQUEST_BYTES
EXPORT_TIMEOUT_S: Final = 150.0
IMPORT_TIMEOUT_S: Final = 150.0
RECAP_TIMEOUT_S: Final = 90.0
#: Recap window names mapped to day lookbacks (`None` omits `--from`).
RECAP_WINDOWS: Final[dict[str, int | None]] = {
    "week": 7,
    "month": 30,
    "year": 365,
    "all": None,
}


class ActionError(Exception):
    """Raised when a bridge request is malformed, refused, or fails execution."""


def _read_request_file(path: Path) -> dict[str, object]:
    """Read and parse the bounded JSON object in *path*, refusing symlinks."""
    try:
        raw = atomic_write.read_bytes_nofollow(path, max_bytes=MAX_REQUEST_BYTES).data
        loaded = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ActionError(f"could not read request file: {error}") from error
    if not isinstance(loaded, dict):
        raise ActionError("request JSON must be an object")
    return loaded


def _require_str(req: dict[str, object], key: str) -> str:
    """Extract a required non-empty string field from *req*."""
    value = req.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ActionError(f"{key} must be a non-empty string")
    return value.strip()


def _optional_str(req: dict[str, object], key: str) -> str | None:
    """Extract an optional string or None field from *req*."""
    value = req.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ActionError(f"{key} must be a string or null")
    return value


def _service_summary_dict(poll: ls_tray_check.ServicePoll) -> dict[str, object]:
    """Flatten a `ServicePoll` into a JSON-ready service dict for `get-state`."""
    if poll.payload is not None:
        return {"exit_code": poll.exit_code, "error": poll.error, **poll.payload}
    return {"exit_code": poll.exit_code, "error": poll.error}


def _build_state_payload(
    home: Path,
    polls: dict[str, ls_tray_check.ServicePoll],
) -> dict[str, object]:
    """Build the pinned `get-state` payload from live polls and `windows.json`."""
    config = ls_tray_services.read_windows_config(home)
    allowed = config.get("allowed_players")
    ignored = config.get("ignored_players")
    include_defaults = config.get("include_default_players", True)
    device = config.get("device")
    device_type = config.get("device_type")

    win_payload = polls["windows_adapter"].payload
    unknown = (
        win_payload.get("unknown_players")
        if win_payload is not None
        and isinstance(win_payload.get("unknown_players"), list)
        else []
    )
    configured_data = config.get("data_dir")
    win_data_dir = (
        Path(configured_data.strip())
        if isinstance(configured_data, str) and configured_data.strip()
        else wa_ops.default_data_dir(home)
    )
    return {
        "schema": SCHEMA_VERSION,
        "services": {name: _service_summary_dict(poll) for name, poll in polls.items()},
        "players": {
            "unknown": unknown,
            "allowed": allowed if isinstance(allowed, list) else [],
            "ignored": ignored if isinstance(ignored, list) else [],
            "include_default_players": bool(include_defaults),
        },
        "device": {
            "device": device if isinstance(device, str) and device.strip() else None,
            "device_type": (
                device_type
                if isinstance(device_type, str) and device_type.strip()
                else None
            ),
        },
        "relay_url": ls_tray_config.relay_base_url(home),
        "live_page_share_url": ls_tray_relay.live_page_share_url(polls["relay"]),
        "refused_dir": str(win_data_dir / "refused"),
    }


def _refresh_and_state(
    home: Path,
    data_dir: Path,
    *,
    interpreter: str,
    run: RunFn,
    now_fn: Callable[[], datetime.datetime] | None,
) -> dict[str, object]:
    """Poll services, refresh `tray.json` without toasts, and return `get-state`."""
    polls = ls_tray_check.poll_all_services(interpreter=interpreter, run=run)
    ls_tray_check.run_check(
        data_dir,
        interpreter=interpreter,
        run=run,
        send_notify=False,
        now_fn=now_fn,
        polls=polls,
    )
    return _build_state_payload(home, polls)


def _run_adapter_player_mutation(
    home: Path, *, app_id: str, name: str | None, allow: bool
) -> None:
    """Delegate allow/ignore player updates to `wa_ops` with an isolated `AdapterHost`."""
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    adapter_host = wa_ops.AdapterHost(
        home=home,
        adapter_dir=ls_tray_config.LISTENS_ROOT / "windows_adapter",
        out=out_buf,
        err=err_buf,
    )
    if allow:
        code = wa_ops.allow_player(
            adapter_host, player=app_id, name=name, config_arg=None
        )
    else:
        code = wa_ops.ignore_player(adapter_host, player=app_id, config_arg=None)
    if code != wa_ops.EXIT_OK:
        msg = ls_tray_check.sanitize_text(err_buf.getvalue() or "player update failed")
        raise ActionError(msg)


def _run_cli(
    cmd: list[str], timeout: float, label: str, *, run: RunFn
) -> subprocess.CompletedProcess[str]:
    """Run one sibling CLI command, raising `ActionError` on timeout, OS, or nonzero exit."""
    try:
        completed = run(cmd, timeout)
    except subprocess.TimeoutExpired as error:
        raise ActionError(f"{label} timed out after {timeout:g}s") from error
    except OSError as error:
        raise ActionError(f"could not run {label}: {error}") from error
    if completed.returncode != 0:
        raw = (completed.stderr or "").strip() or (completed.stdout or "").strip()
        tail = ls_tray_check.sanitize_text(raw, limit=200) if raw else ""
        detail = f": {tail}" if tail else f" (exit {completed.returncode})"
        raise ActionError(f"{label} failed{detail}")
    return completed


def _handle_store_export(
    req: dict[str, object],
    *,
    interpreter: str,
    run: RunFn,
    now_fn: Callable[[], datetime.datetime] | None,
) -> dict[str, object]:
    """Create timestamped export subfolder inside `parent_dir` and run `store export`."""
    raw_parent = _require_str(req, "parent_dir")
    parent_dir = Path(raw_parent)
    if (
        ls_tray_config.is_unc_path(raw_parent)
        or not parent_dir.is_absolute()
        or ls_tray_config.has_link_component(parent_dir)
        or not parent_dir.is_dir()
    ):
        raise ActionError(
            "parent_dir must be an existing local absolute directory "
            "(not a UNC path, symlink, or reparse point)"
        )
    since = _optional_str(req, "since")
    now = (
        datetime.datetime.now(datetime.UTC)
        if now_fn is None
        else now_fn().astimezone(datetime.UTC)
    )
    stamp = now.strftime("%Y%m%d-%H%M%SZ")
    output_dir = parent_dir / f"listensmith-export-{stamp}"
    suffix = 2
    while output_dir.exists():
        output_dir = parent_dir / f"listensmith-export-{stamp}-{suffix}"
        suffix += 1
    cmd = [
        interpreter,
        str(ls_tray_config.DISPATCHER_SCRIPT),
        "store",
        "export",
        "--output",
        str(output_dir),
    ]
    if since is not None and since.strip():
        cmd.extend(["--since", since.strip()])
    completed = _run_cli(cmd, EXPORT_TIMEOUT_S, "store export", run=run)
    summary = ls_tray_check.sanitize_text(
        completed.stdout or "Export completed.", limit=300
    )
    return {
        "schema": SCHEMA_VERSION,
        "output_dir": str(output_dir),
        "summary": summary,
    }


def _handle_store_import(
    req: dict[str, object],
    *,
    data_dir: Path,
    interpreter: str,
    run: RunFn,
    now_fn: Callable[[], datetime.datetime] | None,
) -> dict[str, object]:
    """Run `store import --path <input_dir>`, refresh `tray.json`, and return summary."""
    raw_input = _require_str(req, "input_dir")
    input_dir = Path(raw_input)
    if (
        ls_tray_config.is_unc_path(raw_input)
        or not input_dir.is_absolute()
        or ls_tray_config.has_link_component(input_dir)
        or not input_dir.exists()
    ):
        raise ActionError(
            "input_dir must be an existing local absolute path "
            "(not a UNC path, symlink, or reparse point)"
        )
    cmd = [
        interpreter,
        str(ls_tray_config.DISPATCHER_SCRIPT),
        "store",
        "import",
        "--path",
        str(input_dir),
    ]
    completed = _run_cli(cmd, IMPORT_TIMEOUT_S, "store import", run=run)
    ls_tray_check.run_check(
        data_dir, interpreter=interpreter, run=run, send_notify=False, now_fn=now_fn
    )
    summary = ls_tray_check.sanitize_text(
        completed.stdout or "Import completed.", limit=300
    )
    return {"schema": SCHEMA_VERSION, "summary": summary}


def _handle_run_recap(
    req: dict[str, object],
    *,
    data_dir: Path,
    interpreter: str,
    run: RunFn,
    now_fn: Callable[[], datetime.datetime] | None,
) -> dict[str, object]:
    """Generate HTML recap for `window` into `<data_dir>/recap-<window>.html`."""
    window = _require_str(req, "window")
    if window not in RECAP_WINDOWS:
        raise ActionError(f"unsupported recap window: {window!r}")
    data_dir.mkdir(parents=True, exist_ok=True)
    out_path = data_dir / f"recap-{window}.html"
    cmd = [
        interpreter,
        str(ls_tray_config.DISPATCHER_SCRIPT),
        "recap",
        "--format",
        "html",
        "--out",
        str(out_path),
    ]
    days = RECAP_WINDOWS[window]
    if days is not None:
        now = (
            datetime.datetime.now(datetime.UTC)
            if now_fn is None
            else now_fn().astimezone(datetime.UTC)
        )
        since_date = (now.date() - datetime.timedelta(days=days)).isoformat()
        cmd.extend(["--from", since_date])
    _run_cli(cmd, RECAP_TIMEOUT_S, "recap", run=run)
    return {"schema": SCHEMA_VERSION, "path": str(out_path)}


def _dispatch(
    action: str,
    req: dict[str, object],
    *,
    home: Path,
    data_dir: Path,
    interpreter: str,
    run: RunFn,
    http_fn: HttpFn,
    scheduler: agent_scheduler.Scheduler | None,
    end_task_fn: Callable[[str], None] | None,
    now_fn: Callable[[], datetime.datetime] | None,
) -> dict[str, object]:
    """Dispatch one validated action name to its handler."""
    if action == "now-playing":
        return ls_tray_relay.handle_now_playing(home, http_fn)
    if action == "lyrics-offset":
        return ls_tray_relay.handle_lyrics_offset(
            _require_str(req, "key"), req, home, http_fn
        )
    if action == "lyrics-never-search":
        return ls_tray_relay.handle_lyrics_never_search(
            _require_str(req, "key"), home, http_fn
        )
    if action == "get-state":
        polls = ls_tray_check.poll_all_services(interpreter=interpreter, run=run)
        return _build_state_payload(home, polls)
    if action == "allow-player":
        app_id = _require_str(req, "app_id")
        _run_adapter_player_mutation(
            home, app_id=app_id, name=_optional_str(req, "name"), allow=True
        )
        ls_tray_check.prune_notified(
            data_dir / ls_tray_config.NOTIFIED_FILE_NAME, app_id
        )
        return _refresh_and_state(
            home, data_dir, interpreter=interpreter, run=run, now_fn=now_fn
        )
    if action == "ignore-player":
        app_id = _require_str(req, "app_id")
        _run_adapter_player_mutation(home, app_id=app_id, name=None, allow=False)
        ls_tray_check.prune_notified(
            data_dir / ls_tray_config.NOTIFIED_FILE_NAME, app_id
        )
        return _refresh_and_state(
            home, data_dir, interpreter=interpreter, run=run, now_fn=now_fn
        )
    if action == "remove-player":
        ls_tray_services.remove_player_from_config(
            home, app_id=_require_str(req, "app_id")
        )
        return _refresh_and_state(
            home, data_dir, interpreter=interpreter, run=run, now_fn=now_fn
        )
    if action == "save-device":
        ls_tray_services.save_device_metadata(
            home,
            device=_optional_str(req, "device"),
            device_type=_optional_str(req, "device_type"),
        )
        return _refresh_and_state(
            home, data_dir, interpreter=interpreter, run=run, now_fn=now_fn
        )
    if action == "service-action":
        message = ls_tray_services.run_service_operation(
            _require_str(req, "service"),
            _require_str(req, "operation"),
            home=home,
            interpreter=interpreter,
            run=run,
            scheduler=scheduler,
            end_task_fn=end_task_fn,
        )
        state = _refresh_and_state(
            home, data_dir, interpreter=interpreter, run=run, now_fn=now_fn
        )
        return {**state, "message": message}
    if action == "store-export":
        return _handle_store_export(
            req, interpreter=interpreter, run=run, now_fn=now_fn
        )
    if action == "store-import":
        return _handle_store_import(
            req, data_dir=data_dir, interpreter=interpreter, run=run, now_fn=now_fn
        )
    if action in ls_tray_store_edit.ACTIONS:
        return ls_tray_store_edit.dispatch(
            action, req, interpreter=interpreter, run=run
        )
    if action in ls_tray_linernotes.ACTIONS:
        return ls_tray_linernotes.dispatch(
            action,
            req,
            data_dir=data_dir,
            interpreter=interpreter,
            run=run,
            now_fn=now_fn,
        )
    return _handle_run_recap(
        req, data_dir=data_dir, interpreter=interpreter, run=run, now_fn=now_fn
    )


def run_action(
    request_path: Path,
    *,
    explicit_action: str | None = None,
    home: Path | None = None,
    data_dir: Path,
    out: TextIO | None = None,
    err: TextIO | None = None,
    interpreter: str = sys.executable,
    run: RunFn = ls_tray_check.default_run,
    http_fn: HttpFn = default_http,
    scheduler: agent_scheduler.Scheduler | None = None,
    end_task_fn: Callable[[str], None] | None = None,
    now_fn: Callable[[], datetime.datetime] | None = None,
) -> int:
    """Execute one PageApp bridge request and emit a schema-1 JSON reply to *out*."""
    out_stream = sys.stdout if out is None else out
    err_stream = sys.stderr if err is None else err
    active_home = Path.home() if home is None else home
    try:
        req = _read_request_file(request_path)
        action = explicit_action if explicit_action is not None else req.get("action")
        if not isinstance(action, str) or action not in ls_tray_config.ACTION_SPECS:
            raise ActionError(f"unsupported action: {action!r}")
        reply = _dispatch(
            action,
            req,
            home=active_home,
            data_dir=data_dir,
            interpreter=interpreter,
            run=run,
            http_fn=http_fn,
            scheduler=scheduler,
            end_task_fn=end_task_fn,
            now_fn=now_fn,
        )
    except (
        ActionError,
        ls_tray_relay.RelayActionError,
        ls_tray_services.ServiceActionError,
        ls_tray_store_edit.StoreEditError,
        ls_tray_linernotes.LinernotesActionError,
    ) as error:
        print(f"ERROR: {error}", file=err_stream)
        return EXIT_ERROR

    print(json.dumps(reply, ensure_ascii=True), file=out_stream)
    return EXIT_OK
