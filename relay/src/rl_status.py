"""`status`: the relay's health as rows and reasons, its page addresses, and the session lines.

`gather` checks, in order: the agent's plist (absent is "not installed", exit 2, and
nothing else is asked), the config (absent is "not installed" too; unreadable or refused
cannot be judged, exit 2), the agent, each music root, and the token the scrobbler and
the relay share. Needs attention (exit 1): the agent not loaded, a music root that is not
a folder, the token unreadable. With a config, the report carries the page's two
addresses, `http://<local_name>:<port>/` for the tablet and `http://127.0.0.1:<port>/`
on the Mac itself. The shape is linernotes' `ln_status`, copied rather than imported
because linernotes' checks are linernotes'.

`session_lines` is a session-start hook's view: nothing when the plist is
absent, otherwise one line per reason with the home folder as `$HOME`, and one line,
never a traceback, when the check itself fails. Every git and launchctl call is clamped
to what remains of `SESSION_BUDGET_S`. A reason names a count, a state or a refusal's
own text (which may name a file, the home folder written as `$HOME`), never an artist,
a title or a track.

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

import dataclasses
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import rl_agents
import rl_config
import rl_libs  # noqa: F401 - puts the store and the shared libraries on sys.path
from rl_host import Host

import contract
import launchd_agent
import store_token

EXIT_HEALTHY, EXIT_ATTENTION, EXIT_NOT_INSTALLED = 0, 1, 2
SESSION_BUDGET_S: Final = 20.0
NEEDS_ATTENTION: Final = "needs attention"
CANNOT_JUDGE: Final = "cannot judge"
HOME_TOKEN: Final = "$HOME"
#: The command a session line points the reader at.
DETAILS: Final = f"{contract.DISPATCHER_COMMAND} relay status"
#: The prefix of every line the relay prints about itself.
STEM: Final = "listensmith relay"
#: The loopback address the page answers on the Mac itself.
LOOPBACK: Final = "127.0.0.1"
_VERDICTS: Final = {
    EXIT_HEALTHY: "HEALTHY",
    EXIT_ATTENTION: "NEEDS ATTENTION",
    EXIT_NOT_INSTALLED: "NOT INSTALLED",
}

Row = tuple[str, str]


@dataclass(frozen=True)
class Reason:
    """One thing wrong: its kind ("needs attention" or "cannot judge") and its text."""

    kind: str
    text: str


@dataclass(frozen=True)
class StatusReport:
    """What status shows: the rows, the reasons, and the page's addresses."""

    rows: tuple[Row, ...]
    reasons: tuple[Reason, ...]
    addresses: tuple[str, ...]

    @property
    def exit_code(self) -> int:
        """2 when any reason cannot judge, else 1 when any needs attention, else 0."""
        kinds = {reason.kind for reason in self.reasons}
        if CANNOT_JUDGE in kinds:
            return EXIT_NOT_INSTALLED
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


def budgeted(host: Host, budget: Budget) -> Host:
    """`host` with its git and launchctl calls clamped to `budget`."""
    launchctl = dataclasses.replace(
        host.launchctl, run=budget.clamp(host.launchctl.run)
    )
    return dataclasses.replace(host, launchctl=launchctl, run=budget.clamp(host.run))


def redact_home(text: str, home: Path) -> str:
    """`text` with the home folder written as `$HOME`."""
    return text.replace(str(home), HOME_TOKEN)


def not_installed(rows: tuple[Row, ...], why: str) -> StatusReport:
    """The report of a relay with nothing to judge yet."""
    return StatusReport(rows, (Reason(CANNOT_JUDGE, f"not installed: {why}"),), ())


def page_addresses(config: rl_config.RelayConfig) -> tuple[str, ...]:
    """The page on the tablet, by the `.local` name, and on the Mac, by loopback."""
    return tuple(
        f"http://{host}:{config.port}/" for host in (config.local_name, LOOPBACK)
    )


