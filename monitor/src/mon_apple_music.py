"""Optional Apple Music adapter C-status JSON parsing shared by status and doctor.

Unlike Spotify and Podcasts (which read a ``status.json`` snapshot), the Apple Music
adapter emits standard listensmith C-status JSON directly via
``<python> <listensmith> apple-music status --json`` (exit 0 healthy/off, 1 needs
attention, 2 cannot judge, 75 slow).

Entry point assumptions: imported with ``src/`` on ``sys.path``.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
import subprocess
from typing import Final

import bounded_run

#: Role name in ``listensmith.py`` and in C-status JSON.
TOOL_NAME: Final = "apple-music"
#: Per-call status command timeout in seconds.
STATUS_TIMEOUT_S: Final = 60.0
#: Exit code indicating the status check only ran out of time.
TIMED_OUT_EXIT_CODE: Final = 75
#: Valid C-status exit codes.
_VALID_EXIT_CODES: Final = frozenset({0, 1, 2, TIMED_OUT_EXIT_CODE})
#: Runner signature for executing ``apple-music status --json``.
StatusRunner = Callable[[Sequence[str], float], subprocess.CompletedProcess[bytes]]


def default_run_status(
    argv: Sequence[str], timeout: float
) -> subprocess.CompletedProcess[bytes]:  # pragma: no cover - real subprocess seam
    """Run one status command with a hard tree-killing timeout."""
    return bounded_run.run_bounded_bytes(argv, timeout=timeout)


@dataclass(frozen=True)
class AppleMusicReport:
    """Validated summary of one ``apple-music status --json`` answer."""

    exit_code: int
    summary: str
    detail: str


def status_argv(python: str, listensmith: str) -> list[str]:
    """Return the argv to query the optional Apple Music adapter's C-status JSON."""
    return [python, listensmith, TOOL_NAME, "status", "--json"]


def _extract_detail(document: dict[str, object], summary: str) -> str:
    """Extract a human-readable problem detail from C-status reasons or summary."""
    texts: list[str] = []
    reasons = document.get("reasons")
    if isinstance(reasons, list):
        for entry in reasons:
            if not isinstance(entry, dict) or entry.get("timed_out") is True:
                continue
            text = entry.get("text")
            if isinstance(text, str) and text.strip():
                texts.append(text.strip())
    if texts:
        return "; ".join(texts)
    return summary or "unhealthy"


def parse_status_json(
    raw: bytes | str, returncode: int
) -> tuple[AppleMusicReport | None, str | None]:
    """Validate C-status JSON from ``apple-music status --json``.

    Returns ``(report, None)`` on valid C-status JSON whose ``tool`` and ``exit_code``
    match, or ``(None, error_message)`` when malformed or inconsistent.
    """
    try:
        text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
        document = json.loads(text)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        return None, f"not valid JSON (exit {returncode})"
    if not isinstance(document, dict):
        return None, f"not a JSON object (exit {returncode})"
    form = document.get("format")
    if type(form) is not int or form != 1:
        return None, f"unsupported status format (exit {returncode})"
    if document.get("tool") != TOOL_NAME:
        return None, f"status answer was for {document.get('tool')!r}"
    reported = document.get("exit_code")
    if type(reported) is not int or reported != returncode:
        return (
            None,
            f"status exit_code {reported!r} disagrees with exit {returncode}",
        )
    if returncode not in _VALID_EXIT_CODES:
        return None, f"unexpected status exit code {returncode}"
    raw_summary = document.get("summary")
    summary = raw_summary.strip() if isinstance(raw_summary, str) else ""
    detail = _extract_detail(document, summary)
    return (
        AppleMusicReport(
            exit_code=returncode,
            summary=summary or "healthy",
            detail=detail,
        ),
        None,
    )


def evaluate_doctor_check(
    python: str,
    listensmith: str,
    *,
    run_status: StatusRunner = default_run_status,
) -> tuple[str, str]:
    """Run ``apple-music status --json`` and return ``(status, message)`` for doctor."""
    argv = status_argv(python.strip(), listensmith.strip())
    try:
        done = run_status(argv, STATUS_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return "warning", "status check timed out"
    except OSError as exc:
        return "fail", f"apple-music status could not start ({type(exc).__name__})"
    report, parse_error = parse_status_json(done.stdout, done.returncode)
    if parse_error is not None or report is None:
        return "fail", f"apple-music status cannot be read ({parse_error})"
    if report.exit_code == 0:
        return "pass", report.summary
    if report.exit_code == TIMED_OUT_EXIT_CODE:
        return "warning", "status check timed out"
    return "warning", report.detail
