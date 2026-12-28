"""Service status polling, `tray.json` writer, and unknown-player toast deduplicator.

Polls `store status --json`, `relay status --json`, `windows status --json`, and
`linernotes status --json` with bounded timeouts, builds the format-1 `tray.json`
document atomically, and fires at most one `desktop_notify` toast per newly seen
`unknown_players` entry using AUMID `local.listensmith.tray`. A corrupt or missing
`notified-players.json` fails open as an empty set and is rewritten cleanly on the next
check.

Entry point assumptions: imported by `tray.py` and `ls_tray_actions.py`.
"""

from __future__ import annotations

import datetime
import json
import os
import subprocess
import sys
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import atomic_write
import bounded_run
import desktop_notify
import ls_tray_config

#: Subprocess runner seam matching `(argv, timeout_seconds) -> CompletedProcess`.
RunFn = Callable[[list[str], float], subprocess.CompletedProcess[str]]
#: Desktop notification seam matching `(title, body, *, app_id=...) -> NotifyResult`.
NotifyFn = Callable[..., desktop_notify.NotifyResult]

#: Bounded timeout for each `status --json` subprocess poll.
STATUS_TIMEOUT_S: Final = 15.0
#: Maximum size of `notified-players.json` read into memory.
MAX_NOTIFIED_BYTES: Final = 64 * 1024
#: Format integer for `notified-players.json` and `tray.json`.
FILE_FORMAT: Final = 1
#: Registered Windows AppUserModelID for ListenSmith tray toasts.
TOAST_APP_ID: Final = "local.listensmith.tray"
#: Title used for unknown-player Windows toast notifications.
TOAST_TITLE: Final = "ListenSmith: New media player"
#: Maximum characters retained from sanitized unknown-player fields.
_MAX_FIELD_CHARS: Final = 120
#: Unicode categories stripped from tray display text to prevent control-char injection.
_CONTROL_CATEGORIES: Final = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})


@dataclass(frozen=True)
class ServicePoll:
    """Result of polling one ListenSmith service's `status --json` CLI."""

    service: str
    exit_code: int
    payload: dict[str, object] | None
    error: str | None


def default_run(
    cmd: list[str], timeout: float
) -> subprocess.CompletedProcess[str]:  # pragma: no cover - real subprocess seam
    """Run one status subprocess windowlessly with a tree-killing timeout."""
    return bounded_run.run_bounded(cmd, timeout=timeout, hide_window=True)


def default_notify(
    title: str, body: str, *, app_id: str | None = None
) -> desktop_notify.NotifyResult:  # pragma: no cover - real desktop toast seam
    """Show one desktop notification on the real host."""
    return desktop_notify.notify(
        title,
        body,
        platform=sys.platform,
        run=desktop_notify.real_run,
        environ=os.environ,
        app_id=app_id,
    )


def sanitize_text(text: str, limit: int = _MAX_FIELD_CHARS) -> str:
    """Strip control/hidden characters, collapse whitespace, and truncate to *limit*."""
    cleaned = "".join(
        " " if unicodedata.category(ch) in _CONTROL_CATEGORIES else ch for ch in text
    )
    collapsed = " ".join(cleaned.split())
    if len(collapsed) > limit:
        return collapsed[: limit - 1].rstrip() + "\u2026"
    return collapsed


