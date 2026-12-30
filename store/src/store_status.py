"""`status`: the store's health as rows and reasons, and the session-start lines.

`gather_status` checks, in order: the server plist (absent is "not installed", exit 2,
and nothing else is asked), the config, the server agent, the token, the server's
answer to `GET /1/validate-token`, the export destination, the export agent, the
last successful export, and the database. Each check adds a row and, when something is
wrong, a reason. The server probe never sends the real token: whatever holds the port
is sent `PROBE_TOKEN`, which no token file can hold, and the store's well-formed refusal
of it (`valid: false`) is what "the server answers" means; a 503 is the store, busy.
Whatever time earlier checks took, the server is always really asked once, so a dead one is
never taken for a slow one. Status reads and validates the config file without running git
(install and export still enforce the work-tree check), so a GUI caller without macOS iCloud
Drive permission is not blocked on a read-only probe.
The database's counts are rows only: an empty store is healthy, since no client may
have written yet. The database is opened through `store_db.open_readonly`, so status never
creates, migrates or writes it.

`session_lines` is the quiet form, for a hook run at session start: nothing when the server
plist is absent, otherwise one line per reason with the home folder as `$HOME`, and one
line, never a traceback, when the check itself fails. Every launchctl call, the
server probe, and the database's wait for a lock are clamped to what remains of
`SESSION_BUDGET_S` (`Budget`); the database's queries, once it is open, are not, so on a
large store the hook's own timeout is the last bound. A reason never holds a listen's
content. The server's first try alone may run past the budget, by `FIRST_TRY_FLOOR_S`. The
report's frame (its reasons, exit codes, lines, budget and times) is `store_report`'s; this
module holds the store's checks.

Entry point assumptions: imported by the store's modules, with `src/` on `sys.path`.
"""

from __future__ import annotations

import enum
import http.client
import json
import sqlite3
from datetime import datetime
from http import HTTPStatus
from typing import Final

import store_libs  # noqa: F401 - puts the contract and launchd_agent on sys.path
import contract
import launchd_agent
import store_agents
import store_config
import store_count
import store_db
import store_export
import store_report
import store_server
import store_token
import store_win_agent
from store_config import ConfigError, StoreConfig
from store_host import Host

EXPORT_STALE_HOURS: Final = 48
#: The bound on waiting for the database, and on the server probe's first try.
PROBE_TIMEOUT_S: Final = 2.0
#: Each try's wait for the server: a store starved by a busy machine answers late, not
#: never, so a try that times out is followed by a longer one. Their
#: 14 s fit inside `store_report.JSON_BUDGET_S`, all the time `status --json` (which the
#: Monitor runs under a limit of its own) spends on blocking calls; a budget clamps each one.
PROBE_TIMEOUTS_S: Final = (PROBE_TIMEOUT_S, 2 * PROBE_TIMEOUT_S, 4 * PROBE_TIMEOUT_S)
#: The least the first try waits, even past the budget: a refused port answers at once, so a
#: dead server is always seen, and a silent one costs at most this.
FIRST_TRY_FLOOR_S: Final = 1.0
#: The most of the probe's answer that is read.
MAX_PROBE_BYTES: Final = 4096
#: The token the probe sends: never the real one, which another account listening on
#: the port first would collect. Its hyphens put it outside the one form `read_token`
#: accepts and `ensure_token` makes, so no store can ever hold it.
PROBE_TOKEN: Final = "listensmith-status-probe-never-a-token"
#: The command a session line points the reader at.
DETAILS: Final = f"{contract.DISPATCHER_COMMAND} store status"
#: The prefix of every line the store prints about itself.
STEM: Final = "listensmith store"
_SECONDS_PER_HOUR: Final = 3600
_NONE: Final = "none"
#: The reason a `last.json` whose time no calendar holds gives.
OUT_OF_RANGE_RECORD: Final = (
    "the export record cannot be read (its time is out of range)"
)


def _partial(text: str) -> store_report.MonitorReason:
    """`text` as a needs-attention reason that kept a later check from being made."""
    return store_report.MonitorReason(store_report.NEEDS_ATTENTION, text, partial=True)


