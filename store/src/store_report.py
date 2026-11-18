"""The status report frame: what every listensmith `status` shares, each role's checks apart.

A role's `status` gathers rows and reasons with checks of its own; this module holds the
rest, in one copy. A `Reason` is "needs attention" or "cannot judge", and a report's exit
code follows its worst reason: 2 when any cannot judge, else 1 when any needs attention,
else 0. `format_lines` prints the verdict (`HEALTHY`, `NEEDS ATTENTION` or
`CANNOT JUDGE`), each reason, any notes the role adds, then the rows as a table.
`report_json` is the same report as the one JSON object `status --json` prints, for a
program (the Listensmith Monitor) rather than a person.

`session_lines` is the session-start view: nothing when the role is not installed,
otherwise one line per reason with the home folder as `$HOME`, and one line, never a
traceback, when the check itself fails. `Budget` holds what remains of a time budget
(a session check's is `SESSION_BUDGET_S`), and `budgeted` clamps a host's launchctl and
git calls to it. A time no calendar holds is shown as "out of range" (`shown_time`),
never as raw seconds.

Entry point assumptions: imported only, with the store's `src/` on `sys.path`.
"""

from __future__ import annotations

import dataclasses
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, ClassVar, Final, Protocol, TypeVar

import store_libs  # noqa: F401 - puts launchd_agent on sys.path
import launchd_agent

EXIT_HEALTHY, EXIT_ATTENTION, EXIT_CANNOT_JUDGE = 0, 1, 2
#: The whole time a session check may spend on its blocking calls.
SESSION_BUDGET_S: Final = 20.0
#: The whole time `status --json` may spend on its blocking calls: under the Monitor's
#: 20 s limit on a status command, leaving room for the interpreter's start and the
#: database's queries, which no budget clamps.
JSON_BUDGET_S: Final = 15.0
NEEDS_ATTENTION: Final = "needs attention"
CANNOT_JUDGE: Final = "cannot judge"
#: How the home folder is written in a reason, a row, or a session line.
HOME_TOKEN: Final = "$HOME"
#: How a time no calendar holds is shown.
OUT_OF_RANGE: Final = "out of range"
#: The version of the status JSON object `report_json` builds.
JSON_FORMAT: Final = 1
_VERDICTS: Final = {
    EXIT_HEALTHY: "HEALTHY",
    EXIT_ATTENTION: "NEEDS ATTENTION",
    EXIT_CANNOT_JUDGE: "CANNOT JUDGE",
}

Row = tuple[str, str]


@dataclass(frozen=True)
class Reason:
    """One thing wrong: its kind ("needs attention" or "cannot judge") and its text."""

    kind: str
    text: str


@dataclass(frozen=True)
class StatusReport:
    """What status shows: the rows, then the reasons."""

    rows: tuple[Row, ...]
    reasons: tuple[Reason, ...]

    @property
    def exit_code(self) -> int:
        """2 when any reason cannot judge, else 1 when any needs attention, else 0."""
        kinds = {reason.kind for reason in self.reasons}
        if CANNOT_JUDGE in kinds:
            return EXIT_CANNOT_JUDGE
        return EXIT_ATTENTION if kinds else EXIT_HEALTHY


