"""`status`: the relay's health as rows and reasons, its page addresses, and the session lines.

`gather` checks, in order: the agent's plist (absent is "not installed", which cannot be
judged, exit 2, and nothing else is asked), the config (absent is "not installed" too;
unreadable or refused cannot be judged, exit 2), the agent, the app it runs, each music
root, and the token the scrobbler and the relay share. Needs attention (exit 1): the
agent not loaded, a plist that cannot be read or whose program is not Listensmith
Relay.app's executable, an app that is missing, a music root that is not a folder, the
token unreadable. With a config, the report
carries a `bind` row (the config's address, or every interface) and the page's addresses:
`http://<local_name>:<port>/` for the tablet and `http://127.0.0.1:<port>/` on the Mac
itself when it binds every interface, and only the bound address otherwise, which the
config holds to loopback. The report's frame (its reasons, exit
codes, lines and budget) is the store's `store_report`; this module holds the relay's
checks. `report_json` is the report as `status --json` prints it, each address a
`page` row after the others.

`session_lines` is a session-start hook's view: nothing when the plist is
absent, otherwise one line per reason with the home folder as `$HOME`, and one line,
never a traceback, when the check itself fails. Every git and launchctl call is clamped
to what remains of `SESSION_BUDGET_S`. A reason names a count, a state or a refusal's
own text (which may name a file, the home folder written as `$HOME`), never an artist,
a title or a track.

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

import enum
import http.client
import json
import plistlib
from dataclasses import dataclass
from datetime import datetime
from http import HTTPStatus
from pathlib import Path
from typing import Final
from xml.parsers.expat import ExpatError

import rl_agents
import rl_app
import rl_clients
import rl_config
import rl_files
import rl_libs  # noqa: F401 - puts the store and the shared libraries on sys.path
import rl_routes
import rl_win_agent
from rl_host import Host

import agent_scheduler
import app_location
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
#: What a reason about the app tells the reader to run.
REINSTALL: Final = f"run `{contract.DISPATCHER_COMMAND} relay install` again"
#: What the Monitor's reader, who is never sent to a terminal, is told instead.
REINSTALL_PLAIN: Final = "Claude can reinstall the relay on request"
#: The same of an earlier copy of the app.
LEGACY_PLAIN: Final = (
    "an earlier copy of Listensmith Relay.app remains in its old folder; Claude can "
    "look into it and retire it on request"
)
#: The relay's name in the status JSON object `status --json` prints.
JSON_TOOL: Final = "relay"
#: The label each page address takes as a row of that object.
PAGE_ROW: Final = "page"
#: The label each music root takes as a status row.
MUSIC_ROOT_ROW: Final = "music root"
#: The `bind` row's value when the config names no address.
EVERY_INTERFACE_ROW: Final = "every interface"
#: Per-try timeout schedule for the Windows loopback health probe.
PROBE_TIMEOUT_S: Final = 2.0
PROBE_TIMEOUTS_S: Final = (PROBE_TIMEOUT_S, 2 * PROBE_TIMEOUT_S, 4 * PROBE_TIMEOUT_S)
FIRST_TRY_FLOOR_S: Final = 1.0
MAX_PROBE_BYTES: Final = 64 * 1024
MAX_PLIST_BYTES: Final = 64 * 1024
_RELAY_STATES: Final = frozenset({"idle", "playing", "paused", "stale"})


class Answer(enum.Enum):
    """What the loopback probe heard on the relay's port."""

    SILENT = "no answer"
    LATE = "no answer in time"
    RELAY = "the relay's /now response"
    OTHER = "an answer that is not the relay's"


def fetch_now(port: int, timeout: float) -> tuple[Answer, dict[str, object] | None]:
    """Probe `GET /now` on `127.0.0.1:<port>` with bounded `timeout`, returning JSON if valid."""
    connection = http.client.HTTPConnection(LOOPBACK, port, timeout=timeout)
    try:
        connection.request(
            "GET", rl_routes.NOW_PATH, headers={"Host": f"{LOOPBACK}:{port}"}
        )
        response = connection.getresponse()
        body = response.read(MAX_PROBE_BYTES)
    except TimeoutError:
        return Answer.LATE, None
    except (OSError, http.client.HTTPException):
        return Answer.SILENT, None
    finally:
        connection.close()
    if response.status != HTTPStatus.OK:
        return Answer.OTHER, None
    try:
        document = json.loads(body)
    except (ValueError, RecursionError):
        return Answer.OTHER, None
    is_relay = isinstance(document, dict) and document.get("state") in _RELAY_STATES
    return (Answer.RELAY, document) if is_relay else (Answer.OTHER, None)