def check_agent(found: store_report.Found, host: Host, name: str, label: str) -> None:
    """The row of one agent's state, and a reason for anything but loaded."""
    reading = launchd_agent.print_service(host.launchctl, label)
    found.agent(f"{name} agent", reading)


class Answer(enum.Enum):
    """What the probe heard on the store's port."""

    SILENT = "no answer"
    LATE = "no answer in time"
    STORE = "the store's refusal of the probe token"
    BUSY = "the store's busy answer"
    OTHER = "an answer that is not the store's"


def probe(port: int, timeout: float) -> Answer:
    """What answers on `port`: the store, the store too busy to ask, another, or nothing.

    A connection or answer that takes longer than `timeout` is `LATE`; a refused one, or
    any other failure, is `SILENT`, since nothing that refuses will answer a second try.
    `timeout` must be positive: a socket given no time fails at once, as a dead one does.

    The store's answer to `PROBE_TOKEN` is a JSON object whose `valid` is `false`;
    anything else, an acceptance included, is not the store. A 503 is read as the store
    past `MAX_HANDLERS`, which answers before reading the request, so it holds no `valid`;
    another program answering 503 reads the same, and either way the row needs attention.
    """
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
    except TimeoutError:
        return Answer.LATE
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


def probe_patiently(port: int, budget: store_report.Budget) -> Answer:
    """`probe`, retried at each of `PROBE_TIMEOUTS_S` while it is late and budget remains.

    The first try is made even on a spent budget, so `LATE` is always a server that was
    asked, at every wait the budget had time for.
    """
    first, *retries = PROBE_TIMEOUTS_S
    answer = probe(port, max(budget.timeout(first), FIRST_TRY_FLOOR_S))
    for limit in retries:
        wait = budget.timeout(limit)
        if answer is not Answer.LATE or wait <= 0:
            break
        answer = probe(port, wait)
    return answer


def not_the_store(where: str) -> str:
    """The reason for an answer on `where` that is not the store's."""
    return f"something answers on {where}, but not as the store does"


def busy_store(where: str) -> str:
    """The reason for a store on `where` too busy to answer the probe."""
    return f"the server on {where} is busy: every request slot is taken"


def check_server(
    found: store_report.Found,
    host: Host,
    config: StoreConfig,
    budget: store_report.Budget,
) -> None:
    """The token's row and the server's.

    A refused token, or no store's answer, needs attention; a server that only answers
    late cannot be judged.
    """
    try:
        store_token.read_token(store_token.token_path(host.home), uid=host.uid)
    except store_token.TokenError as error:
        found.row("token", "refused", _partial(str(error)))
        found.row("server", "not asked: no token")
        return
    found.row("token", "readable")
    where = f"{store_server.LOOPBACK_HOST}:{config.port}"
    answer = probe_patiently(config.port, budget)
    if answer is Answer.SILENT:
        found.row("server", "no answer", f"the server does not answer on {where}")
    elif answer is Answer.LATE:
        why = f"the server on {where} did not answer in time"
        found.late("server", answer.value, why)
    elif answer is Answer.STORE:
        found.row("server", f"answers on {where}")
    elif answer is Answer.BUSY:
        found.row("server", f"busy on {where}", busy_store(where))
    else:
        found.row("server", "answers, not as the store", not_the_store(where))


def check_destination(found: store_report.Found, config: StoreConfig) -> None:
    """The destination's row; none set needs attention."""
    if config.export_destination is None:
        reason = store_report.MonitorReason(
            store_report.NEEDS_ATTENTION,
            store_config.NO_DESTINATION,
            plain=store_config.NO_DESTINATION_PLAIN,
        )
        found.row("export destination", _NONE, reason)
    else:
        found.row("export destination", str(config.export_destination))


