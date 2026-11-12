"""`status`: the store's health as rows and reasons, and the session-start lines.

`gather_status` checks, in order: the server plist (absent is "not installed", exit 2,
and nothing else is asked), the config, the server agent, the token, the server's
answer to `GET /1/validate-token`, the export destination, the export agent, the
last successful export, and the database. Each check adds a row and, when something is
wrong, a reason. The server probe never sends the real token: whatever holds the port
is sent `PROBE_TOKEN`, which no token file can hold, and the store's well-formed refusal
of it (`valid: false`) is what "the server answers" means; a 503 is the store, busy.
The database's counts are rows only: until the scrobbler exists an empty store is
healthy. The database is opened read-only through a `mode=ro` URI, so status never
creates, migrates or writes it.

`session_lines` is the quiet form, for a hook run at session start: nothing when the server
plist is absent, otherwise one line per reason with the home folder as `$HOME`, and one
line, never a traceback, when the check itself fails. Every launchctl and git call, the
server probe, and the database's wait for a lock are clamped to what remains of
`SESSION_BUDGET_S` (`Budget`); the database's queries, once it is open, are not, so on a
large store the hook's own timeout is the last bound. A reason never holds a listen's
content.

Entry point assumptions: imported by the store's modules, with `src/` on `sys.path`.
"""

from __future__ import annotations

import dataclasses
import enum
import http.client
import json
import sqlite3
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from http import HTTPStatus
from pathlib import Path
from typing import Final

import store_libs  # noqa: F401 - puts the contract and launchd_agent on sys.path
import contract
import launchd_agent
import store_agents
import store_config
import store_count
import store_export
import store_server
import store_token
from store_config import ConfigError, StoreConfig
from store_host import Host

EXIT_HEALTHY, EXIT_ATTENTION, EXIT_CANNOT_JUDGE = 0, 1, 2
EXPORT_STALE_HOURS: Final = 48
SESSION_BUDGET_S: Final = 20.0
#: The bound on the server probe and on waiting for the database.
PROBE_TIMEOUT_S: Final = 2.0
#: The most of the probe's answer that is read.
MAX_PROBE_BYTES: Final = 4096
#: The token the probe sends: never the real one, which another account listening on
#: the port first would collect. Its hyphens put it outside the one form `read_token`
#: accepts and `ensure_token` makes, so no store can ever hold it.
PROBE_TOKEN: Final = "listensmith-status-probe-never-a-token"
NEEDS_ATTENTION: Final = "needs attention"
CANNOT_JUDGE: Final = "cannot judge"
#: How the home folder is written in a session line.
HOME_TOKEN: Final = "$HOME"
#: The command a session line points the reader at.
DETAILS: Final = f"{contract.DISPATCHER_COMMAND} store status"
#: The prefix of every line the store prints about itself.
STEM: Final = "listensmith store"
_SECONDS_PER_HOUR: Final = 3600
_NONE: Final = "none"
#: How a time no calendar holds is shown.
OUT_OF_RANGE: Final = "out of range"
#: The reason a `last.json` whose time no calendar holds gives.
OUT_OF_RANGE_RECORD: Final = (
    "the export record cannot be read (its time is out of range)"
)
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


class _Found:
    """The rows and reasons gathered so far."""

    def __init__(self) -> None:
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


def budgeted(host: Host, budget: Budget) -> Host:
    """`host` with its launchctl and git calls clamped to `budget`."""
    launchctl = dataclasses.replace(
        host.launchctl, run=budget.clamp(host.launchctl.run)
    )
    return dataclasses.replace(host, launchctl=launchctl, run=budget.clamp(host.run))


def check_agent(found: _Found, host: Host, name: str, label: str) -> None:
    """The row of one agent's state; anything but loaded needs attention."""
    state = launchd_agent.agent_state(host.launchctl, label)
    loaded = state is launchd_agent.AgentState.LOADED
    problem = None if loaded else f"the {name} agent is {state.value}, not loaded"
    found.row(f"{name} agent", state.value, problem)