def probe(port: int, timeout: float) -> Answer:
    """Probe `GET /now` on `127.0.0.1:<port>` with bounded `timeout`."""
    return fetch_now(port, timeout)[0]


def clients_row(
    port: int, budget: store_report.Budget, now: datetime
) -> store_report.Row | None:
    """The `clients` row from a live loopback `/now` probe, or None if unreachable/absent."""
    wait = budget.timeout(PROBE_TIMEOUT_S)
    if wait <= 0:
        return None
    answer, document = fetch_now(port, wait)
    if answer is not Answer.RELAY or document is None:
        return None
    formatted = rl_clients.format_clients_seen(document.get("clients_seen"), now)
    return None if formatted is None else ("clients", formatted)


def probe_patiently(port: int, budget: store_report.Budget) -> Answer:
    """`probe`, retried at each of `PROBE_TIMEOUTS_S` while it is late and budget remains."""
    first, *retries = PROBE_TIMEOUTS_S
    answer = probe(port, max(budget.timeout(first), FIRST_TRY_FLOOR_S))
    for limit in retries:
        wait = budget.timeout(limit)
        if answer is not Answer.LATE or wait <= 0:
            break
        answer = probe(port, wait)
    return answer


@dataclass(frozen=True)
class StatusReport(store_report.StatusReport):
    """What status shows: the rows, the reasons, and the page's addresses."""

    addresses: tuple[str, ...]


def not_installed(
    rows: tuple[store_report.Row, ...], why: str
) -> StatusReport:  # pragma: only-on posix
    """The report of a relay with nothing to judge yet."""
    return StatusReport(
        rows,
        (store_report.Reason(store_report.CANNOT_JUDGE, f"not installed: {why}"),),
        (),
    )


def page_hosts(
    config: rl_config.RelayConfig,
) -> tuple[str, ...]:  # pragma: only-on posix
    """The hosts the page answers on, given where the relay listens."""
    if config.bind == rl_config.EVERY_INTERFACE:
        if config.local_name is None:
            return (LOOPBACK,)
        return (config.local_name, LOOPBACK)
    # The config holds `127.0.0.1` alone (`rl_config.loopback_bind`): this Mac alone.
    return (config.bind,)


def page_addresses(
    config: rl_config.RelayConfig,
) -> tuple[str, ...]:  # pragma: only-on posix
    """The page on the tablet, by the `.local` name, and on the Mac, where each answers."""
    return tuple(f"http://{host}:{config.port}/" for host in page_hosts(config))


def bind_row(
    config: rl_config.RelayConfig,
) -> store_report.Row:  # pragma: only-on posix
    """The `bind` row: the one address the relay listens on, or every interface."""
    return ("bind", config.bind or EVERY_INTERFACE_ROW)


def check_agent(
    host: Host,
) -> tuple[store_report.Row, store_report.Reason | None]:  # pragma: only-on posix
    """The agent's row, and a reason for anything but loaded."""
    reading = launchd_agent.print_service(host.launchctl, rl_agents.LABEL)
    reason = store_report.agent_reason("agent", reading)
    return ("agent", reading.state.value), reason


def plist_program(plist_path: Path) -> str | None:  # pragma: only-on posix
    """The first ProgramArguments entry of the plist at `plist_path`, or None for none.

    A plist that cannot be read or parsed raises OSError, ValueError, or, for malformed
    XML, ExpatError; one that is not
    a dictionary, or whose ProgramArguments is not a list opening with a string, has none.
    """
    raw = rl_files.read_regular_capped(plist_path, MAX_PLIST_BYTES)
    if raw is None:
        raise OSError(f"cannot read agent plist within {MAX_PLIST_BYTES} bytes")
    document = plistlib.loads(raw)
    arguments = document.get("ProgramArguments") if isinstance(document, dict) else None
    if isinstance(arguments, list) and arguments and isinstance(arguments[0], str):
        return arguments[0]
    return None


def reinstall_reason(
    problem: str, *, partial: bool = False
) -> store_report.Reason:  # pragma: only-on posix
    """The attention reason for `problem`, which a reinstall cures."""
    return store_report.MonitorReason(
        store_report.NEEDS_ATTENTION,
        f"{problem}; {REINSTALL}",
        partial=partial,
        plain=f"{problem}; {REINSTALL_PLAIN}",
    )


