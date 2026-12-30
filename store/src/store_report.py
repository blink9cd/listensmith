"""The status report frame: what every listensmith `status` shares, each role's checks apart.

A role's `status` gathers rows and reasons with checks of its own; this module holds the
rest, in one copy. A `Reason` is "needs attention" or "cannot judge", and a report's exit
code follows its worst reason: 2 when any cannot judge, else 1 when any needs attention,
else 0. A reason marked `timed_out` says only that a check was slow: any other reason
decides the code without it, and alone it gives 75 (`EXIT_TIMED_OUT`). The reason, that
rule, and the choice of summary are the shared `status_report`'s. `format_lines` prints
the verdict (`HEALTHY`, `NEEDS ATTENTION` or `CANNOT JUDGE`), each reason, any notes the
role adds, then the rows as a table.
`report_json` is the same report as the one JSON object `status --json` prints, for a
program (the Listensmith Monitor) rather than a person, with `"timed_out": true` on
each late reason, and what a `MonitorReason` adds for that program.

`session_lines` is the session-start view: nothing when the role is not installed,
otherwise one line per reason with the home folder as `$HOME`, and one line, never a
traceback, when the check itself fails. `Budget` holds what remains of a time budget
(a session check's is `SESSION_BUDGET_S`), and `budgeted` clamps a host's launchctl and
git calls to it, each launchctl call to `BUDGETED_CALL_TIMEOUT_S` too, so one that hangs
leaves the later checks their time. `session_host` gives each the short session limit. A time no calendar holds is shown as "out of range" (`shown_time`),
never as raw seconds.

Entry point assumptions: imported only, with the store's `src/` on `sys.path`.
"""

from __future__ import annotations

import dataclasses
import json
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, ClassVar, Final, Protocol, TypeVar

import store_libs  # noqa: F401 - puts launchd_agent and status_report on sys.path
import launchd_agent
import status_report

# One reason, one set of kinds and codes, for every role and the menu-bar kit alike: a
# kit reason joins a report as it is, so no copy can drop its timeout mark.
from status_report import CANNOT_JUDGE as CANNOT_JUDGE
from status_report import EXIT_ATTENTION as EXIT_ATTENTION
from status_report import EXIT_CANNOT_JUDGE as EXIT_CANNOT_JUDGE
from status_report import EXIT_HEALTHY as EXIT_HEALTHY
from status_report import EXIT_TIMED_OUT as EXIT_TIMED_OUT
from status_report import NEEDS_ATTENTION as NEEDS_ATTENTION
from status_report import Reason as Reason
from status_report import Row as Row

#: The whole time a session check may spend on its blocking calls.
SESSION_BUDGET_S: Final = 20.0
#: The most one launchctl call may take of any budget. launchd_agent's own limit is longer
#: than a whole budget, so without this one hung call would leave every later check unasked,
#: and a dead server would read as a slow one.
BUDGETED_CALL_TIMEOUT_S: Final = 10.0
#: The whole time `status --json` may spend on its blocking calls. It holds every role's
#: calls at their limits: for the store, two launchctl calls of `BUDGETED_CALL_TIMEOUT_S`,
#: the server probe's 14 s, and the 2 s wait for the database (36 s in all); for the relay,
#: one git call of `GIT_TIMEOUT_S` and one launchctl call (25 s in all). A test in each role
#: holds its sum. It is under the Monitor's and the relay's 60 s limit on a status command,
#: leaving room for the interpreter's start and the database's queries, which no budget clamps.
JSON_BUDGET_S: Final = 48.0
#: How the home folder is written in a reason, a row, or a session line.
HOME_TOKEN: Final = "$HOME"
#: How a time no calendar holds is shown.
OUT_OF_RANGE: Final = "out of range"


@dataclass(frozen=True)
class MonitorReason(Reason):
    """A reason with what only the Monitor, which reads the JSON, needs to be told."""

    #: Names the failure where the text moves by itself: a new failure changes it, and the
    #: same one never does. The Monitor's Acknowledge compares it.
    cause: str = ""
    #: In place of `cause`, one for each thing wrong, where the reason speaks for several: the
    #: failure is a new one while any of them is new.
    causes: tuple[str, ...] = ()
    #: Whether checks were left out because of this, so that what they would have found
    #: has not recovered.
    partial: bool = False
    #: The text the JSON carries where the reason's own names a command: the Monitor's
    #: reader is never sent to a terminal.
    plain: str = ""

    def told(self) -> dict[str, object]:
        """The keys this adds to its reason in the JSON, each only where it is set."""
        made: dict[str, object] = {
            "cause": self.cause,
            "causes": list(self.causes),
            "partial": self.partial,
        }
        return {key: value for key, value in made.items() if value}


