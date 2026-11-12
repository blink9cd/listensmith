"""`status`: linernotes' health as rows and reasons, and the session-start lines.

`gather` checks, in order: the watch plist (absent is "not installed", exit 2, and nothing
else is asked), the watch agent, the daily agent when its plist exists, the config (one
that cannot be read is "cannot judge", exit 2, and stops the checks), the overrides file,
and the cache. The cache, and the store, are opened read-only, so status never creates or
writes either. Needs attention (exit 1): an agent not loaded, a refused overrides file, a
failed lookup past its retry time (a failed artist with no listens in the store counted
apart, since only `bulk --retry-failed` retries it), a watch pass that failed since the
last good one, a loaded watch agent with no good pass in `STALE_AFTER_S`, or an
unreadable cache. The review backlog is counted in the rows but never makes it 1: it is
the listener's queue, not a fault. The shape is the store's `store_status`, copied rather
than imported because the store's checks are the store's.

`session_lines` is the `status --session-check` view: nothing when the watch plist
is absent, otherwise one line per reason with the home folder as `$HOME`, and one line,
never a traceback, when the check itself fails. Every launchctl call and the cache's wait
for a lock are clamped to what remains of `SESSION_BUDGET_S`. A reason never names an
album or a listen. It holds counts, types, and text quoted from elsewhere: a failed fetch's
host and path, a refused overrides entry (which names the artist), or a config error (which
may name a file, the home folder written as `$HOME`). Every quoted text is reduced to
printable ASCII and capped at `QUOTED_REASON_MAX` (`ln_http.printable`), so a hostile URL
or a hand-edited cache cannot put a terminal escape into a session line.

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

import dataclasses
import sqlite3
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Final

import ln_agents
import ln_cache
import ln_libs  # noqa: F401 - puts the store and the shared libraries on sys.path
import ln_overrides
import ln_paths
import ln_read
import ln_run
import ln_store_read
from ln_host import Host
from ln_types import Paths
from ln_http import printable

import contract
import launchd_agent
import store_config
from store_db import StoreError

EXIT_HEALTHY, EXIT_ATTENTION, EXIT_CANNOT_JUDGE = 0, 1, 2
SESSION_BUDGET_S: Final = 20.0
#: How long a loaded watch agent may go without a good pass before it needs attention.
STALE_AFTER_S: Final = 10 * ln_run.WATCH_INTERVAL_S
#: The longest text a reason quotes. Wider than the fetch layer's `REASON_MAX`, which caps
#: only a host and path: a stored reason adds its status and the L4 hint after that.
QUOTED_REASON_MAX: Final = 200
#: The bound on waiting for the cache.
CACHE_TIMEOUT_S: Final = 2.0
NEEDS_ATTENTION: Final = "needs attention"
CANNOT_JUDGE: Final = "cannot judge"
HOME_TOKEN: Final = "$HOME"
#: The command a session line points the reader at.
DETAILS: Final = f"{contract.DISPATCHER_COMMAND} linernotes status"
#: The prefix of every line linernotes prints about itself.
STEM: Final = "listensmith linernotes"
_NONE: Final = "none"
_VERDICTS: Final = {
    EXIT_HEALTHY: "HEALTHY",
    EXIT_ATTENTION: "NEEDS ATTENTION",
    EXIT_CANNOT_JUDGE: "CANNOT JUDGE",
}
#: The states each table's row counts, with the words it prints.
_ARTIST_STATES: Final = (
    ("sure", "sure"), ("review", "review"), ("no_match", "no match"), ("failed", "failed"),
)  # fmt: skip
_COVER_STATES: Final = (("held", "held"), ("review", "review"), ("failed", "failed"))
#: Said of a due failed artist only `bulk` can retry, with the command that does.
_FOLDER_ONLY: Final = "known only from the albums folder"
_BULK_RETRY: Final = "run `bulk --retry-failed`"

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
        #: The last good watch pass, and whether the cache could be read to learn it.
        self.last_pass_ok_at: int | None = None
        self.cache_read = True

    def row(self, label: str, value: str, attention: str | None = None) -> None:
        """Add a row, and a needs-attention reason when `attention` is given."""
        self.rows.append((label, value))
        if attention is not None:
            self.reasons.append(Reason(NEEDS_ATTENTION, attention))

    def report(self) -> StatusReport:
        """Everything found."""
        return StatusReport(tuple(self.rows), tuple(self.reasons))


def check_agent(found: _Found, host: Host, name: str, label: str) -> bool:
    """The row of one agent's state; anything but loaded needs attention. True if loaded."""
    state = launchd_agent.agent_state(host.launchctl, label)
    loaded = state is launchd_agent.AgentState.LOADED
    problem = None if loaded else f"the {name} agent is {state.value}, not loaded"
    found.row(f"{name} agent", state.value, problem)
    return loaded