def check_app(
    host: Host,
) -> tuple[store_report.Row, store_report.Reason | None]:  # pragma: only-on posix
    """The app's row: the agent must run Listensmith Relay.app's executable, installed."""
    executable = rl_app.app_executable(host.home)
    try:
        program = plist_program(rl_agents.plist_path(host.home))
    except (OSError, ValueError, ExpatError) as error:
        return ("app", "unknown"), reinstall_reason(
            f"the agent's plist cannot be read ({type(error).__name__})", partial=True
        )
    if program != str(executable):
        return ("app", "not run by the agent"), reinstall_reason(
            "the agent does not run Listensmith Relay.app"
        )
    if not executable.is_file():
        return ("app", "missing"), reinstall_reason("Listensmith Relay.app is missing")
    return ("app", "present"), None


def check_legacy(home: Path) -> store_report.Reason | None:  # pragma: only-on posix
    """An attention reason when an earlier app copy remains in `relay_dir`, else None."""
    reason = app_location.legacy_reason(
        rl_app.legacy_path(home),
        rl_app.APP.bundle_id,
        app_location.agent_plists(rl_app.launch_agents_dir(home)),
    )
    if reason is None:
        return None
    return store_report.MonitorReason(
        store_report.NEEDS_ATTENTION,
        store_report.redact_home(reason, home),
        plain=LEGACY_PLAIN,
    )


def check_roots(  # pragma: only-on posix
    config: rl_config.RelayConfig, home: Path
) -> tuple[list[store_report.Row], store_report.Reason | None]:
    """A row per music root, the home written as `$HOME`; one not a folder needs attention."""
    rows: list[store_report.Row] = []
    missing = 0
    for root in config.roots:
        state = "present" if root.is_dir() else "missing"
        if state == "missing":
            missing += 1
        redacted = store_report.redact_home(str(root), home)
        rows.append((MUSIC_ROOT_ROW, f"{redacted} ({state})"))
    if not missing:
        return rows, None
    verb = "is" if missing == 1 else "are"
    total = len(rows)
    return rows, store_report.Reason(
        store_report.NEEDS_ATTENTION, f"{missing} of {total} music roots {verb} missing"
    )


def check_token(
    host: Host,
) -> tuple[store_report.Row, store_report.Reason | None]:  # pragma: only-on posix
    """The token's row; one that cannot be read needs attention, the home redacted."""
    try:
        store_token.read_token(store_token.token_path(host.home), uid=host.uid)
    except store_token.TokenError as error:
        text = store_report.redact_home(str(error), host.home)
        return ("token", "unreadable"), store_report.Reason(
            store_report.NEEDS_ATTENTION, f"the token cannot be read: {text}"
        )
    return ("token", "readable"), None


def read_config(
    host: Host,
) -> tuple[
    rl_config.RelayConfig | None, store_report.Reason | None
]:  # pragma: only-on posix
    """The config, and a late reason when git was too slow to check it.

    Such a config still says what to ask, every value but its folder's place checked, so
    the checks after it run as ever. RelayConfigError when it cannot be read or is refused.
    """
    try:
        return rl_config.load_config(host.home, host.run), None
    except rl_config.RelayConfigTimeout as error:
        text = store_report.redact_home(str(error), host.home)
        why = f"the config was not checked: {text}"
        reason = store_report.Reason(store_report.CANNOT_JUDGE, why, timed_out=True)
        return rl_config.read_config_file(host.home), reason


def _check_windows_server(
    config: rl_config.RelayConfig,
    budget: store_report.Budget,
    *,
    task_state: str,
) -> tuple[store_report.Row, store_report.Reason | None]:
    """Probe the configured loopback port on Windows without calling launchctl."""
    where = f"{LOOPBACK}:{config.port}"
    answer = probe_patiently(config.port, budget)
    if answer is Answer.RELAY:
        return ("server", f"running on {where}"), None
    if answer is Answer.SILENT:
        if task_state == "disabled":
            return ("server", "stopped"), None
        return ("server", "stopped"), store_report.Reason(
            store_report.NEEDS_ATTENTION, f"the server is not running on {where}"
        )
    if answer is Answer.LATE:
        return ("server", answer.value), store_report.Reason(
            store_report.CANNOT_JUDGE,
            f"the server on {where} did not answer in time",
            timed_out=True,
        )
    return ("server", "answers, not as the relay"), store_report.Reason(
        store_report.NEEDS_ATTENTION,
        f"something answers on {where}, but not as the relay does",
    )