def check_last_export(
    found: store_report.Found, host: Host, config: StoreConfig
) -> None:
    """The last export's row; none, or one older than the window, needs attention.

    A stale one is named by when it was made, so a later stale spell is a new failure.
    """
    now = host.now()
    try:
        last = store_export.read_last_success(store_config.state_dir(config))
    except OSError as error:
        problem = f"the export record cannot be read ({type(error).__name__})"
        found.row("last export", "unreadable", _partial(problem))
        return
    if last is None:
        found.row("last export", _NONE, "no successful export is recorded")
        return
    when = store_report.local_time_text(last, now)
    if when is None:
        found.row("last export", "unreadable", _partial(OUT_OF_RANGE_RECORD))
        return
    hours = int((now.timestamp() - last) // _SECONDS_PER_HOUR)
    stale = hours >= EXPORT_STALE_HOURS
    reason = store_report.MonitorReason(
        store_report.NEEDS_ATTENTION,
        f"the last successful export is {hours} hours old",
        cause=f"no export since {last}",
    )
    found.row("last export", when, reason if stale else None)


def database_rows(
    conn: sqlite3.Connection, now: datetime
) -> tuple[list[store_report.Row], store_report.Reason | None]:
    """The database's rows, and the reason its conflicts give, if it has any."""
    listens, newest = conn.execute(
        "SELECT count(*), max(listened_at) FROM listens"
    ).fetchone()
    client_rows = conn.execute(
        "SELECT submission_client, MAX(listened_at) FROM listens "
        "GROUP BY submission_client "
        "ORDER BY MAX(listened_at) DESC, submission_client ASC"
    ).fetchall()
    conflicts = conn.execute("SELECT count(*) FROM conflicts").fetchone()[0]
    baselines = conn.execute("SELECT count(*) FROM baselines").fetchone()[0]
    plays = store_count.plays(conn)
    counted = sum(1 for play in plays if play.counted)
    newest_text: str = _NONE
    if newest is not None:
        # A row only, as every database count is: an out-of-range listen is shown, not judged.
        newest_text = store_report.shown_time(newest, now)
    clients_text = (
        ", ".join(
            f"{client} ({store_report.shown_time(last_at, now)})"
            for client, last_at in client_rows
        )
        if client_rows
        else _NONE
    )
    rows = [
        ("listens", str(listens)),
        ("plays", f"{len(plays)}, {counted} counted"),
        ("newest listen", newest_text),
        ("clients", clients_text),
        ("baselines", str(baselines)),
        ("conflicts", str(conflicts)),
    ]
    return rows, _conflict_reason(conn, int(conflicts))


def _conflict_reason(
    conn: sqlite3.Connection, count: int
) -> store_report.Reason | None:
    """Why `count` conflicts need attention, None for none, named by the newest of them.

    So settling an older one moves the count and is no new failure.
    """
    if not count:
        return None
    newest = conn.execute(
        "SELECT submission_id, payload_index FROM conflicts "
        "ORDER BY submission_id DESC, payload_index DESC LIMIT 1"
    ).fetchone()
    noun = "conflict waits" if count == 1 else "conflicts wait"
    return store_report.MonitorReason(
        store_report.NEEDS_ATTENTION,
        f"{count} {noun} to be settled",
        cause=f"conflicts up to {newest[0]}.{newest[1]}",
    )


def check_database(
    found: store_report.Found,
    host: Host,
    config: StoreConfig,
    budget: store_report.Budget,
) -> None:
    """The database's rows, read only; conflicts, or a database that fails, need attention.

    One locked past the wait cannot be judged: a writer held it, and nothing is wrong.
    """
    path = store_config.database_path(config)
    try:
        conn = store_db.open_readonly(
            path, timeout=max(budget.timeout(PROBE_TIMEOUT_S), 0)
        )
        if conn is None:
            found.row("listens", "no database yet")
            return
        try:
            rows, conflict = database_rows(conn, host.now())
        finally:
            conn.close()
    except sqlite3.Error as error:
        if store_db.lock_timed_out(error):
            why = "the database was not read: another process held its lock"
            found.late("listens", "not read in time", why)
            return
        problem = f"the database cannot be read ({type(error).__name__})"
        found.row("listens", "unreadable", _partial(problem))
        return
    for label, value in rows:
        found.row(label, value)
    if conflict is not None:
        found.reasons.append(conflict)


def read_config(found: store_report.Found, host: Host) -> StoreConfig | None:
    """The config, or None, with its row and reason, when it cannot be read or is refused.

    Status is read-only and never writes to the configured folders, so it validates the
    config file without calling git (avoiding macOS TCC failures on iCloud Drive folders
    for GUI callers); install and export still enforce the work-tree check.
    """
    try:
        config = store_config.read_config_file(host.home)
        return store_config.check_config_without_git(
            config, source=store_config.CONFIG_SOURCE
        )
    except ConfigError as error:
        found.row("config", "unreadable")
        found.reasons.append(
            store_report.Reason(
                store_report.CANNOT_JUDGE, f"the config cannot be read: {error}"
            )
        )
        return None


def _check_windows_server(
    found: store_report.Found,
    config: StoreConfig,
    budget: store_report.Budget,
    *,
    task_state: str,
) -> None:
    """Probe the configured loopback port on Windows without calling launchctl."""
    where = f"{store_server.LOOPBACK_HOST}:{config.port}"
    answer = probe_patiently(config.port, budget)
    if answer is Answer.STORE:
        found.row("server", f"running on {where}")
    elif answer is Answer.SILENT:
        if task_state == "disabled":
            found.row("server", "stopped")
        elif task_state == "absent":
            found.row(
                "server",
                "stopped",
                f"the server is not running on {where} and task "
                f"{store_win_agent.STORE_TASK_NAME} is not installed",
            )
        else:
            found.row("server", "stopped", f"the server is not running on {where}")
    elif answer is Answer.LATE:
        why = f"the server on {where} did not answer in time"
        found.late("server", answer.value, why)
    elif answer is Answer.BUSY:
        found.row("server", f"busy on {where}", busy_store(where))
    else:
        found.row("server", "answers, not as the store", not_the_store(where))


def _gather_windows_status(
    host: Host, *, budget_s: float | None = None
) -> store_report.StatusReport:
    """Windows status: Task Scheduler state, config, loopback probe, and database counts."""
    found = store_report.Found()
    budget = store_report.Budget(host.launchctl.clock, budget_s)
    host = store_report.budgeted(host, budget)
    task_state = store_win_agent.read_windows_task_state(host)
    if task_state == "unknown":
        found.row(
            "task",
            task_state,
            store_report.Reason(
                store_report.CANNOT_JUDGE,
                f"the scheduled task {store_win_agent.STORE_TASK_NAME} could not be queried",
            ),
        )
    else:
        found.row("task", task_state)
    config = read_config(found, host)
    if config is None:
        return found.report()
    _check_windows_server(found, config, budget, task_state=task_state)
    check_database(found, host, config, budget)
    return found.report()


def gather_status(
    host: Host, *, budget_s: float | None = None
) -> store_report.StatusReport:
    """Every check of the status table, each adding a row and, when wrong, a reason."""
    if host.platform == "win32":
        return _gather_windows_status(host, budget_s=budget_s)
    plist = store_agents.plist_path(host.home, store_agents.SERVER_LABEL)
    if not plist.exists():
        return store_report.StatusReport(
            (("server agent", "not installed"),),
            (store_report.Reason(store_report.CANNOT_JUDGE, "not installed"),),
        )
    found = store_report.Found()
    found.row("server plist", store_report.redact_home(str(plist), host.home))
    budget = store_report.Budget(host.launchctl.clock, budget_s)
    host = store_report.budgeted(host, budget)
    config = read_config(found, host)
    if config is None:
        return found.report()
    check_agent(found, host, "server", store_agents.SERVER_LABEL)
    check_server(found, host, config, budget)
    check_destination(found, config)
    check_agent(found, host, "export", store_agents.EXPORT_LABEL)
    check_last_export(found, host, config)
    check_database(found, host, config, budget)
    return found.report()


def format_lines(report: store_report.StatusReport) -> list[str]:
    """What `status` prints: the verdict, each reason, then the rows as a table."""
    return store_report.format_lines(STEM, report)


def session_lines(host: Host) -> list[str]:
    """One line per reason, home redacted; none when not installed; never raises."""
    server = store_agents.SERVER_LABEL
    return store_report.session_lines(
        STEM,
        DETAILS,
        host.home,
        installed=lambda: (
            host.platform == "win32"
            or store_agents.plist_path(host.home, server).exists()
        ),
        gather=lambda: gather_status(
            store_report.session_host(host), budget_s=store_report.SESSION_BUDGET_S
        ),
    )
