"""`status`: linernotes' health as rows and reasons, and the session-start lines.

`gather` checks, in order: the watch plist (absent is "not installed", exit 2, and nothing
else is asked), the watch agent, the daily agent when its plist exists, the config (one
that cannot be read is "cannot judge", exit 2, and stops the checks), the overrides file,
and the cache. The cache, and the store, are opened read-only, so status never creates or
writes either. Needs attention (exit 1): an agent not loaded, a refused overrides file, a
failed lookup past its retry time (a failed artist with no listens in the store counted
apart, since only `bulk --retry-failed` retries it), a watch pass that failed since the
last good one, a watch agent loaded, or that launchctl was too slow to judge, with no good
pass in `STALE_AFTER_S`, or an unreadable cache. The review backlog is counted in the rows
but never makes it 1: it is the listener's queue, not a fault. A time no calendar holds reads "out of range". The
report's frame (its reasons, exit codes, lines, budget and times) is the store's
`store_report`; this module holds linernotes' checks.

`session_lines` is the `status --session-check` view: nothing when the watch plist
is absent, otherwise one line per reason with the home folder as `$HOME`, and one line,
never a traceback, when the check itself fails. Every launchctl call, and the cache's and
the store's waits for a lock, are clamped to what remains of `SESSION_BUDGET_S`. A reason
never names an album or a listen. It holds counts, types, and text quoted from elsewhere: a failed fetch's
host and path, a refused overrides entry (which names the artist), or a config error (which
may name a file, the home folder written as `$HOME`). Every quoted text is reduced to
printable ASCII and capped at `QUOTED_REASON_MAX` (`ln_http.printable`), so a hostile URL
or a hand-edited cache cannot put a terminal escape into a session line.

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Final

import ln_agents
import ln_album_cache
import ln_cache
import ln_failed
import ln_libs  # noqa: F401 - puts the store and the shared libraries on sys.path
import ln_overrides
import ln_paths
import ln_read
import ln_run
import ln_song_cache
import ln_store_read
import ln_win_agent
from ln_host import Host
from ln_types import Paths
from ln_http import printable

import agent_scheduler
import contract
import launchd_agent
import store_config
import store_report
from store_db import StoreError, lock_timed_out

#: How long a loaded watch agent may go without a good pass before it needs attention.
STALE_AFTER_S: Final = 10 * ln_run.WATCH_INTERVAL_S
#: The longest text a reason quotes. Wider than the fetch layer's `REASON_MAX`, which caps
#: only a host and path: a stored reason adds its status and the contact hint after that.
QUOTED_REASON_MAX: Final = 200
#: The command a session line points the reader at.
DETAILS: Final = f"{contract.DISPATCHER_COMMAND} linernotes status"
#: The prefix of every line linernotes prints about itself.
STEM: Final = "listensmith linernotes"
_NONE: Final = "none"
#: The states each table's row counts, with the words it prints.
_ARTIST_STATES: Final = (
    ("sure", "sure"), ("review", "review"), ("no_match", "no match"), ("failed", "failed"),
)  # fmt: skip
_COVER_STATES: Final = (("held", "held"), ("review", "review"), ("failed", "failed"))
#: Said of a due failed artist only `bulk` can retry, with the command that does.
_FOLDER_ONLY: Final = "known only from the albums folder"
_BULK_RETRY: Final = "run `bulk --retry-failed`"
#: What the Monitor's reader, who is never sent to a terminal, is told instead.
_BULK_PLAIN: Final = "Claude can retry them on request"


class _Found(store_report.Found):
    """The rows and reasons gathered so far, and what the progress check needs."""

    def __init__(self) -> None:
        super().__init__()
        #: The last good watch pass, what names the failure of the passes since, if they
        #: failed, and whether the cache could be read to learn either.
        self.last_pass_ok_at: int | None = None
        self.pass_failure: str | None = None
        self.cache_read = True


def check_agent(found: _Found, host: Host, name: str, label: str) -> bool:
    """The row of one agent's state, and a reason for anything but loaded.

    True if loaded, or if launchctl was too slow to say: a late answer is no evidence that
    the agent is gone, so what it should have done is still checked.
    """
    reading = launchd_agent.print_service(host.launchctl, label)
    found.agent(f"{name} agent", reading)
    return reading.timed_out or reading.state is launchd_agent.AgentState.LOADED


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
    """The artist, cover, album and song counts, and the review backlog: rows only."""
    artists, covers = _counts(conn, "artists"), _counts(conn, "covers")
    albums = ln_album_cache.state_counts(conn)
    songs = ln_song_cache.state_counts(conn)
    found.row("artists", _count_text(artists, _ARTIST_STATES))
    found.row("covers", _count_text(covers, _COVER_STATES))
    # Album and song notes share the artists' four states; a cache from before them
    # counts none.
    found.row("albums", _count_text(albums, _ARTIST_STATES))
    found.row("songs", _count_text(songs, _ARTIST_STATES))
    waiting = ", ".join(
        (
            _plural(artists.get("review", 0), "artist"),
            _plural(covers.get("review", 0), "cover"),
            _plural(albums.get("review", 0), "album"),
            _plural(songs.get("review", 0), "song"),
        )
    )
    found.row("waiting for a ruling", waiting)


def _quoted(text: str) -> str:
    """`text` as a reason quotes it: printable ASCII, cut to `QUOTED_REASON_MAX`."""
    return printable(text, QUOTED_REASON_MAX)


def _past(count: int) -> str:
    """`is past its` or `are past their`, agreeing with `count`."""
    return "is past its" if count == 1 else "are past their"


def lock_wait(budget: store_report.Budget, ceiling_s: float) -> float:
    """A lock wait of at most `ceiling_s`, clamped to the budget and never negative."""
    return max(budget.timeout(ceiling_s), 0)


def _is_artist(row: sqlite3.Row) -> bool:
    return bool(row["kind"] == "artist")


def _folder_only(
    store_db: Path, failed: Sequence[sqlite3.Row], budget: store_report.Budget
) -> set[str]:
    """The keys of the failed artists the store has no albums heard for, as a retry needs."""
    keys = {str(row["key"]) for row in failed if _is_artist(row)}
    if not keys:
        return keys
    heard = ln_store_read.albums_for(
        store_db, keys, timeout=lock_wait(budget, ln_store_read.STORE_TIMEOUT_S)
    )
    return keys - set(heard)


def _rest_text(due: Sequence[sqlite3.Row], home: Path) -> str:
    """What is said of `due`, the lookups a watch pass retries, naming the newest reason.

    The reason has the home written as its token before it is cut, since a cut through the
    home would leave a partial path that no later redaction matches.
    """
    newest = max(due, key=lambda row: int(row["fetched_at"]))
    quoted = _quoted(store_report.redact_home(str(newest["reason"]), home))
    count = _plural(len(due), "failed lookup")
    return f"{count} {_past(len(due))} retry time; newest: {quoted}"


def _add_lookups(
    found: _Found,
    failed: Sequence[sqlite3.Row],
    now: int,
    home: Path,
    *,
    folder_only: bool = False,
    partial: bool = False,
) -> None:
    """The reason of one group of `failed` lookups, when any is due.

    It is named by every lookup of the group, so one coming due later is no new failure. A
    group with none due needs nothing, and only its causes are told, as still standing.
    """
    causes = ln_failed.causes(failed)
    due = [row for row in failed if ln_failed.is_due(row, now)]
    if not due:
        found.standing += causes
        return
    if folder_only:
        count = _plural(len(due), "failed artist")
        said = f"{count} {_FOLDER_ONLY} {_past(len(due))} retry time"
        text, plain = f"{said}; {_BULK_RETRY}", f"{said}; {_BULK_PLAIN}"
    else:
        text, plain = _rest_text(due, home), ""
    found.reasons.append(
        store_report.MonitorReason(
            store_report.NEEDS_ATTENTION,
            text,
            causes=causes,
            partial=partial,
            plain=plain,
        )
    )


def check_failures(
    found: _Found,
    conn: sqlite3.Connection,
    now: int,
    store_db: Path,
    budget: store_report.Budget,
    home: Path,
) -> None:
    """Failed lookups past their retry time need attention, naming the newest reason.

    A due artist with no listens in the store is counted in a reason of its own, because a
    watch pass cannot retry it (`ln_run._retry_due`) and only `bulk` can. The store's
    read waits no longer than `budget` allows.

    A store too busy to say which artists those are is only late: counting them with the
    rest would name one failure as another. One that cannot be read at all counts them there.
    Neither matters while no failed artist is due: the artists are then only told as standing.
    """
    failed = ln_failed.rows(conn)
    due = [row for row in failed if ln_failed.is_due(row, now)]
    found.row("failures past their retry time", str(len(due)))
    if not due:
        found.standing += ln_failed.causes(failed)
        return
    unread = False
    try:
        keys = _folder_only(store_db, failed, budget)
    except (sqlite3.Error, StoreError) as error:
        keys, unread = set(), any(_is_artist(row) for row in due)
        if unread and lock_timed_out(error):
            why = (
                f"{_plural(len(due), 'failed lookup')} {_past(len(due))} retry time and "
                "not sorted: another process held the store's lock"
            )
            found.reasons.append(
                store_report.Reason(store_report.CANNOT_JUDGE, why, timed_out=True)
            )
            return
        if not unread:
            unsorted = [row for row in failed if _is_artist(row)]
            found.standing += ln_failed.causes(unsorted)
            failed = [row for row in failed if not _is_artist(row)]
    groups: dict[bool, list[sqlite3.Row]] = {True: [], False: []}
    for row in failed:
        groups[_is_artist(row) and row["key"] in keys].append(row)
    _add_lookups(found, groups[False], now, home, partial=unread)
    _add_lookups(found, groups[True], now, home, folder_only=True)


def check_last_pass(found: _Found, conn: sqlite3.Connection, now: datetime) -> None:
    """The last watch pass; one that failed since the last good one needs attention.

    A pass fails every minute until its cause is gone, so the reason's own cause is the last
    good pass, never the newest failed one's time.
    """
    ok_at = ln_cache.get_meta(conn, ln_cache.PASS_OK_AT)
    failed_at = ln_cache.get_meta(conn, ln_cache.PASS_FAILED_AT)
    failed = failed_at is not None and (ok_at is None or int(failed_at) >= int(ok_at))
    found.last_pass_ok_at = None if ok_at is None else int(ok_at)
    if failed and failed_at is not None:
        reason = _quoted(
            ln_cache.get_meta(conn, ln_cache.PASS_FAILED_REASON) or "unknown"
        )
        when = store_report.shown_time(int(failed_at), now)
        found.row("last watch pass", f"failed ({reason})")
        text = f"the last watch pass failed ({reason}) at {when}; the watch log has the detail"
        found.pass_failure = f"watch passes failed ({reason}) after {ok_at or 'none'}"
        found.reasons.append(
            store_report.MonitorReason(
                store_report.NEEDS_ATTENTION, text, cause=found.pass_failure
            )
        )
    elif ok_at is not None:
        found.row(
            "last watch pass", f"ok at {store_report.shown_time(int(ok_at), now)}"
        )
    else:
        found.row("last watch pass", _NONE)


def check_cache(
    found: _Found, host: Host, paths: Paths, budget: store_report.Budget
) -> None:
    """The cache's rows, read only; an unreadable cache needs attention.

    One locked past the wait cannot be judged: a writer held it, and nothing is wrong.
    """
    path = paths.cache_db
    try:
        conn = ln_store_read.open_readonly(
            path, timeout=lock_wait(budget, ln_read.READ_TIMEOUT_S)
        )
        if conn is None:
            found.row("cache", "none yet")
            return
        try:
            check_counts(found, conn)
            now = int(host.now().timestamp())
            check_failures(found, conn, now, paths.store_db, budget, host.home)
            check_last_pass(found, conn, host.now())
        finally:
            conn.close()
    except (sqlite3.Error, ValueError) as error:
        found.cache_read = False
        if lock_timed_out(error):
            why = "the cache was not read: another process held its lock"
            found.late("cache", "not read in time", why)
            return
        problem = f"the cache cannot be read ({type(error).__name__})"
        found.row("cache", "unreadable", store_report.MonitorReason(
            store_report.NEEDS_ATTENTION, problem, partial=True
        ))  # fmt: skip


def check_progress(found: _Found, host: Host, plist: Path) -> None:
    """No good pass in `STALE_AFTER_S` needs attention, unless the agent is known unloaded.

    With no pass on record the agent plist's change time stands in, so a fresh install is
    not flagged before its first pass can have finished. While the passes fail, this is
    that failure ten minutes on, so it has the same cause.
    """
    reference = found.last_pass_ok_at
    if reference is None:
        try:
            reference = int(plist.stat().st_mtime)
        except OSError:
            return  # removed meanwhile: the next status run sees it not installed
    now = host.now()
    if now.timestamp() - reference > STALE_AFTER_S:
        when = store_report.shown_time(reference, now)
        found.reasons.append(store_report.MonitorReason(
            store_report.NEEDS_ATTENTION, f"the watch agent has not finished a pass since {when}",
            cause=found.pass_failure or f"no watch pass since {reference}",
        ))  # fmt: skip


def check_config(found: _Found, host: Host) -> bool:
    """The albums folder's row; False, with a cannot-judge reason, when the config is bad."""
    try:
        albums = ln_paths.read_albums_dir(host.home)
    except store_config.ConfigError as error:
        found.row("config", "unreadable")
        text = _quoted(store_report.redact_home(str(error), host.home))
        found.reasons.append(
            store_report.Reason(
                store_report.CANNOT_JUDGE, f"the config cannot be read: {text}"
            )
        )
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
        refusal = store_report.redact_home(str(error), host.home)
        problem = f"the overrides file is refused: {_quoted(refusal)}"
        found.row("overrides", "refused", problem)
        return
    count = (
        len(overrides.artists)
        + len(overrides.covers)
        + len(overrides.albums)
        + len(overrides.songs)
    )
    found.row("overrides", _plural(count, "ruling"))


