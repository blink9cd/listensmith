"""`status`: the relay's health as rows and reasons, its page addresses, and the session lines.

`gather` checks, in order: the agent's plist (absent is "not installed", which cannot be
judged, exit 2, and nothing else is asked), the config (absent is "not installed" too;
unreadable or refused cannot be judged, exit 2), the agent, each music root, and the
token the scrobbler and the relay share. Needs attention (exit 1): the agent not loaded,
a music root that is not a folder, the token unreadable. With a config, the report
carries the page's two addresses, `http://<local_name>:<port>/` for the tablet and
`http://127.0.0.1:<port>/` on the Mac itself. The report's frame (its reasons, exit
codes, lines and budget) is the store's `store_report`; this module holds the relay's
checks.

`session_lines` is a session-start hook's view: nothing when the plist is
absent, otherwise one line per reason with the home folder as `$HOME`, and one line,
never a traceback, when the check itself fails. Every git and launchctl call is clamped
to what remains of `SESSION_BUDGET_S`. A reason names a count, a state or a refusal's
own text (which may name a file, the home folder written as `$HOME`), never an artist,
a title or a track.

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final

import rl_agents
import rl_config
import rl_libs  # noqa: F401 - puts the store and the shared libraries on sys.path
from rl_host import Host

import contract
import launchd_agent
import store_report
import store_token

#: The command a session line points the reader at.
DETAILS: Final = f"{contract.DISPATCHER_COMMAND} relay status"
#: The prefix of every line the relay prints about itself.
STEM: Final = "listensmith relay"
#: The loopback address the page answers on the Mac itself.
LOOPBACK: Final = "127.0.0.1"


@dataclass(frozen=True)
class StatusReport(store_report.StatusReport):
    """What status shows: the rows, the reasons, and the page's addresses."""

    addresses: tuple[str, ...]


def not_installed(rows: tuple[store_report.Row, ...], why: str) -> StatusReport:
    """The report of a relay with nothing to judge yet."""
    return StatusReport(
        rows,
        (store_report.Reason(store_report.CANNOT_JUDGE, f"not installed: {why}"),),
        (),
    )


def page_addresses(config: rl_config.RelayConfig) -> tuple[str, ...]:
    """The page on the tablet, by the `.local` name, and on the Mac, by loopback."""
    return tuple(
        f"http://{host}:{config.port}/" for host in (config.local_name, LOOPBACK)
    )


def check_agent(host: Host) -> tuple[store_report.Row, store_report.Reason | None]:
    """The agent's row; anything but loaded needs attention."""
    state = launchd_agent.agent_state(host.launchctl, rl_agents.LABEL)
    if state is launchd_agent.AgentState.LOADED:
        return ("agent", state.value), None
    return ("agent", state.value), store_report.Reason(
        store_report.NEEDS_ATTENTION, f"the agent is {state.value}, not loaded"
    )


def check_roots(
    config: rl_config.RelayConfig, home: Path
) -> tuple[list[store_report.Row], store_report.Reason | None]:
    """A row per music root, the home written as `$HOME`; one not a folder needs attention."""
    rows = [
        (
            store_report.redact_home(str(root), home),
            "present" if root.is_dir() else "missing",
        )
        for root in config.roots
    ]
    missing = sum(1 for _root, state in rows if state == "missing")
    if not missing:
        return rows, None
    verb = "is" if missing == 1 else "are"
    total = len(rows)
    return rows, store_report.Reason(
        store_report.NEEDS_ATTENTION, f"{missing} of {total} music roots {verb} missing"
    )


def check_token(host: Host) -> tuple[store_report.Row, store_report.Reason | None]:
    """The token's row; one that cannot be read needs attention, the home redacted."""
    try:
        store_token.read_token(store_token.token_path(host.home), uid=host.uid)
    except store_token.TokenError as error:
        text = store_report.redact_home(str(error), host.home)
        return ("token", "unreadable"), store_report.Reason(
            store_report.NEEDS_ATTENTION, f"the token cannot be read: {text}"
        )
    return ("token", "readable"), None


def gather(host: Host, *, budget_s: float | None = None) -> StatusReport:
    """Every check, each adding a row and, when wrong, a reason."""
    if not rl_agents.plist_path(host.home).exists():
        return not_installed((("agent", "not installed"),), "no agent plist")
    budget = store_report.Budget(host.launchctl.clock, budget_s)
    host = store_report.budgeted(host, budget)
    try:
        config = rl_config.load_config(host.home, host.run)
    except rl_config.RelayConfigError as error:
        text = store_report.redact_home(str(error), host.home)
        reason = store_report.Reason(
            store_report.CANNOT_JUDGE, f"the config cannot be read: {text}"
        )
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
    notes = [f"page: {address}" for address in report.addresses]
    return store_report.format_lines(STEM, report, notes)


def session_lines(host: Host) -> list[str]:
    """One line per reason, home redacted; none when not installed; never raises."""
    return store_report.session_lines(
        STEM,
        DETAILS,
        host.home,
        installed=lambda: rl_agents.plist_path(host.home).exists(),
        gather=lambda: gather(host, budget_s=store_report.SESSION_BUDGET_S),
    )
