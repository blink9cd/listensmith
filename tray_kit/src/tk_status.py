"""Windows tray health report, matching menubar_kit's check order.

`check_tray` builds a platform-neutral `status_report.StatusReport`:
1. Off first: a `DISABLED` task short-circuits to `off_report` (exit 0, verdict ``off``),
   ahead of every other check.
2. Not installed next: an `ABSENT` task reports `CANNOT_JUDGE` (exit 2).
3. Job check: `UNKNOWN` is `CANNOT_JUDGE` (exit 2); `INSTALLED` records the process state
   (``running``, ``not running`` with `NEEDS_ATTENTION`, ``closed until the next sign-in``
   with no reason when the user quit the tray, or ``unknown`` with no reason).
4. File checks: the installed executable (regular file, never a link/reparse point) and
   ``settings.json`` (read without following links, capped at 1 MiB, UTF-8 with optional
   BOM, and validated against the tray contract).

Entry point assumptions: imported with ``src/`` and the shared libraries on ``sys.path``
(arranged by ``tray_kit.py``).
"""

from __future__ import annotations

import json
import stat
from pathlib import Path
from typing import Final

import agent_scheduler
import atomic_write
from status_report import (
    CANNOT_JUDGE as CANNOT_JUDGE,
    EXIT_ATTENTION as EXIT_ATTENTION,
    EXIT_CANNOT_JUDGE as EXIT_CANNOT_JUDGE,
    EXIT_HEALTHY as EXIT_HEALTHY,
    JSON_FORMAT as JSON_FORMAT,
    NEEDS_ATTENTION as NEEDS_ATTENTION,
    OFF_SUMMARY as OFF_SUMMARY,
    OFF_VERDICT as OFF_VERDICT,
    Reason as Reason,
    Row as Row,
    StatusReport as StatusReport,
    format_lines as format_lines,
    off_report as off_report,
    report_json as report_json,
)
from tk_install import TrayHost
from tk_layout import LayoutError, TrayLayout, validate_settings
from tk_shortcut import has_link_under

#: Maximum settings.json size accepted (1 MiB, matching tray_contract.md).
MAX_SETTINGS_BYTES: Final = 1024 * 1024
#: The process row of an idle tray whose user chose Quit.
CLOSED_BY_USER: Final = "closed until the next sign-in"


def _closed_by_user(local_app_data: Path, closed_file: Path) -> bool:
    """Whether Quit left its record: a plain file, with no link at it or above it.

    A record that cannot be checked is no evidence of a Quit, so the idle tray stays a fault.
    """
    try:
        return not has_link_under(local_app_data, closed_file) and stat.S_ISREG(
            closed_file.lstat().st_mode
        )
    except OSError:
        return False


def _check_job(
    reading: agent_scheduler.JobReading, label: str, *, closed: bool
) -> tuple[list[Row], list[Reason]]:
    """Build task and process rows and reasons for an INSTALLED or UNKNOWN reading.

    *closed* says that the user quit the tray, which makes an idle one healthy.
    """
    if reading.state is agent_scheduler.JobState.UNKNOWN:
        why = reading.why or f"{label} gave an unexpected answer"
        return [("task", "unknown")], [Reason(CANNOT_JUDGE, why)]
    rows: list[Row] = [("task", "installed")]
    reasons: list[Reason] = []
    if reading.running is True:
        rows.append(("process", "running"))
    elif reading.running is False and closed:
        rows.append(("process", CLOSED_BY_USER))
    elif reading.running is False:
        rows.append(("process", "not running"))
        reasons.append(Reason(NEEDS_ATTENTION, "the tray is not running"))
    else:
        rows.append(("process", "unknown"))
    return rows, reasons


def _reject_json_constant(token: str) -> object:
    """Reject non-standard JSON numeric constants (NaN, Infinity, -Infinity)."""
    raise ValueError(f"non-standard JSON constant {token!r}")


def _check_app(local_app_data: Path, executable: Path) -> tuple[Row, Reason | None]:
    """Verify the installed executable and its ancestors are plain, non-link paths."""
    try:
        if has_link_under(local_app_data, executable.parent):
            return ("app", "invalid"), Reason(
                NEEDS_ATTENTION,
                f"an ancestor of the app is a symbolic link or reparse point: {executable}",
            )
        info = executable.lstat()
    except FileNotFoundError:
        return ("app", "missing"), Reason(
            NEEDS_ATTENTION, f"the app is missing: {executable}"
        )
    except OSError as error:
        return ("app", "unreadable"), Reason(
            CANNOT_JUDGE, f"cannot inspect app executable: {error}"
        )
    if atomic_write.is_link_like(
        info.st_mode, getattr(info, "st_file_attributes", 0)
    ) or not stat.S_ISREG(info.st_mode):
        return ("app", "invalid"), Reason(
            NEEDS_ATTENTION, f"the app is not a regular file: {executable}"
        )
    return ("app", "present"), None


def _check_settings(
    settings_file: Path, expected_job: str
) -> tuple[Row, Reason | None]:
    """Read settings.json safely (no links, <= 1 MiB) and check it against the contract."""
    try:
        raw = atomic_write.read_bytes_nofollow(
            settings_file, max_bytes=MAX_SETTINGS_BYTES
        ).data
    except FileNotFoundError:
        return ("settings", "missing"), Reason(
            NEEDS_ATTENTION, f"settings.json is missing: {settings_file}"
        )
    except atomic_write.ReadRefused as error:
        return ("settings", "invalid"), Reason(NEEDS_ATTENTION, str(error))
    except OSError as error:
        return ("settings", "unreadable"), Reason(
            CANNOT_JUDGE, f"cannot read settings.json: {error}"
        )
    try:
        text = raw.decode("utf-8-sig")
        document = json.loads(text, parse_constant=_reject_json_constant)
    except (
        UnicodeDecodeError,
        json.JSONDecodeError,
        ValueError,
        RecursionError,
    ) as error:
        return ("settings", "invalid"), Reason(
            NEEDS_ATTENTION, f"settings.json is not valid UTF-8 JSON: {error}"
        )
    if not isinstance(document, dict):
        return ("settings", "invalid"), Reason(
            NEEDS_ATTENTION, "settings.json must hold one JSON object"
        )
    try:
        validate_settings(document, expected_job=expected_job)
    except LayoutError as error:
        return ("settings", "invalid"), Reason(NEEDS_ATTENTION, str(error))
    return ("settings", "ok"), None


def check_tray(host: TrayHost, layout: TrayLayout) -> StatusReport:
    """Compose the tray's StatusReport: off first, then not installed, then job and files."""
    reading = host.scheduler.read(layout.job_name)
    if reading.state is agent_scheduler.JobState.DISABLED:
        return off_report(layout.display_name, rows=(("task", "disabled"),))
    if reading.state is agent_scheduler.JobState.ABSENT:
        return StatusReport(
            layout.display_name,
            rows=(("task", "absent"),),
            reasons=(Reason(CANNOT_JUDGE, f"{host.scheduler.label} is not installed"),),
        )

    paths = layout.paths(host.local_app_data)
    closed = _closed_by_user(host.local_app_data, paths.closed_file)
    rows, reasons = _check_job(reading, host.scheduler.label, closed=closed)
    for row, reason in (
        _check_app(host.local_app_data, paths.executable),
        _check_settings(paths.settings_file, layout.job_name),
    ):
        rows.append(row)
        if reason is not None:
            reasons.append(reason)
    return StatusReport(layout.display_name, tuple(rows), tuple(reasons))
