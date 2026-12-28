"""Store play-editor and record-validation actions for ListenSmith's PageApp backend.

Implements `store-recent`, `store-amend`, `store-ignore`, `store-undo`, and
`store-validate` by delegating to `listensmith store correct` and
`projects/listensmith/contract/contract.py` with bounded timeouts and strict input
validation.

Entry point assumptions: imported by `ls_tray_actions.py` after `tray.py` bootstraps
`src/` and shared workspace libraries on `sys.path`.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Final

import ls_tray_check
import ls_tray_config
import ls_tray_relay

#: Envelope schema version required by `TrayKit.Core.PageAppReplyShaper`.
SCHEMA_VERSION: Final = ls_tray_relay.SCHEMA_VERSION
#: Bounded timeouts for store-correct and contract-validation CLIs.
STORE_EDIT_TIMEOUT_S: Final = 25.0
VALIDATE_TIMEOUT_S: Final = 25.0
#: Bounds for `store-recent`'s `limit` parameter.
DEFAULT_RECENT_LIMIT: Final = 50
MIN_RECENT_LIMIT: Final = 1
MAX_RECENT_LIMIT: Final = 500
#: Pinned action names handled by this module.
ACTIONS: Final = frozenset(
    {
        "store-recent",
        "store-amend",
        "store-ignore",
        "store-undo",
        "store-validate",
    }
)


class StoreEditError(Exception):
    """Raised when a store-editor or validation action is invalid or fails."""


def _require_str(req: dict[str, object], key: str) -> str:
    """Extract a required non-empty string field from *req*."""
    value = req.get(key)
    if not isinstance(value, str) or not value.strip():
        raise StoreEditError(f"{key} must be a non-empty string")
    return value.strip()


def _parse_recent_limit(req: dict[str, object]) -> int:
    """Validate and clamp `limit` to `1..500`, defaulting to 50."""
    raw = req.get("limit")
    if raw is None:
        return DEFAULT_RECENT_LIMIT
    if not isinstance(raw, int) or isinstance(raw, bool):
        raise StoreEditError("limit must be an integer")
    return max(MIN_RECENT_LIMIT, min(MAX_RECENT_LIMIT, raw))


def _run_cli(
    cmd: list[str],
    timeout: float,
    label: str,
    *,
    run: ls_tray_check.RunFn,
) -> subprocess.CompletedProcess[str]:
    """Run one sibling CLI command, raising `StoreEditError` on timeout, OS, or nonzero exit."""
    try:
        completed = run(cmd, timeout)
    except subprocess.TimeoutExpired as error:
        raise StoreEditError(f"{label} timed out after {timeout:g}s") from error
    except OSError as error:
        raise StoreEditError(f"could not run {label}: {error}") from error
    if completed.returncode != 0:
        raw = (completed.stderr or "").strip() or (completed.stdout or "").strip()
        tail = ls_tray_check.sanitize_text(raw, limit=200) if raw else ""
        detail = f": {tail}" if tail else f" (exit {completed.returncode})"
        raise StoreEditError(f"{label} failed{detail}")
    return completed


def _parse_json_dict(raw: str, label: str) -> dict[str, object]:
    """Parse *raw* as a JSON object, raising `StoreEditError` on failure."""
    try:
        loaded = json.loads(raw)
    except json.JSONDecodeError as error:
        raise StoreEditError(f"{label} returned invalid JSON") from error
    if not isinstance(loaded, dict):
        raise StoreEditError(f"{label} returned non-object JSON")
    return loaded


def handle_store_recent(
    req: dict[str, object],
    *,
    interpreter: str,
    run: ls_tray_check.RunFn,
) -> dict[str, object]:
    """Fetch recent plays and corrections from `store correct --recent` and `--list`."""
    limit = _parse_recent_limit(req)
    base = [interpreter, str(ls_tray_config.DISPATCHER_SCRIPT), "store", "correct"]
    recent_proc = _run_cli(
        [*base, "--recent", f"--limit={limit}", "--json"],
        STORE_EDIT_TIMEOUT_S,
        "store correct --recent",
        run=run,
    )
    list_proc = _run_cli(
        [*base, "--list", "--json"],
        STORE_EDIT_TIMEOUT_S,
        "store correct --list",
        run=run,
    )
    recent_doc = _parse_json_dict(recent_proc.stdout, "store correct --recent")
    list_doc = _parse_json_dict(list_proc.stdout, "store correct --list")
    plays = recent_doc.get("plays")
    corrections = list_doc.get("corrections")
    if not isinstance(plays, list):
        raise StoreEditError("store correct --recent returned invalid plays list")
    if not isinstance(corrections, list):
        raise StoreEditError("store correct --list returned invalid corrections list")
    return {"schema": SCHEMA_VERSION, "plays": plays, "corrections": corrections}


def handle_store_amend(
    req: dict[str, object],
    *,
    interpreter: str,
    run: ls_tray_check.RunFn,
) -> dict[str, object]:
    """Amend one play via `store correct --client --play-id --amend-json`."""
    client = _require_str(req, "client")
    play_id = _require_str(req, "play_id")
    amend = req.get("amend")
    if not isinstance(amend, dict) or not amend:
        raise StoreEditError("amend must be a non-empty JSON object")
    cmd = [
        interpreter,
        str(ls_tray_config.DISPATCHER_SCRIPT),
        "store",
        "correct",
        f"--client={client}",
        f"--play-id={play_id}",
        f"--amend-json={json.dumps(amend, ensure_ascii=True)}",
    ]
    completed = _run_cli(cmd, STORE_EDIT_TIMEOUT_S, "store amend", run=run)
    message = ls_tray_check.sanitize_text(
        completed.stdout or "Play amended.", limit=300
    )
    return {"schema": SCHEMA_VERSION, "message": message}


def handle_store_ignore(
    req: dict[str, object],
    *,
    interpreter: str,
    run: ls_tray_check.RunFn,
) -> dict[str, object]:
    """Ignore one play via `store correct --client --play-id --ignore`."""
    client = _require_str(req, "client")
    play_id = _require_str(req, "play_id")
    cmd = [
        interpreter,
        str(ls_tray_config.DISPATCHER_SCRIPT),
        "store",
        "correct",
        f"--client={client}",
        f"--play-id={play_id}",
        "--ignore",
    ]
    completed = _run_cli(cmd, STORE_EDIT_TIMEOUT_S, "store ignore", run=run)
    message = ls_tray_check.sanitize_text(
        completed.stdout or "Play ignored.", limit=300
    )
    return {"schema": SCHEMA_VERSION, "message": message}


def handle_store_undo(
    req: dict[str, object],
    *,
    interpreter: str,
    run: ls_tray_check.RunFn,
) -> dict[str, object]:
    """Undo one correction via `store correct --undo`."""
    correction_id = _require_str(req, "correction_id")
    cmd = [
        interpreter,
        str(ls_tray_config.DISPATCHER_SCRIPT),
        "store",
        "correct",
        f"--undo={correction_id}",
    ]
    completed = _run_cli(cmd, STORE_EDIT_TIMEOUT_S, "store undo", run=run)
    message = ls_tray_check.sanitize_text(
        completed.stdout or "Correction undone.", limit=300
    )
    return {"schema": SCHEMA_VERSION, "message": message}


def handle_store_validate(
    req: dict[str, object],
    *,
    interpreter: str,
    run: ls_tray_check.RunFn,
) -> dict[str, object]:
    """Validate one JSON record file with `contract.py --record=<path> --json`."""
    raw_path = _require_str(req, "path")
    record_path = Path(raw_path)
    if (
        ls_tray_config.is_unc_path(raw_path)
        or not record_path.is_absolute()
        or ls_tray_config.has_link_component(record_path)
        or not record_path.is_file()
    ):
        raise StoreEditError(
            "path must be an existing local absolute file "
            "(not a UNC path, symlink, or reparse point)"
        )
    cmd = [
        interpreter,
        str(ls_tray_config.CONTRACT_SCRIPT),
        f"--record={record_path}",
        "--json",
    ]
    try:
        completed = run(cmd, VALIDATE_TIMEOUT_S)
    except subprocess.TimeoutExpired as error:
        raise StoreEditError(
            f"record validation timed out after {VALIDATE_TIMEOUT_S:g}s"
        ) from error
    except OSError as error:
        raise StoreEditError(f"could not run record validation: {error}") from error
    if completed.returncode not in (0, 1):
        raw = (completed.stderr or "").strip() or (completed.stdout or "").strip()
        tail = ls_tray_check.sanitize_text(raw, limit=200) if raw else ""
        detail = f": {tail}" if tail else f" (exit {completed.returncode})"
        raise StoreEditError(f"record validation failed{detail}")
    try:
        loaded = json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        raise StoreEditError("record validation returned invalid JSON") from error
    if not isinstance(loaded, list) or not all(
        isinstance(item, dict) for item in loaded
    ):
        raise StoreEditError("record validation returned malformed findings")
    valid = completed.returncode == 0 and len(loaded) == 0
    count = len(loaded)
    noun = "issue" if count == 1 else "issues"
    summary = "Record is valid." if valid else f"Found {count} validation {noun}."
    return {
        "schema": SCHEMA_VERSION,
        "valid": valid,
        "findings": loaded,
        "summary": summary,
    }


def dispatch(
    action: str,
    req: dict[str, object],
    *,
    interpreter: str,
    run: ls_tray_check.RunFn,
) -> dict[str, object]:
    """Dispatch one store-editor or record-validation action name."""
    if action == "store-recent":
        return handle_store_recent(req, interpreter=interpreter, run=run)
    if action == "store-amend":
        return handle_store_amend(req, interpreter=interpreter, run=run)
    if action == "store-ignore":
        return handle_store_ignore(req, interpreter=interpreter, run=run)
    if action == "store-undo":
        return handle_store_undo(req, interpreter=interpreter, run=run)
    if action == "store-validate":
        return handle_store_validate(req, interpreter=interpreter, run=run)
    raise StoreEditError(f"unsupported store-edit action: {action!r}")