class Answer(enum.Enum):
    """What the probe heard on the store's port."""

    SILENT = "no answer"
    STORE = "the store's refusal of the probe token"
    BUSY = "the store's busy answer"
    OTHER = "an answer that is not the store's"


def probe(port: int, timeout: float) -> Answer:
    """What answers on `port`: the store, the store too busy to ask, another, or nothing.

    The store's answer to `PROBE_TOKEN` is a JSON object whose `valid` is `false`;
    anything else, an acceptance included, is not the store. A 503 is read as the store
    past `MAX_HANDLERS`, which answers before reading the request, so it holds no `valid`;
    another program answering 503 reads the same, and either way the row needs attention.
    """
    if timeout <= 0:
        return Answer.SILENT
    connection = http.client.HTTPConnection(
        store_server.LOOPBACK_HOST, port, timeout=timeout
    )
    try:
        connection.request(
            "GET",
            store_server.VALIDATE_PATH,
            headers={"Authorization": f"Token {PROBE_TOKEN}"},
        )
        response = connection.getresponse()
        body = response.read(MAX_PROBE_BYTES)
    except (OSError, http.client.HTTPException):
        return Answer.SILENT
    finally:
        connection.close()
    if response.status == HTTPStatus.SERVICE_UNAVAILABLE:
        return Answer.BUSY
    try:
        document = json.loads(body)
    except ValueError:
        return Answer.OTHER
    refused = isinstance(document, dict) and document.get("valid") is False
    return Answer.STORE if refused else Answer.OTHER


def not_the_store(where: str) -> str:
    """The reason for an answer on `where` that is not the store's."""
    return f"something answers on {where}, but not as the store does"


def busy_store(where: str) -> str:
    """The reason for a store on `where` too busy to answer the probe."""
    return f"the server on {where} is busy: every request slot is taken"


def check_server(
    found: _Found, host: Host, config: StoreConfig, budget: Budget
) -> None:
    """The token's row and the server's: a refused token, or no store's answer, needs attention."""
    try:
        store_token.read_token(store_token.token_path(host.home), uid=host.uid)
    except store_token.TokenError as error:
        found.row("token", "refused", str(error))
        found.row("server", "not asked: no token")
        return
    found.row("token", "readable")
    where = f"{store_server.LOOPBACK_HOST}:{config.port}"
    answer = probe(config.port, budget.timeout(PROBE_TIMEOUT_S))
    if answer is Answer.SILENT:
        found.row("server", "no answer", f"the server does not answer on {where}")
    elif answer is Answer.STORE:
        found.row("server", f"answers on {where}")
    elif answer is Answer.BUSY:
        found.row("server", f"busy on {where}", busy_store(where))
    else:
        found.row("server", "answers, not as the store", not_the_store(where))


def check_destination(found: _Found, config: StoreConfig) -> None:
    """The destination's row; none set needs attention."""
    if config.export_destination is None:
        found.row("export destination", _NONE, store_config.NO_DESTINATION)
    else:
        found.row("export destination", str(config.export_destination))


