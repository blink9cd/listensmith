"""Liner-notes review, override, fetch, and browse actions for ListenSmith's PageApp.

Implements `ln-review`, `ln-override`, `ln-bulk`, `ln-watch-once`, `ln-fetch`,
`ln-list`, and `ln-show` by delegating to `listensmith linernotes ...` with bounded
timeouts, private temp-file cleanup for inline summary overrides, and immediate
`tray.json` refreshes after mutations.

Entry point assumptions: imported by `ls_tray_actions.py` after `tray.py` bootstraps
`src/` and shared workspace libraries on `sys.path`.
"""

from __future__ import annotations

import datetime
import json
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Final

import ls_tray_check
import ls_tray_config
import ls_tray_relay

#: Envelope schema version required by `TrayKit.Core.PageAppReplyShaper`.
SCHEMA_VERSION: Final = ls_tray_relay.SCHEMA_VERSION
#: Bounded timeouts for linernotes subcommands.
QUERY_TIMEOUT_S: Final = 25.0
OVERRIDE_TIMEOUT_S: Final = 50.0
FETCH_TIMEOUT_S: Final = 55.0
WATCH_ONCE_TIMEOUT_S: Final = 165.0
BULK_TIMEOUT_S: Final = 580.0
#: Valid `ln-list` filter values matching `linernotes list`.
VALID_KINDS: Final = frozenset({"artists", "albums", "songs", "all"})
VALID_STATES: Final = frozenset(
    {"sure", "review", "no_match", "failed", "pending", "all"}
)
#: Pinned action names handled by this module.
ACTIONS: Final = frozenset(
    {
        "ln-review",
        "ln-override",
        "ln-bulk",
        "ln-watch-once",
        "ln-fetch",
        "ln-list",
        "ln-show",
    }
)


class LinernotesActionError(Exception):
    """Raised when a linernotes action is invalid, refused, or fails execution."""


def _require_str(req: dict[str, object], key: str) -> str:
    """Extract a required non-empty string field from *req*."""
    value = req.get(key)
    if not isinstance(value, str) or not value.strip():
        raise LinernotesActionError(f"{key} must be a non-empty string")
    return value.strip()


def _optional_str(req: dict[str, object], key: str) -> str | None:
    """Extract an optional string or None field from *req*."""
    value = req.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise LinernotesActionError(f"{key} must be a string or null")
    return value


def _optional_bool(req: dict[str, object], key: str) -> bool:
    """Extract an optional boolean field from *req*, defaulting to False."""
    value = req.get(key)
    if value is None:
        return False
    if not isinstance(value, bool):
        raise LinernotesActionError(f"{key} must be a boolean")
    return value


def _require_safe_file(raw_path: str, key: str) -> Path:
    """Require *raw_path* to be an existing local absolute non-link file."""
    path = Path(raw_path)
    if (
        ls_tray_config.is_unc_path(raw_path)
        or not path.is_absolute()
        or ls_tray_config.has_link_component(path)
        or not path.is_file()
    ):
        raise LinernotesActionError(
            f"{key} must be an existing local absolute file "
            "(not a UNC path, symlink, or reparse point)"
        )
    return path


def _require_safe_dir(raw_path: str, key: str) -> Path:
    """Require *raw_path* to be an existing local absolute non-link directory."""
    path = Path(raw_path)
    if (
        ls_tray_config.is_unc_path(raw_path)
        or not path.is_absolute()
        or ls_tray_config.has_link_component(path)
        or not path.is_dir()
    ):
        raise LinernotesActionError(
            f"{key} must be an existing local absolute directory "
            "(not a UNC path, symlink, or reparse point)"
        )
    return path