def check_agent(host: Host) -> tuple[Row, Reason | None]:
    """The agent's row; anything but loaded needs attention."""
    state = launchd_agent.agent_state(host.launchctl, rl_agents.LABEL)
    if state is launchd_agent.AgentState.LOADED:
        return ("agent", state.value), None
    return ("agent", state.value), Reason(
        NEEDS_ATTENTION, f"the agent is {state.value}, not loaded"
    )


def check_roots(
    config: rl_config.RelayConfig, home: Path
) -> tuple[list[Row], Reason | None]:
    """A row per music root, the home written as `$HOME`; one not a folder needs attention."""
    rows = [
        (redact_home(str(root), home), "present" if root.is_dir() else "missing")
        for root in config.roots
    ]
    missing = sum(1 for _root, state in rows if state == "missing")
    if not missing:
        return rows, None
    verb = "is" if missing == 1 else "are"
    total = len(rows)
    return rows, Reason(
        NEEDS_ATTENTION, f"{missing} of {total} music roots {verb} missing"
    )


def check_token(host: Host) -> tuple[Row, Reason | None]:
    """The token's row; one that cannot be read needs attention, the home redacted."""
    try:
        store_token.read_token(store_token.token_path(host.home), uid=host.uid)
    except store_token.TokenError as error:
        text = redact_home(str(error), host.home)
        return ("token", "unreadable"), Reason(
            NEEDS_ATTENTION, f"the token cannot be read: {text}"
        )
    return ("token", "readable"), None


def gather(host: Host, *, budget_s: float | None = None) -> StatusReport:
    """Every check, each adding a row and, when wrong, a reason."""
    if not rl_agents.plist_path(host.home).exists():
        return not_installed((("agent", "not installed"),), "no agent plist")
    host = budgeted(host, Budget(host.launchctl.clock, budget_s))
    try:
        config = rl_config.load_config(host.home, host.run)
    except rl_config.RelayConfigError as error:
        text = redact_home(str(error), host.home)
        reason = Reason(CANNOT_JUDGE, f"the config cannot be read: {text}")
        return StatusReport((("config", "unreadable"),), (reason,), ())
    if config is None:
        return not_installed((("config", "absent"),), f"no {rl_config.CONFIG_NAME}")
    agent_row, agent_reason = check_agent(host)
    root_rows, root_reason = check_roots(config, host.home)
    token_row, token_reason = check_token(host)
    rows = (agent_row, ("port", str(config.port)), *root_rows, token_row)
    found = (agent_reason, root_reason, token_reason)
    reasons = tuple(reason for reason in found if reason is not None)
    return StatusReport(rows, reasons, page_addresses(config))


def format_lines(report: StatusReport) -> list[str]:
    """What `status` prints: the verdict, each reason, the addresses, then the rows."""
    code = report.exit_code
    lines = [f"{STEM}: {_VERDICTS[code]} (exit {code})"]
    lines += [f"- {reason.kind}: {reason.text}" for reason in report.reasons]
    lines += [f"page: {address}" for address in report.addresses]
    lines += ["", "| Item | State |", "| --- | --- |"]
    lines += [f"| {label} | {value} |" for label, value in report.rows]
    return lines


def session_lines(host: Host) -> list[str]:
    """One line per reason, home redacted; none when not installed; never raises."""
    try:
        if not rl_agents.plist_path(host.home).exists():
            return []
        report = gather(host, budget_s=SESSION_BUDGET_S)
        return [
            redact_home(
                f"{STEM}: {reason.kind} -- {reason.text}; details: {DETAILS}", host.home
            )
            for reason in report.reasons
        ]
    # Broad on purpose: a hook's failure must be one line, never a traceback, and the
    # line names the type alone, so no value a message might hold is ever printed.
    except Exception as error:  # noqa: BLE001 - reported as the one failure line
        return [f"{STEM}: session check failed -- unexpected {type(error).__name__}"]
