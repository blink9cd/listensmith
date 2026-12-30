"""Optional Spotify adapter health parsing shared by Monitor status, doctor, and ack.

Reads ``status.json`` written by ``spotify_adapter`` without following symlinks and maps
its fields (``running``, ``automation_state``, ``refused_count``, ``dropped_notices``,
``last_error``) into stable ``(text, cause)`` pairs that match Swift ``MonitorCore``'s
``SpotifyStatusAdapter`` 1-for-1.

Entry point assumptions: imported with ``src/`` and the shared libraries on ``sys.path``.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Final

import atomic_write

#: Maximum size read from the Spotify adapter's ``status.json``.
STATUS_MAX_BYTES: Final = 64 * 1024


def _positive_int(value: object) -> int:
    """Return ``value`` as a positive integer, or 0 for non-ints/bools/non-positive."""
    return value if type(value) is int and value > 0 else 0


def evaluate_status(
    payload: dict[str, object],
    *,
    steady_fn: Callable[[str], str] | None = None,
) -> list[tuple[str, str]]:
    """Return ``(human_text, steady_cause)`` pairs for every active Spotify adapter problem."""
    problems: list[tuple[str, str]] = []
    if payload.get("running") is not True:
        problems.append(("Spotify adapter is not running", "not running"))
    if payload.get("automation_state") == "denied":
        problems.append(
            (
                "Spotify Automation permission is denied",
                "automation permission denied",
            )
        )
    refused = _positive_int(payload.get("refused_count"))
    if refused > 0:
        problems.append((f"{refused} refused play(s)", "refused plays"))
    dropped = _positive_int(payload.get("dropped_notices"))
    if dropped > 0:
        problems.append(
            (f"{dropped} dropped playback notice(s)", "dropped playback notices")
        )
    last_error = payload.get("last_error")
    if isinstance(last_error, str) and last_error.strip():
        text = f"last error: {last_error.strip()}"
        cause = steady_fn(text) if steady_fn is not None else text
        problems.append((text, cause))
    return problems


def extract_spotify_causes(
    payload: dict[str, object],
    exit_code: int,
    steady_fn: Callable[[str], str],
) -> list[str] | None:
    """Extract sorted deduplicated causes from ``listensmith spotify status --json``.

    Returns None when healthy, a non-empty sorted list of causes when degraded or missing,
    or raises ``ValueError`` when the JSON payload or exit code is malformed.
    """
    if payload.get("status_file_present") is False and exit_code == 2:
        return ["status file not found"]
    if (
        payload.get("status_file_present") is True
        and isinstance(payload.get("error"), str)
        and exit_code == 1
    ):
        return ["status file unreadable"]
    if "running" in payload and "automation_state" in payload and exit_code in (0, 1):
        causes = sorted(
            {cause for _text, cause in evaluate_status(payload, steady_fn=steady_fn)}
        )
        if causes:
            return causes
        if exit_code == 0:
            return None
        return ["unhealthy"]
    raise ValueError(f"spotify: unexpected status payload (exit {exit_code})")


def read_status_file(status_file: Path) -> tuple[dict[str, object] | None, str | None]:
    """Read ``status_file`` without following symlinks.

    Returns ``(payload, None)`` on success, ``(None, "missing")`` when absent, or
    ``(None, error_message)`` when symlinked, unreadable, or malformed JSON.
    """
    if status_file.is_symlink():
        return None, f"{status_file} is a symbolic link"
    try:
        raw = atomic_write.read_bytes_nofollow(
            status_file, max_bytes=STATUS_MAX_BYTES
        ).data
    except FileNotFoundError:
        return None, "missing"
    except OSError as error:
        return None, type(error).__name__
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        return None, "not valid JSON"
    if not isinstance(parsed, dict):
        return None, "not a JSON object"
    return parsed, None