@dataclass(frozen=True)
class StatusReport:
    """What status shows: the rows, then the reasons."""

    rows: tuple[Row, ...]
    reasons: tuple[Reason, ...]
    #: The causes of what is still wrong but needs nothing now, as a failed lookup waiting for
    #: its retry. Only the JSON tells them, so that none is taken to have recovered.
    #: By keyword only, so that a role's own report may add fields after `reasons`.
    standing: tuple[str, ...] = dataclasses.field(default=(), kw_only=True)

    @property
    def exit_code(self) -> int:
        """`status_report`'s code: 2, 1, or 0, or 75 when only timeouts are wrong."""
        return self.framed("").exit_code

    def framed(self, tool: str) -> status_report.StatusReport:
        """This report as the shared library's, for the role called `tool`."""
        return status_report.StatusReport(tool, self.rows, self.reasons)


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
        self.standing: list[str] = []

    def row(
        self, label: str, value: str, attention: str | Reason | None = None
    ) -> None:
        """Add a row, and a reason when `attention` is given: a text needs attention."""
        self.rows.append((label, value))
        if isinstance(attention, str):
            attention = Reason(NEEDS_ATTENTION, attention)
        if attention is not None:
            self.reasons.append(attention)

    def late(self, label: str, value: str, why: str) -> None:
        """Add a row whose check ran out of time, and its marked cannot-judge reason."""
        self.rows.append((label, value))
        self.reasons.append(Reason(CANNOT_JUDGE, why, timed_out=True))

    def agent(self, name: str, reading: launchd_agent.ServicePrint) -> None:
        """Add the row of the agent called `name`, and `agent_reason`'s reason if any."""
        self.rows.append((name, reading.state.value))
        reason = agent_reason(name, reading)
        if reason is not None:
            self.reasons.append(reason)

    def report(self) -> StatusReport:
        """Everything found."""
        return StatusReport(
            tuple(self.rows), tuple(self.reasons), standing=tuple(self.standing)
        )


class LaunchctlHost(Protocol):
    """A frozen dataclass host whose launchctl `session_host` can cap."""

    __dataclass_fields__: ClassVar[dict[str, Any]]

    @property
    def launchctl(self) -> launchd_agent.Launchctl:
        """The launchctl seam."""


class ClampableHost(LaunchctlHost, Protocol):
    """A host whose launchctl and git runner `budgeted` can clamp."""

    @property
    def run(self) -> launchd_agent.RunCmd:
        """The bounded command runner."""


HostT = TypeVar("HostT", bound=ClampableHost)
LaunchctlHostT = TypeVar("LaunchctlHostT", bound=LaunchctlHost)


def session_host(host: LaunchctlHostT) -> LaunchctlHostT:
    """`host` for a session check: no launchctl call may take the whole session budget."""
    limit = launchd_agent.SESSION_CALL_TIMEOUT_S
    return dataclasses.replace(
        host, launchctl=launchd_agent.capped(host.launchctl, limit)
    )


def agent_reason(name: str, reading: launchd_agent.ServicePrint) -> Reason | None:
    """Why the agent called `name` is not fine, from its `launchctl print`; None if loaded.

    A call that ran out of time, or that a spent budget refused, says nothing about the
    agent, so it cannot be judged and is marked `timed_out`; any other answer but loaded
    needs attention.
    """
    if reading.state is launchd_agent.AgentState.LOADED:
        return None
    if reading.timed_out:
        why = f"the {name} was not checked: launchctl ran out of time"
        return Reason(CANNOT_JUDGE, why, timed_out=True)
    return Reason(NEEDS_ATTENTION, f"the {name} is {reading.state.value}, not loaded")


def budgeted_launchctl(
    ctl: launchd_agent.Launchctl, budget: Budget
) -> launchd_agent.Launchctl:
    """`ctl` with each call clamped to `budget`, and to its own share of a bounded one.

    An unbounded budget changes nothing: plain `status` waits launchd_agent's full limit.
    """
    if budget.deadline is None:
        return ctl
    clamped = dataclasses.replace(ctl, run=budget.clamp(ctl.run))
    return launchd_agent.capped(clamped, BUDGETED_CALL_TIMEOUT_S)


def budgeted(host: HostT, budget: Budget) -> HostT:
    """`host` with its launchctl (`budgeted_launchctl`) and git calls held to `budget`."""
    launchctl = budgeted_launchctl(host.launchctl, budget)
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
    framed = report.framed(stem)
    lines = [f"{stem}: {framed.verdict.upper()} (exit {framed.exit_code})"]
    lines += [f"- {reason.kind}: {reason.text}" for reason in report.reasons]
    lines += notes
    lines += ["", "| Item | State |", "| --- | --- |"]
    lines += [f"| {label} | {value} |" for label, value in report.rows]
    return lines


def report_json(report: StatusReport, *, tool: str) -> dict[str, object]:
    """`report` as the status JSON object `status --json` prints, for `tool`.

    What still stands though it needs nothing now is added only where there is any.
    """
    made = framed_json(report.framed(tool))
    return made | ({"standing": list(report.standing)} if report.standing else {})


def framed_json(report: status_report.StatusReport) -> dict[str, object]:
    """The shared library's JSON object for `report`, each late reason marked.

    The verdict is the one `format_lines` prints, in lower case, so the two forms never
    disagree; the summary is the first reason that decided the exit code. The mark is
    added only where true, so a report with nothing late reads as it always has. A
    `MonitorReason` gives its plain text, in the summary too, and the keys it adds.
    """
    reasons = tuple(_plainly(reason) for reason in report.reasons)
    plain = dataclasses.replace(report, reasons=reasons)
    made: dict[str, object] = json.loads(status_report.report_json(plain))
    made["reasons"] = [
        {"kind": reason.kind, "text": reason.text}
        | ({"timed_out": True} if reason.timed_out else {})
        | (reason.told() if isinstance(reason, MonitorReason) else {})
        for reason in reasons
    ]
    return made


def _plainly(reason: Reason) -> Reason:
    """`reason` with the text the JSON carries."""
    if isinstance(reason, MonitorReason) and reason.plain:
        return dataclasses.replace(reason, text=reason.plain)
    return reason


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