def local_time_text(seconds: int, now: datetime) -> str:
    """Epoch `seconds` in `now`'s zone, to the second; the raw number when out of range."""
    try:
        return datetime.fromtimestamp(seconds, now.tzinfo).isoformat(timespec="seconds")
    except (OverflowError, OSError, ValueError):
        return str(seconds)


def _counts(conn: sqlite3.Connection, table: str) -> dict[str, int]:
    """Rows per state in `table`, one of the two names below."""
    query = {
        "artists": "SELECT state, count(*) FROM artists GROUP BY state",
        "covers": "SELECT state, count(*) FROM covers GROUP BY state",
    }[table]
    return {str(state): int(count) for state, count in conn.execute(query)}


def _count_text(counts: dict[str, int], states: Sequence[tuple[str, str]]) -> str:
    return ", ".join(f"{counts.get(state, 0)} {word}" for state, word in states)


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def check_counts(found: _Found, conn: sqlite3.Connection) -> None:
    """The artist and cover counts, and the review backlog: rows only, never a reason."""
    artists, covers = _counts(conn, "artists"), _counts(conn, "covers")
    found.row("artists", _count_text(artists, _ARTIST_STATES))
    found.row("covers", _count_text(covers, _COVER_STATES))
    waiting = f"{_plural(artists.get('review', 0), 'artist')}, " + _plural(
        covers.get("review", 0), "cover"
    )
    found.row("waiting for a ruling", waiting)


def _quoted(text: str) -> str:
    """`text` as a reason quotes it: printable ASCII, cut to `QUOTED_REASON_MAX`."""
    return printable(text, QUOTED_REASON_MAX)


def _past(count: int) -> str:
    """`is past its` or `are past their`, agreeing with `count`."""
    return "is past its" if count == 1 else "are past their"


def _folder_only(store_db: Path, due: Sequence[sqlite3.Row]) -> set[str]:
    """The keys of the due artists the store has no albums heard for, as a retry needs."""
    keys = {str(row["key"]) for row in due if row["kind"] == "artist"}
    try:
        heard = ln_store_read.albums_for(store_db, keys)
    except (sqlite3.Error, StoreError):
        return set()  # the store cannot say; count every failure with the rest
    return keys - set(heard)


def check_failures(
    found: _Found, conn: sqlite3.Connection, now: int, store_db: Path
) -> None:
    """Failed lookups past their retry time need attention, naming the newest reason.

    A due artist with no listens in the store is counted in a reason of its own, because a
    watch pass cannot retry it (`ln_run._retry_due`) and only `bulk` can.
    """
    due = conn.execute(ln_cache.DUE_FAILURES, {"now": now}).fetchall()
    found.row("failures past their retry time", str(len(due)))
    folder_only = _folder_only(store_db, due)
    rest = [r for r in due if not (r["kind"] == "artist" and r["key"] in folder_only)]
    if rest:
        newest = max(rest, key=lambda row: int(row["fetched_at"]))
        found.reasons.append(Reason(NEEDS_ATTENTION, (
            f"{_plural(len(rest), 'failed lookup')} {_past(len(rest))} retry time; "
            f"newest: {_quoted(str(newest['reason']))}"
        )))  # fmt: skip
    if folder_only:
        count = len(folder_only)
        found.reasons.append(Reason(NEEDS_ATTENTION, (
            f"{_plural(count, 'failed artist')} {_FOLDER_ONLY} {_past(count)} retry "
            f"time; {_BULK_RETRY}"
        )))  # fmt: skip


def check_last_pass(found: _Found, conn: sqlite3.Connection, now: datetime) -> None:
    """The last watch pass; one that failed since the last good one needs attention."""
    ok_at = ln_cache.get_meta(conn, ln_cache.PASS_OK_AT)
    failed_at = ln_cache.get_meta(conn, ln_cache.PASS_FAILED_AT)
    failed = failed_at is not None and (ok_at is None or int(failed_at) >= int(ok_at))
    found.last_pass_ok_at = None if ok_at is None else int(ok_at)
    if failed and failed_at is not None:
        reason = _quoted(
            ln_cache.get_meta(conn, ln_cache.PASS_FAILED_REASON) or "unknown"
        )
        when = local_time_text(int(failed_at), now)
        found.row(
            "last watch pass",
            f"failed ({reason})",
            f"the last watch pass failed ({reason}) at {when}; the watch log has the detail",
        )
    elif ok_at is not None:
        found.row("last watch pass", f"ok at {local_time_text(int(ok_at), now)}")
    else:
        found.row("last watch pass", _NONE)