def _run_cli(
    cmd: list[str],
    timeout: float,
    label: str,
    *,
    run: ls_tray_check.RunFn,
) -> subprocess.CompletedProcess[str]:
    """Run one linernotes CLI command, raising `LinernotesActionError` on failure."""
    try:
        completed = run(cmd, timeout)
    except subprocess.TimeoutExpired as error:
        raise LinernotesActionError(f"{label} timed out after {timeout:g}s") from error
    except OSError as error:
        raise LinernotesActionError(f"could not run {label}: {error}") from error
    if completed.returncode != 0:
        raw = (completed.stderr or "").strip() or (completed.stdout or "").strip()
        tail = ls_tray_check.sanitize_text(raw, limit=200) if raw else ""
        detail = f": {tail}" if tail else f" (exit {completed.returncode})"
        raise LinernotesActionError(f"{label} failed{detail}")
    return completed


def _parse_json_dict(raw: str, label: str) -> dict[str, object]:
    """Parse *raw* as a JSON object, raising `LinernotesActionError` on failure."""
    try:
        loaded = json.loads(raw)
    except json.JSONDecodeError as error:
        raise LinernotesActionError(f"{label} returned invalid JSON") from error
    if not isinstance(loaded, dict):
        raise LinernotesActionError(f"{label} returned non-object JSON")
    return loaded


def _refresh_tray(
    data_dir: Path,
    *,
    interpreter: str,
    run: ls_tray_check.RunFn,
    now_fn: Callable[[], datetime.datetime] | None,
) -> None:
    """Refresh `tray.json` without desktop toasts after a linernotes mutation."""
    ls_tray_check.run_check(
        data_dir,
        interpreter=interpreter,
        run=run,
        send_notify=False,
        now_fn=now_fn,
    )


def handle_ln_review(
    *,
    interpreter: str,
    run: ls_tray_check.RunFn,
) -> dict[str, object]:
    """Run `linernotes review --json` and return `{schema, review}`."""
    cmd = [
        interpreter,
        str(ls_tray_config.DISPATCHER_SCRIPT),
        "linernotes",
        "review",
        "--json",
    ]
    completed = _run_cli(cmd, QUERY_TIMEOUT_S, "linernotes review", run=run)
    review = _parse_json_dict(completed.stdout, "linernotes review")
    return {"schema": SCHEMA_VERSION, "review": review}


def handle_ln_override(
    req: dict[str, object],
    *,
    data_dir: Path,
    interpreter: str,
    run: ls_tray_check.RunFn,
    now_fn: Callable[[], datetime.datetime] | None,
) -> dict[str, object]:
    """Run `linernotes override`, writing any inline `summary` to a private temp file."""
    cmd = [
        interpreter,
        str(ls_tray_config.DISPATCHER_SCRIPT),
        "linernotes",
        "override",
    ]
    for key, flag in (
        ("artist", "--artist"),
        ("album", "--album"),
        ("title", "--title"),
        ("mbid", "--mbid"),
        ("photo_credit", "--photo-credit"),
        ("cover_key", "--cover-key"),
    ):
        value = _optional_str(req, key)
        if value is not None and value.strip():
            cmd.append(f"{flag}={value.strip()}")

    if _optional_bool(req, "no_match"):
        cmd.append("--no-match")

    photo = _optional_str(req, "photo")
    if photo is not None and photo.strip():
        cmd.append(f"--photo={_require_safe_file(photo.strip(), 'photo')}")

    image = _optional_str(req, "image")
    if image is not None and image.strip():
        cmd.append(f"--image={_require_safe_file(image.strip(), 'image')}")

    summary = _optional_str(req, "summary")
    encoded_summary: bytes | None = None
    if summary is not None and summary.strip():
        try:
            encoded_summary = summary.encode("utf-8")
        except UnicodeEncodeError as error:
            raise LinernotesActionError("summary must be valid UTF-8 text") from error
    temp_path: Path | None = None
    try:
        if encoded_summary is not None:
            data_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=data_dir,
                prefix="ln-summary-",
                suffix=".txt",
                delete=False,
            ) as handle:
                temp_path = Path(handle.name)
                handle.write(encoded_summary)
            cmd.append(f"--summary-file={temp_path}")
        completed = _run_cli(cmd, OVERRIDE_TIMEOUT_S, "linernotes override", run=run)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)

    _refresh_tray(data_dir, interpreter=interpreter, run=run, now_fn=now_fn)
    message = ls_tray_check.sanitize_text(
        completed.stdout or "Override saved.", limit=300
    )
    return {"schema": SCHEMA_VERSION, "message": message}