def poll_service(
    service: str,
    role: str,
    *,
    interpreter: str = sys.executable,
    run: RunFn = default_run,
) -> ServicePoll:
    """Run `listensmith <role> status --json` and return a structured `ServicePoll`."""
    cmd = [interpreter, str(ls_tray_config.DISPATCHER_SCRIPT), role, "status", "--json"]
    try:
        completed = run(cmd, STATUS_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return ServicePoll(service, 2, None, "status check timed out")
    except OSError as error:
        return ServicePoll(service, 2, None, f"could not run status check: {error}")

    raw = (completed.stdout or "").strip()
    if not raw:
        err_text = sanitize_text(completed.stderr or "")
        return ServicePoll(
            service, completed.returncode, None, err_text or "empty status output"
        )
    try:
        loaded = json.loads(raw)
    except json.JSONDecodeError:
        return ServicePoll(service, completed.returncode, None, "invalid status JSON")
    if not isinstance(loaded, dict):
        return ServicePoll(
            service, completed.returncode, None, "status JSON root is not an object"
        )
    return ServicePoll(service, completed.returncode, loaded, None)


def poll_all_services(
    *,
    interpreter: str = sys.executable,
    run: RunFn = default_run,
) -> dict[str, ServicePoll]:
    """Poll `store`, `relay`, `windows_adapter`, and `linernotes` status CLIs."""
    return {
        "store": poll_service("store", "store", interpreter=interpreter, run=run),
        "relay": poll_service("relay", "relay", interpreter=interpreter, run=run),
        "windows_adapter": poll_service(
            "windows_adapter", "windows", interpreter=interpreter, run=run
        ),
        "linernotes": poll_service(
            "linernotes", "linernotes", interpreter=interpreter, run=run
        ),
    }


def _row_state(payload: dict[str, object], item_name: str) -> str | None:
    """Return the state string for row *item_name* in a `status_report` JSON payload."""
    rows = payload.get("rows")
    if not isinstance(rows, list):
        return None
    for row in rows:
        if (
            isinstance(row, list)
            and len(row) >= 2
            and row[0] == item_name
            and isinstance(row[1], str)
        ):
            return row[1]
    return None


def _store_or_relay_item(poll: ServicePoll, *, label: str) -> dict[str, str] | None:
    """Map a `store` or `relay` `ServicePoll` to a `tray.json` item, or None if healthy."""
    if poll.payload is None:
        severity = "failed" if poll.service == "store" else "attention"
        return {"severity": severity, "text": f"{label} status check failed"}

    task_state = _row_state(poll.payload, "task")
    server_state = _row_state(poll.payload, "server")
    if task_state == "disabled" and (
        server_state is None or not server_state.startswith("running")
    ):
        return {"severity": "info", "text": f"{label} is paused (disabled)"}
    if poll.exit_code == 0:
        return None
    if task_state == "absent":
        return {"severity": "attention", "text": f"{label} is not installed"}
    if poll.exit_code == 2:
        severity = "failed" if poll.service == "store" else "attention"
        return {"severity": severity, "text": f"{label} status check failed"}
    if poll.service == "relay":
        return {"severity": "attention", "text": "Relay is not answering"}
    return {"severity": "attention", "text": f"{label} is stopped"}


def _windows_service_item(poll: ServicePoll) -> dict[str, str] | None:
    """Map a `windows_adapter` `ServicePoll` to a `tray.json` item, or None if healthy."""
    if poll.payload is None:
        return {"severity": "failed", "text": "Windows adapter status check failed"}

    task_state = poll.payload.get("task_state")
    running = poll.payload.get("running") is True
    if task_state == "disabled" and not running:
        return {"severity": "info", "text": "Windows adapter is paused (disabled)"}
    if task_state == "absent" and not running:
        return {"severity": "attention", "text": "Windows adapter is not installed"}

    raw_refused = poll.payload.get("refused_count", 0)
    refused = (
        raw_refused
        if isinstance(raw_refused, int) and not isinstance(raw_refused, bool)
        else 0
    )
    if refused > 0:
        noun = "listen" if refused == 1 else "listens"
        return {
            "severity": "failed",
            "text": f"Windows adapter has {refused} refused {noun}",
        }

    last_error = poll.payload.get("last_error")
    if isinstance(last_error, str) and last_error.strip():
        return {
            "severity": "failed",
            "text": f"Windows adapter error: {sanitize_text(last_error)}",
        }
    if poll.exit_code != 0 or not running:
        return {"severity": "attention", "text": "Windows adapter is stopped"}
    return None


def _linernotes_service_item(poll: ServicePoll) -> dict[str, str] | None:
    """Map a `linernotes` `ServicePoll` to a `tray.json` item, or None if optional/healthy."""
    if poll.payload is None:
        return {"severity": "failed", "text": "Liner notes status check failed"}

    state = _row_state(poll.payload, "task") or _row_state(poll.payload, "watch agent")
    if state in ("absent", "not installed"):
        return None
    if state == "disabled":
        return {"severity": "info", "text": "Liner notes is paused (disabled)"}
    if poll.exit_code == 0:
        return None
    if poll.exit_code == 2:
        return {"severity": "failed", "text": "Liner notes status check failed"}
    return {"severity": "attention", "text": "Liner notes needs attention"}


def extract_unknown_players(
    poll: ServicePoll,
) -> list[tuple[str, str, str]]:
    """Return `(app_id, sample_title, sample_artist)` tuples from `windows_adapter` poll."""
    if poll.payload is None:
        return []
    raw_list = poll.payload.get("unknown_players")
    if not isinstance(raw_list, list):
        return []
    found: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for entry in raw_list:
        if isinstance(entry, dict):
            raw_id = entry.get("app_id")
            if not isinstance(raw_id, str):
                continue
            app_id = sanitize_text(raw_id)
            title = (
                sanitize_text(entry["sample_title"])
                if isinstance(entry.get("sample_title"), str)
                else ""
            )
            artist = (
                sanitize_text(entry["sample_artist"])
                if isinstance(entry.get("sample_artist"), str)
                else ""
            )
        elif isinstance(entry, str):
            app_id = sanitize_text(entry)
            title = ""
            artist = ""
        else:
            continue
        if app_id and app_id.casefold() not in seen:
            seen.add(app_id.casefold())
            found.append((app_id, title, artist))
    return found


def _format_unknown_row(app_id: str, title: str, artist: str) -> dict[str, str]:
    """Format one unknown-player `finding` row for `tray.json`."""
    if title and artist:
        text = f'New player: {app_id} ("{title}" by {artist})'
    elif title:
        text = f'New player: {app_id} ("{title}")'
    else:
        text = f"New player: {app_id}"
    return {"severity": "finding", "text": text}


def load_notified(path: Path) -> set[str]:
    """Read `notified-players.json`, failing open as an empty set if missing or corrupt."""
    try:
        raw = atomic_write.read_bytes_nofollow(path, max_bytes=MAX_NOTIFIED_BYTES).data
        parsed = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return set()
    if not isinstance(parsed, dict) or parsed.get("format") != FILE_FORMAT:
        return set()
    entries = parsed.get("notified")
    if not isinstance(entries, list):
        return set()
    return {item for item in entries if isinstance(item, str) and item.strip()}


def save_notified(path: Path, app_ids: set[str]) -> None:
    """Atomically write `notified-players.json` with sorted `app_ids`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"format": FILE_FORMAT, "notified": sorted(app_ids)}
    atomic_write.replace_text(path, json.dumps(payload, indent=2) + "\n")


def prune_notified(path: Path, app_id: str) -> None:
    """Remove *app_id* (case-insensitively) from `notified-players.json` atomically."""
    target = app_id.strip().casefold()
    kept = {item for item in load_notified(path) if item.casefold() != target}
    save_notified(path, kept)


def _toast_body(app_id: str, title: str) -> str:
    """Build the human-readable Windows toast body for an unknown player."""
    what = f'"{title}"' if title else "audio"
    return (
        f"{app_id} played {what}. "
        "Click the ListenSmith tray icon to Allow or Ignore it."
    )


def run_check(
    data_dir: Path,
    *,
    interpreter: str = sys.executable,
    run: RunFn = default_run,
    send_notify: bool = True,
    notify_fn: NotifyFn = default_notify,
    now_fn: Callable[[], datetime.datetime] | None = None,
    polls: dict[str, ServicePoll] | None = None,
) -> dict[str, object]:
    """Poll services, update `tray.json` atomically, and send deduplicated toasts."""
    active_polls = (
        poll_all_services(interpreter=interpreter, run=run) if polls is None else polls
    )
    items: list[dict[str, str]] = []
    for key, label in (("store", "Store"), ("relay", "Relay")):
        item = _store_or_relay_item(active_polls[key], label=label)
        if item is not None:
            items.append(item)

    win_poll = active_polls["windows_adapter"]
    win_item = _windows_service_item(win_poll)
    if win_item is not None:
        items.append(win_item)

    ln_poll = active_polls.get("linernotes")
    if ln_poll is not None:
        ln_item = _linernotes_service_item(ln_poll)
        if ln_item is not None:
            items.append(ln_item)

    unknown_players = extract_unknown_players(win_poll)
    for app_id, title, artist in unknown_players:
        items.append(_format_unknown_row(app_id, title, artist))

    can_update_notified = (
        win_poll.payload is not None
        and isinstance(win_poll.payload.get("unknown_players"), list)
        and win_poll.payload.get("status_file_present") is not False
    )
    if can_update_notified:
        notified_path = data_dir / ls_tray_config.NOTIFIED_FILE_NAME
        prev_notified = load_notified(notified_path)
        active_fold = {app_id.casefold() for app_id, _, _ in unknown_players}
        pruned = {item for item in prev_notified if item.casefold() in active_fold}
        pruned_fold = {item.casefold() for item in pruned}

        if send_notify:
            for app_id, title, _artist in unknown_players:
                if app_id.casefold() not in pruned_fold:
                    notify_fn(
                        TOAST_TITLE, _toast_body(app_id, title), app_id=TOAST_APP_ID
                    )
                    pruned.add(app_id)
                    pruned_fold.add(app_id.casefold())
        save_notified(notified_path, pruned)

    now = (
        datetime.datetime.now(datetime.UTC)
        if now_fn is None
        else now_fn().astimezone(datetime.UTC)
    )
    doc: dict[str, object] = {
        "format": FILE_FORMAT,
        "built": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "stale_after_minutes": ls_tray_config.STALE_AFTER_MINUTES,
        "items": items,
    }
    data_dir.mkdir(parents=True, exist_ok=True)
    atomic_write.replace_text(
        data_dir / ls_tray_config.TRAY_FILE_NAME, json.dumps(doc, indent=2) + "\n"
    )
    return doc