def _gather_windows(
    host: Host,
    *,
    budget_s: float | None = None,
    scheduler: agent_scheduler.Scheduler | None = None,
) -> store_report.StatusReport:
    """Windows status: Task Scheduler state, config, overrides, and cache health."""
    found = _Found()
    budget = store_report.Budget(host.launchctl.clock, budget_s)
    host = store_report.budgeted(host, budget)
    remaining_s = None if budget.deadline is None else budget.deadline - budget.clock()
    task_state = ln_win_agent.read_windows_task_state(
        host, scheduler=scheduler, budget_s=remaining_s
    )
    if task_state == "unknown":
        found.row(
            "task",
            task_state,
            store_report.Reason(
                store_report.CANNOT_JUDGE,
                f"the scheduled task {ln_win_agent.WATCH_TASK_NAME} could not be queried",
            ),
        )
    elif task_state == "absent":
        found.row(
            "task",
            task_state,
            f"the watch task {ln_win_agent.WATCH_TASK_NAME} is not installed",
        )
    elif task_state == "ready":
        found.row(
            "task",
            task_state,
            f"the watch task {ln_win_agent.WATCH_TASK_NAME} is not running",
        )
    else:
        # "running" is healthy; "disabled" is intentional and not a fault.
        found.row("task", task_state)
    if not check_config(found, host):
        return found.report()
    check_overrides(found, host)
    check_cache(found, host, ln_paths.paths_for(host.home), budget)
    return found.report()