def handle_ln_bulk(
    req: dict[str, object],
    *,
    data_dir: Path,
    interpreter: str,
    run: ls_tray_check.RunFn,
    now_fn: Callable[[], datetime.datetime] | None,
) -> dict[str, object]:
    """Run `linernotes bulk` with optional `albums_dir` and `retry_failed`."""
    cmd = [interpreter, str(ls_tray_config.DISPATCHER_SCRIPT), "linernotes", "bulk"]
    albums_dir = _optional_str(req, "albums_dir")
    if albums_dir is not None and albums_dir.strip():
        safe_dir = _require_safe_dir(albums_dir.strip(), "albums_dir")
        cmd.append(f"--albums={safe_dir}")
    if _optional_bool(req, "retry_failed"):
        cmd.append("--retry-failed")
    completed = _run_cli(cmd, BULK_TIMEOUT_S, "linernotes bulk", run=run)
    _refresh_tray(data_dir, interpreter=interpreter, run=run, now_fn=now_fn)
    message = ls_tray_check.sanitize_text(
        completed.stdout or "Bulk fetch completed.", limit=300
    )
    return {"schema": SCHEMA_VERSION, "message": message}


def handle_ln_watch_once(
    *,
    data_dir: Path,
    interpreter: str,
    run: ls_tray_check.RunFn,
    now_fn: Callable[[], datetime.datetime] | None,
) -> dict[str, object]:
    """Run one `linernotes watch --once` pass and refresh `tray.json`."""
    cmd = [
        interpreter,
        str(ls_tray_config.DISPATCHER_SCRIPT),
        "linernotes",
        "watch",
        "--once",
    ]
    completed = _run_cli(cmd, WATCH_ONCE_TIMEOUT_S, "linernotes watch", run=run)
    _refresh_tray(data_dir, interpreter=interpreter, run=run, now_fn=now_fn)
    message = ls_tray_check.sanitize_text(
        completed.stdout or "Watch pass completed.", limit=300
    )
    return {"schema": SCHEMA_VERSION, "message": message}


def handle_ln_fetch(
    req: dict[str, object],
    *,
    data_dir: Path,
    interpreter: str,
    run: ls_tray_check.RunFn,
    now_fn: Callable[[], datetime.datetime] | None,
) -> dict[str, object]:
    """Run `linernotes fetch` for one artist with optional album hints and MBID."""
    artist = _require_str(req, "artist")
    cmd = [
        interpreter,
        str(ls_tray_config.DISPATCHER_SCRIPT),
        "linernotes",
        "fetch",
        f"--artist={artist}",
    ]
    raw_albums = req.get("albums")
    if raw_albums is not None:
        if not isinstance(raw_albums, list):
            raise LinernotesActionError("albums must be a list of strings")
        for album in raw_albums:
            if not isinstance(album, str) or not album.strip():
                raise LinernotesActionError("each album must be a non-empty string")
            cmd.append(f"--album={album.strip()}")
    mbid = _optional_str(req, "mbid")
    if mbid is not None and mbid.strip():
        cmd.append(f"--mbid={mbid.strip()}")
    completed = _run_cli(cmd, FETCH_TIMEOUT_S, "linernotes fetch", run=run)
    _refresh_tray(data_dir, interpreter=interpreter, run=run, now_fn=now_fn)
    message = ls_tray_check.sanitize_text(
        completed.stdout or "Fetch completed.", limit=300
    )
    return {"schema": SCHEMA_VERSION, "message": message}