def _gather_windows(
    host: Host,
    *,
    budget_s: float | None = None,
    scheduler: agent_scheduler.Scheduler | None = None,
) -> StatusReport:
    """Windows status: task state, config (or loopback defaults), HTTP probe, and roots."""
    budget = store_report.Budget(host.launchctl.clock, budget_s)
    host = store_report.budgeted(host, budget)
    try:
        config, late_reason = read_config(host)
    except rl_config.RelayConfigError as error:
        text = store_report.redact_home(str(error), host.home)
        reason = store_report.Reason(
            store_report.CANNOT_JUDGE, f"the config cannot be read: {text}"
        )
        return StatusReport((("config", "unreadable"),), (reason,), ())
    if config is None:
        config = rl_config.default_serve_config()
    task_state = rl_win_agent.read_windows_task_state(host, scheduler=scheduler)
    server_row, server_reason = _check_windows_server(
        config, budget, task_state=task_state
    )
    root_rows, root_reason = check_roots(config, host.home)
    now = datetime.fromtimestamp(host.clock()).astimezone()
    live_clients = clients_row(config.port, budget, now)
    extra = (live_clients,) if live_clients is not None else ()
    rows = (
        ("task", task_state),
        server_row,
        ("port", str(config.port)),
        bind_row(config),
        *root_rows,
        *extra,
    )
    found = (late_reason, server_reason, root_reason)
    reasons = tuple(reason for reason in found if reason is not None)
    return StatusReport(rows, reasons, page_addresses(config))


def gather(
    host: Host,
    *,
    budget_s: float | None = None,
    scheduler: agent_scheduler.Scheduler | None = None,
) -> StatusReport:  # pragma: only-on posix
    """Every check, each adding a row and, when wrong, a reason."""
    if host.platform == "win32":
        return _gather_windows(host, budget_s=budget_s, scheduler=scheduler)
    if not rl_agents.plist_path(host.home).exists():
        return not_installed((("agent", "not installed"),), "no agent plist")
    budget = store_report.Budget(host.launchctl.clock, budget_s)
    host = store_report.budgeted(host, budget)
    try:
        config, late_reason = read_config(host)
    except rl_config.RelayConfigError as error:
        text = store_report.redact_home(str(error), host.home)
        reason = store_report.Reason(
            store_report.CANNOT_JUDGE, f"the config cannot be read: {text}"
        )
        return StatusReport((("config", "unreadable"),), (reason,), ())
    if config is None:
        return not_installed((("config", "absent"),), f"no {rl_config.CONFIG_NAME}")
    agent_row, agent_reason = check_agent(host)
    app_row, app_reason = check_app(host)
    legacy_reason = check_legacy(host.home)
    root_rows, root_reason = check_roots(config, host.home)
    token_row, token_reason = check_token(host)
    port_row = ("port", str(config.port))
    now = datetime.fromtimestamp(host.clock()).astimezone()
    live_clients = clients_row(config.port, budget, now)
    extra = (live_clients,) if live_clients is not None else ()
    rows = (
        agent_row,
        app_row,
        port_row,
        bind_row(config),
        *root_rows,
        token_row,
        *extra,
    )
    found = (
        late_reason,
        agent_reason,
        app_reason,
        legacy_reason,
        root_reason,
        token_reason,
    )
    reasons = tuple(reason for reason in found if reason is not None)
    return StatusReport(rows, reasons, page_addresses(config))


def format_lines(report: StatusReport) -> list[str]:  # pragma: only-on posix
    """What `status` prints: the verdict, each reason, the addresses, then the rows."""
    notes = [f"page: {address}" for address in report.addresses]
    return store_report.format_lines(STEM, report, notes)


def report_json(
    report: StatusReport,
) -> dict[str, object]:  # pragma: only-on posix
    """The status JSON object, the page's addresses after the rows as `page` rows."""
    pages = tuple((PAGE_ROW, address) for address in report.addresses)
    framed = store_report.StatusReport((*report.rows, *pages), report.reasons)
    return store_report.report_json(framed, tool=JSON_TOOL)


def session_lines(host: Host) -> list[str]:  # pragma: only-on posix
    """One line per reason, home redacted; none when not installed; never raises."""
    return store_report.session_lines(
        STEM,
        DETAILS,
        host.home,
        installed=lambda: (
            host.platform == "win32" or rl_agents.plist_path(host.home).exists()
        ),
        gather=lambda: gather(
            store_report.session_host(host), budget_s=store_report.SESSION_BUDGET_S
        ),
    )