def gather(
    host: Host,
    *,
    budget_s: float | None = None,
    scheduler: agent_scheduler.Scheduler | None = None,
) -> store_report.StatusReport:
    """Every check, each adding a row and, when wrong, a reason."""
    if host.platform == "win32":
        return _gather_windows(host, budget_s=budget_s, scheduler=scheduler)
    plist = ln_agents.plist_path(host.home, ln_agents.WATCH_LABEL)
    if not plist.exists():
        return store_report.StatusReport(
            (("watch agent", "not installed"),),
            (store_report.Reason(store_report.CANNOT_JUDGE, "not installed"),),
        )
    found = _Found()
    budget = store_report.Budget(host.launchctl.clock, budget_s)
    host = store_report.budgeted(host, budget)
    watch_expected = check_agent(found, host, "watch", ln_agents.WATCH_LABEL)
    if ln_agents.plist_path(host.home, ln_agents.DAILY_LABEL).exists():
        check_agent(found, host, "daily", ln_agents.DAILY_LABEL)
    else:
        found.row("daily agent", "not installed")
    if not check_config(found, host):
        return found.report()
    check_overrides(found, host)
    check_cache(found, host, ln_paths.paths_for(host.home), budget)
    if watch_expected and found.cache_read:
        check_progress(found, host, plist)
    return found.report()


def format_lines(report: store_report.StatusReport) -> list[str]:
    """What `status` prints: the verdict, each reason, then the rows as a table."""
    return store_report.format_lines(STEM, report)


def session_lines(host: Host) -> list[str]:
    """One line per reason, home redacted; none when not installed; never raises."""
    watch = ln_agents.WATCH_LABEL
    budget_s = store_report.SESSION_BUDGET_S
    return store_report.session_lines(
        STEM,
        DETAILS,
        host.home,
        installed=lambda: (
            ln_win_agent.read_windows_task_state(host, budget_s=budget_s) != "absent"
            if host.platform == "win32"
            else ln_agents.plist_path(host.home, watch).exists()
        ),
        gather=lambda: gather(store_report.session_host(host), budget_s=budget_s),
    )