def handle_ln_list(
    req: dict[str, object],
    *,
    interpreter: str,
    run: ls_tray_check.RunFn,
) -> dict[str, object]:
    """Run `linernotes list --json` and return flattened `{schema, items}`."""
    cmd = [interpreter, str(ls_tray_config.DISPATCHER_SCRIPT), "linernotes", "list"]
    kind = _optional_str(req, "kind")
    if kind is not None and kind.strip():
        trimmed_kind = kind.strip()
        if trimmed_kind not in VALID_KINDS:
            raise LinernotesActionError(f"unsupported kind: {kind!r}")
        cmd.append(f"--kind={trimmed_kind}")
    state = _optional_str(req, "state")
    if state is not None and state.strip():
        trimmed_state = state.strip()
        if trimmed_state not in VALID_STATES:
            raise LinernotesActionError(f"unsupported state: {state!r}")
        cmd.append(f"--state={trimmed_state}")
    query = _optional_str(req, "query")
    if query is not None and query.strip():
        cmd.append(f"--query={query.strip()}")
    raw_limit = req.get("limit")
    if raw_limit is not None:
        if (
            not isinstance(raw_limit, int)
            or isinstance(raw_limit, bool)
            or raw_limit < 0
        ):
            raise LinernotesActionError("limit must be a non-negative integer")
        cmd.append(f"--limit={raw_limit}")
    cmd.append("--json")

    completed = _run_cli(cmd, QUERY_TIMEOUT_S, "linernotes list", run=run)
    parsed = _parse_json_dict(completed.stdout, "linernotes list")
    items: list[dict[str, object]] = []
    for bucket, singular in (
        ("artists", "artist"),
        ("albums", "album"),
        ("songs", "song"),
    ):
        rows = parsed.get(bucket, [])
        if not isinstance(rows, list):
            raise LinernotesActionError(f"linernotes list returned invalid {bucket}")
        for row in rows:
            if not isinstance(row, dict):
                raise LinernotesActionError(
                    f"linernotes list returned non-object in {bucket}"
                )
            items.append({"kind": singular, **row})
    return {"schema": SCHEMA_VERSION, "items": items}


def handle_ln_show(
    req: dict[str, object],
    *,
    interpreter: str,
    run: ls_tray_check.RunFn,
) -> dict[str, object]:
    """Run `linernotes show --json` for one artist, album, or song."""
    artist = _require_str(req, "artist")
    cmd = [
        interpreter,
        str(ls_tray_config.DISPATCHER_SCRIPT),
        "linernotes",
        "show",
        f"--artist={artist}",
    ]
    album = _optional_str(req, "album")
    if album is not None and album.strip():
        cmd.append(f"--album={album.strip()}")
    title = _optional_str(req, "title")
    if title is not None and title.strip():
        cmd.append(f"--title={title.strip()}")
    cmd.append("--json")
    completed = _run_cli(cmd, QUERY_TIMEOUT_S, "linernotes show", run=run)
    entry = _parse_json_dict(completed.stdout, "linernotes show")
    return {"schema": SCHEMA_VERSION, "entry": entry}


def dispatch(
    action: str,
    req: dict[str, object],
    *,
    data_dir: Path,
    interpreter: str,
    run: ls_tray_check.RunFn,
    now_fn: Callable[[], datetime.datetime] | None,
) -> dict[str, object]:
    """Dispatch one linernotes action name to its handler."""
    if action == "ln-review":
        return handle_ln_review(interpreter=interpreter, run=run)
    if action == "ln-override":
        return handle_ln_override(
            req, data_dir=data_dir, interpreter=interpreter, run=run, now_fn=now_fn
        )
    if action == "ln-bulk":
        return handle_ln_bulk(
            req, data_dir=data_dir, interpreter=interpreter, run=run, now_fn=now_fn
        )
    if action == "ln-watch-once":
        return handle_ln_watch_once(
            data_dir=data_dir, interpreter=interpreter, run=run, now_fn=now_fn
        )
    if action == "ln-fetch":
        return handle_ln_fetch(
            req, data_dir=data_dir, interpreter=interpreter, run=run, now_fn=now_fn
        )
    if action == "ln-list":
        return handle_ln_list(req, interpreter=interpreter, run=run)
    if action == "ln-show":
        return handle_ln_show(req, interpreter=interpreter, run=run)
    raise LinernotesActionError(f"unsupported linernotes action: {action!r}")