def check_last_export(found: _Found, host: Host, config: StoreConfig) -> None:
    """The last export's row; none, or one older than the window, needs attention."""
    now = host.now()
    try:
        last = store_export.read_last_success(store_config.state_dir(config))
    except OSError as error:
        problem = f"the export record cannot be read ({type(error).__name__})"
        found.row("last export", "unreadable", problem)
        return
    if last is None:
        found.row("last export", _NONE, "no successful export is recorded")
        return
    when = local_time_text(last, now)
    if when is None:
        found.row("last export", "unreadable", OUT_OF_RANGE_RECORD)
        return
    hours = int((now.timestamp() - last) // _SECONDS_PER_HOUR)
    stale = hours >= EXPORT_STALE_HOURS
    age_note = f"the last successful export is {hours} hours old" if stale else None
    found.row("last export", when, age_note)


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


def database_rows(conn: sqlite3.Connection, now: datetime) -> tuple[list[Row], int]:
    """The database's rows, and its conflict count."""
    listens, newest = conn.execute(
        "SELECT count(*), max(listened_at) FROM listens"
    ).fetchone()
    conflicts = conn.execute("SELECT count(*) FROM conflicts").fetchone()[0]
    baselines = conn.execute("SELECT count(*) FROM baselines").fetchone()[0]
    plays = store_count.plays(conn)
    counted = sum(1 for play in plays if play.counted)
    newest_text: str = _NONE
    if newest is not None:
        # A row only, as every database count is: an out-of-range listen is shown, not judged.
        newest_text = local_time_text(newest, now) or OUT_OF_RANGE
    rows = [
        ("listens", str(listens)),
        ("plays", f"{len(plays)}, {counted} counted"),
        ("newest listen", newest_text),
        ("baselines", str(baselines)),
        ("conflicts", str(conflicts)),
    ]
    return rows, int(conflicts)


def check_database(
    found: _Found, host: Host, config: StoreConfig, budget: Budget
) -> None:
    """The database's rows, read only; conflicts, or a database that fails, need attention."""
    path = store_config.database_path(config)
    if not path.is_file():
        found.row("listens", "no database yet")
        return
    uri = f"{path.as_uri()}?mode=ro"
    try:
        conn = sqlite3.connect(
            uri, uri=True, timeout=max(budget.timeout(PROBE_TIMEOUT_S), 0)
        )
        try:
            rows, conflicts = database_rows(conn, host.now())
        finally:
            conn.close()
    except sqlite3.Error as error:
        problem = f"the database cannot be read ({type(error).__name__})"
        found.row("listens", "unreadable", problem)
        return
    for label, value in rows:
        found.row(label, value)
    if conflicts:
        noun = "conflict waits" if conflicts == 1 else "conflicts wait"
        found.reasons.append(
            Reason(NEEDS_ATTENTION, f"{conflicts} {noun} to be settled")
        )


def gather_status(host: Host, *, budget_s: float | None = None) -> StatusReport:
    """Every check of the status table, each adding a row and, when wrong, a reason."""
    plist = store_agents.plist_path(host.home, store_agents.SERVER_LABEL)
    if not plist.exists():
        return StatusReport(
            (("server agent", "not installed"),),
            (Reason(CANNOT_JUDGE, "not installed"),),
        )
    found = _Found()
    found.row("server plist", redact_home(str(plist), host.home))
    budget = Budget(host.launchctl.clock, budget_s)
    host = budgeted(host, budget)
    try:
        config = store_config.load_config(host.home, host.run)
    except ConfigError as error:
        found.row("config", "unreadable")
        found.reasons.append(
            Reason(CANNOT_JUDGE, f"the config cannot be read: {error}")
        )
        return found.report()
    check_agent(found, host, "server", store_agents.SERVER_LABEL)
    check_server(found, host, config, budget)
    check_destination(found, config)
    check_agent(found, host, "export", store_agents.EXPORT_LABEL)
    check_last_export(found, host, config)
    check_database(found, host, config, budget)
    return found.report()


def format_lines(report: StatusReport) -> list[str]:
    """What `status` prints: the verdict, each reason, then the rows as a table."""
    code = report.exit_code
    lines = [f"{STEM}: {_VERDICTS[code]} (exit {code})"]
    lines += [f"- {reason.kind}: {reason.text}" for reason in report.reasons]
    lines += ["", "| Item | State |", "| --- | --- |"]
    lines += [f"| {label} | {value} |" for label, value in report.rows]
    return lines


def redact_home(text: str, home: Path) -> str:
    """`text` with the home folder written as `$HOME`."""
    return text.replace(str(home), HOME_TOKEN)


def session_lines(host: Host) -> list[str]:
    """One line per reason, home redacted; none when not installed; never raises."""
    try:
        if not store_agents.plist_path(host.home, store_agents.SERVER_LABEL).exists():
            return []
        report = gather_status(host, budget_s=SESSION_BUDGET_S)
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