class Budget:
    """What remains of a time budget, read from a monotonic `clock`; None is unbounded."""

    def __init__(self, clock: Callable[[], float], budget_s: float | None) -> None:
        """Fix the deadline now, `budget_s` from the clock's reading."""
        self.clock = clock
        self.deadline = None if budget_s is None else clock() + budget_s

    def timeout(self, limit: float) -> float:
        """`limit`, clamped to what remains; zero or less once the budget is spent."""
        if self.deadline is None:
            return limit
        return min(limit, self.deadline - self.clock())

    def clamp(self, run: launchd_agent.RunCmd) -> launchd_agent.RunCmd:
        """`run` with each call's timeout clamped; a call with nothing left is not started."""

        def clamped(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            remaining = self.timeout(timeout)
            if remaining <= 0:
                raise subprocess.TimeoutExpired(list(argv), 0)
            return run(argv, remaining)

        return clamped


class Found:
    """The rows and reasons gathered so far."""

    def __init__(self) -> None:
        """Start with no row and no reason."""
        self.rows: list[Row] = []
        self.reasons: list[Reason] = []

    def row(self, label: str, value: str, attention: str | None = None) -> None:
        """Add a row, and a needs-attention reason when `attention` is given."""
        self.rows.append((label, value))
        if attention is not None:
            self.reasons.append(Reason(NEEDS_ATTENTION, attention))

    def report(self) -> StatusReport:
        """Everything found."""
        return StatusReport(tuple(self.rows), tuple(self.reasons))


class ClampableHost(Protocol):
    """A frozen dataclass host whose launchctl and git runner `budgeted` can clamp."""

    __dataclass_fields__: ClassVar[dict[str, Any]]

    @property
    def launchctl(self) -> launchd_agent.Launchctl:
        """The launchctl seam."""

    @property
    def run(self) -> launchd_agent.RunCmd:
        """The bounded command runner."""


HostT = TypeVar("HostT", bound=ClampableHost)


def budgeted(host: HostT, budget: Budget) -> HostT:
    """`host` with its launchctl and git calls clamped to `budget`."""
    launchctl = dataclasses.replace(
        host.launchctl, run=budget.clamp(host.launchctl.run)
    )
    return dataclasses.replace(host, launchctl=launchctl, run=budget.clamp(host.run))


def local_time_text(seconds: int, now: datetime) -> str | None:
    """Epoch `seconds` in `now`'s zone, to the second; None when no calendar holds it.

    A stored integer fits 64 bits, far past the last year a calendar can show, and the
    platform reports such a time as any of three errors.
    """
    try:
        when = datetime.fromtimestamp(seconds, now.tzinfo)
    except (OverflowError, OSError, ValueError):
        return None
    return when.isoformat(timespec="seconds")


def shown_time(seconds: int, now: datetime) -> str:
    """Epoch `seconds` as `local_time_text` gives it, or `OUT_OF_RANGE`."""
    return local_time_text(seconds, now) or OUT_OF_RANGE


def redact_home(text: str, home: Path) -> str:
    """`text` with the home folder written as `HOME_TOKEN`."""
    return text.replace(str(home), HOME_TOKEN)


def format_lines(
    stem: str, report: StatusReport, notes: Sequence[str] = ()
) -> list[str]:
    """What `status` prints: the verdict, each reason, any `notes`, then the rows."""
    code = report.exit_code
    lines = [f"{stem}: {_VERDICTS[code]} (exit {code})"]
    lines += [f"- {reason.kind}: {reason.text}" for reason in report.reasons]
    lines += notes
    lines += ["", "| Item | State |", "| --- | --- |"]
    lines += [f"| {label} | {value} |" for label, value in report.rows]
    return lines


def report_json(report: StatusReport, *, tool: str) -> dict[str, object]:
    """`report` as the status JSON object `status --json` prints, for `tool`.

    The verdict is the one `format_lines` prints, in lower case, so the two forms never
    disagree; the summary is the first reason's text, or the healthy verdict.
    """
    code = report.exit_code
    verdict = _VERDICTS[code].lower()
    reasons = [{"kind": reason.kind, "text": reason.text} for reason in report.reasons]
    return {
        "format": JSON_FORMAT,
        "tool": tool,
        "exit_code": code,
        "verdict": verdict,
        "summary": report.reasons[0].text if report.reasons else verdict,
        "rows": [[label, value] for label, value in report.rows],
        "reasons": reasons,
    }


def session_lines(
    stem: str,
    details: str,
    home: Path,
    *,
    installed: Callable[[], bool],
    gather: Callable[[], StatusReport],
) -> list[str]:
    """One line per reason, home redacted; none when not `installed`; never raises.

    `details` is the command each line points the reader at; `gather` runs the role's
    checks, within `SESSION_BUDGET_S`.
    """
    try:
        if not installed():
            return []
        return [
            redact_home(
                f"{stem}: {reason.kind} -- {reason.text}; details: {details}", home
            )
            for reason in gather().reasons
        ]
    # Broad on purpose: a session check's failure must be one line, never a traceback,
    # and the line names the type alone, so no value a message might hold is printed.
    except Exception as error:  # noqa: BLE001 - reported as the one failure line
        return [f"{stem}: session check failed -- unexpected {type(error).__name__}"]