def check_cache(found: _Found, host: Host, paths: Paths, budget: Budget) -> None:
    """The cache's rows, read only; an unreadable cache needs attention."""
    path = paths.cache_db
    try:
        conn = ln_read.open_readonly(
            path, timeout=max(budget.timeout(CACHE_TIMEOUT_S), 0)
        )
        if conn is None:
            found.row("cache", "none yet")
            return
        try:
            check_counts(found, conn)
            check_failures(found, conn, int(host.now().timestamp()), paths.store_db)
            check_last_pass(found, conn, host.now())
        finally:
            conn.close()
    except (sqlite3.Error, ValueError) as error:
        found.cache_read = False
        problem = f"the cache cannot be read ({type(error).__name__})"
        found.row("cache", "unreadable", problem)


def check_progress(found: _Found, host: Host, plist: Path) -> None:
    """A loaded watch agent with no good pass in `STALE_AFTER_S` needs attention.

    With no pass on record the agent plist's change time stands in, so a fresh install is
    not flagged before its first pass can have finished.
    """
    reference = found.last_pass_ok_at
    if reference is None:
        try:
            reference = int(plist.stat().st_mtime)
        except OSError:
            return  # removed meanwhile: the next status run sees it not installed
    now = host.now()
    if now.timestamp() - reference > STALE_AFTER_S:
        when = local_time_text(reference, now)
        found.reasons.append(Reason(
            NEEDS_ATTENTION, f"the watch agent has not finished a pass since {when}"
        ))  # fmt: skip


def check_config(found: _Found, host: Host) -> bool:
    """The albums folder's row; False, with a cannot-judge reason, when the config is bad."""
    try:
        albums = ln_paths.read_albums_dir(host.home)
    except store_config.ConfigError as error:
        found.row("config", "unreadable")
        text = _quoted(redact_home(str(error), host.home))
        found.reasons.append(Reason(CANNOT_JUDGE, f"the config cannot be read: {text}"))
        return False
    found.row("albums folder", _NONE if albums is None else str(albums))
    return True


def check_overrides(found: _Found, host: Host) -> None:
    """The overrides file's row; one `load` refuses needs attention, named by its entry.

    A refused file stops every run, the watch agent's included, until the listener fixes it.
    An `OverrideError` names the entry, never the value, so its text is safe to show.
    """
    try:
        overrides = ln_overrides.load(ln_paths.paths_for(host.home))
    except ln_overrides.OverrideError as error:
        problem = f"the overrides file is refused: {_quoted(str(error))}"
        found.row("overrides", "refused", problem)
        return
    count = len(overrides.artists) + len(overrides.covers)
    found.row("overrides", _plural(count, "ruling"))


def budgeted(host: Host, budget: Budget) -> Host:
    """`host` with its launchctl calls clamped to `budget`."""
    launchctl = dataclasses.replace(
        host.launchctl, run=budget.clamp(host.launchctl.run)
    )
    return dataclasses.replace(host, launchctl=launchctl)


def gather(host: Host, *, budget_s: float | None = None) -> StatusReport:
    """Every check, each adding a row and, when wrong, a reason."""
    plist = ln_agents.plist_path(host.home, ln_agents.WATCH_LABEL)
    if not plist.exists():
        return StatusReport(
            (("watch agent", "not installed"),),
            (Reason(CANNOT_JUDGE, "not installed"),),
        )
    found = _Found()
    budget = Budget(host.launchctl.clock, budget_s)
    host = budgeted(host, budget)
    watch_loaded = check_agent(found, host, "watch", ln_agents.WATCH_LABEL)
    if ln_agents.plist_path(host.home, ln_agents.DAILY_LABEL).exists():
        check_agent(found, host, "daily", ln_agents.DAILY_LABEL)
    else:
        found.row("daily agent", "not installed")
    if not check_config(found, host):
        return found.report()
    check_overrides(found, host)
    check_cache(found, host, ln_paths.paths_for(host.home), budget)
    if watch_loaded and found.cache_read:
        check_progress(found, host, plist)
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
        if not ln_agents.plist_path(host.home, ln_agents.WATCH_LABEL).exists():
            return []
        report = gather(host, budget_s=SESSION_BUDGET_S)
        return [
            redact_home(
                f"{STEM}: {reason.kind} -- {reason.text}; details: {DETAILS}", host.home
            )
            for reason in report.reasons
        ]
    # Broad on purpose: a session check's failure must be one line, never a traceback, and the
    # line names the type alone, so no value a message might hold is ever printed.
    except Exception as error:  # noqa: BLE001 - reported as the one failure line
        return [f"{STEM}: session check failed -- unexpected {type(error).__name__}"]
