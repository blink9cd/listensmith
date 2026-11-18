"""`status`: the Monitor's health as rows and reasons, its JSON, and the session-start lines.

`gather_status` checks, in order: the agent's plist (absent is "not installed", which
cannot be judged, exit 2, and nothing else is asked), the agent's state in launchd, the
installed app and its strict signature, and `settings.json`. Each check adds rows and,
when something is wrong, a reason: "needs attention" (exit 1) for something a person
should act on, or "cannot judge" (exit 2, which outranks it) when a check got no answer.

A loaded agent's process is read from the same `launchctl print`, through
`launchd_agent.print_fields`. A running app is healthy, and so is one not running whose
last exit was 0 or that has not exited yet: Quit exits 0 and keeps the app closed until
the next login, so a closed app is the choice of whoever quit it. One whose
last exit code was not 0, or that a signal ended (a crash), needs attention, since it
never started or keeps crashing. The print's text is an undocumented format, so a print
these fields cannot be read from adds no reason, never a cannot-judge one: the agent's
loaded state, read from the exit code, is the documented signal.

The settings are read without following a link and at most `SETTINGS_MAX_BYTES`, then
checked as the app checks them (`mon_layout.parse_settings`); a file they name that is
gone (the interpreter, the dispatcher, or the scrobbler, after a checkout moved) needs
attention, since every status row the app shows would then fail. Settings that name no
scrobbler are fine: install was given none, and the app then shows no Scrobbler row.

The report frame is the store's `store_report`, which every listensmith role shares: the
exit code, the text form, the status JSON object (`tool` is `monitor`), and the session
lines, which say nothing when the agent is not installed, one line per reason otherwise
with the home folder written as `$HOME`, and one line naming only the exception's type,
never a traceback, when the check itself fails. Every launchctl and codesign call a
session check makes is clamped to what remains of `store_report.SESSION_BUDGET_S`.

Entry point assumptions: imported by the Monitor's modules, with `src/`, the store's
`src/`, signed_app's ``src/``, and the shared libraries on `sys.path`.
"""

from __future__ import annotations

import dataclasses
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import atomic_write
import contract
import launchd_agent
import mon_bundle
import mon_layout
import store_report
from mon_host import Host
from mon_layout import Layout, MonPaths
from swgate_model import RunFn

#: The tool's name in the status JSON object.
JSON_TOOL: Final = "monitor"
#: What every text line and session line starts with.
STEM: Final = "listensmith monitor"
#: The command a session line points its reader at.
DETAILS: Final = f"{contract.DISPATCHER_COMMAND} monitor status"
#: The bound on one codesign --verify of the installed app.
VERIFY_TIMEOUT_S: Final = 10.0
#: The largest settings file read: the real one is a few hundred bytes.
SETTINGS_MAX_BYTES: Final = 64 * 1024
#: launchctl print's state for a running process; any other is shown as printed.
RUNNING: Final = "running"
#: The process row when the print has no state field.
PROCESS_UNKNOWN: Final = "unknown"


class _Found(store_report.Found):
    """The rows and reasons gathered so far, with cannot-judge rows too."""

    def cannot(self, label: str, value: str, why: str) -> None:
        """Add a row and a cannot-judge reason."""
        self.rows.append((label, value))
        self.reasons.append(store_report.Reason(store_report.CANNOT_JUDGE, why))


def _clamp_tools(run: RunFn, budget: store_report.Budget) -> RunFn:
    """The tool runner with each call's timeout clamped; nothing started once spent."""

    def clamped(
        argv: Sequence[str], *, cwd: Path, timeout: float
    ) -> subprocess.CompletedProcess[str]:
        remaining = budget.timeout(timeout)
        if remaining <= 0:
            raise subprocess.TimeoutExpired(list(argv), 0)
        return run(argv, cwd=cwd, timeout=remaining)

    return clamped


def _budgeted(host: Host, budget: store_report.Budget) -> Host:
    """`host` with its launchctl and codesign calls clamped to `budget`."""
    launchctl = dataclasses.replace(
        host.launchctl, run=budget.clamp(host.launchctl.run)
    )
    return dataclasses.replace(
        host, launchctl=launchctl, run=_clamp_tools(host.run, budget)
    )


def process_judgment(fields: launchd_agent.PrintFields) -> tuple[str, str | None]:
    """The process row's value, and the problem with it or None, from a loaded print.

    A failed exit or a signal is a problem; exit 0, no exit yet, and a print with no
    state field are not.
    """
    if fields.state is None:
        return PROCESS_UNKNOWN, None
    if fields.state == RUNNING:
        return RUNNING, None
    # Any other state is shown as launchd says it ("not running", "spawn scheduled").
    if fields.last_signal is not None:
        return fields.state, f"the app was last ended by a signal: {fields.last_signal}"
    if fields.last_exit_code:
        return fields.state, f"the app last exited {fields.last_exit_code}"
    return fields.state, None


def check_agent(found: _Found, host: Host, layout: Layout) -> None:
    """The agent's and its process's rows; absent or a failed app needs attention.

    An unexpected answer from launchctl cannot judge.
    """
    reading = launchd_agent.print_service(host.launchctl, layout.launchd_label)
    state = reading.state
    if state is launchd_agent.AgentState.UNKNOWN:
        found.cannot("agent", state.value, "launchctl gave an unexpected answer")
        return
    if state is not launchd_agent.AgentState.LOADED:
        found.row("agent", state.value, f"the agent is {state.value}, not loaded")
        return
    found.row("agent", state.value)
    found.row("process", *process_judgment(launchd_agent.print_fields(reading.stdout)))


def check_app(found: _Found, host: Host, layout: Layout, paths: MonPaths) -> None:
    """The app's row: missing, or failing its strict signature check, needs attention."""
    bundle = paths.app_bundle
    if not mon_bundle.bundle_executable(bundle, layout).is_file():
        found.row("app", "missing", f"the app is missing: {bundle}")
        return
    try:
        done = host.run(
            mon_bundle.verify_argv(bundle), cwd=paths.data_dir, timeout=VERIFY_TIMEOUT_S
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        found.cannot(
            "app", "unchecked", f"codesign could not run ({type(error).__name__})"
        )
        return
    # codesign's own output is not shown: it names the signing certificate.
    problem = None
    if done.returncode != 0:
        problem = f"the app fails codesign --verify --strict (exit {done.returncode})"
    found.row("app", "signed" if problem is None else "signature fails", problem)


def _read_settings(paths: MonPaths) -> bytes:
    """The settings file's bytes, read without following a link, at most the cap."""
    return atomic_write.read_bytes_nofollow(
        paths.settings_file, max_bytes=SETTINGS_MAX_BYTES
    ).data


def check_settings(found: _Found, paths: MonPaths) -> None:
    """The settings' rows: missing, unreadable, refused, or naming a gone file."""
    try:
        settings = mon_layout.parse_settings(_read_settings(paths))
    except FileNotFoundError:
        found.row(
            "settings",
            "missing",
            f"no settings at {paths.settings_file}; run monitor install",
        )
        return
    except OSError as error:
        found.row(
            "settings",
            "unreadable",
            f"the settings cannot be read ({type(error).__name__})",
        )
        return
    except mon_layout.SettingsError as error:
        found.row("settings", "refused", f"the settings are refused: {error}")
        return
    named: list[tuple[str, Path | None]] = [
        (key, getattr(settings, key)) for key in mon_layout.SETTINGS_FILE_KEYS
    ]
    gone = [
        f"{key} ({path})"
        for key, path in named
        if path is not None and not path.is_file()
    ]
    if gone:
        found.row(
            "settings",
            "names a missing file",
            f"the settings name a missing file: {', '.join(gone)}; run monitor install",
        )
    else:
        found.row("settings", "ok")
    found.row("relay", settings.relay_url)


def gather_status(
    host: Host, layout: Layout, *, budget_s: float | None = None
) -> store_report.StatusReport:
    """Every check, each adding rows and, when wrong, a reason."""
    paths = layout.paths(host.home)
    if not paths.launch_agent_plist.exists():
        return store_report.StatusReport(
            (("agent", "not installed"),),
            (store_report.Reason(store_report.CANNOT_JUDGE, "not installed"),),
        )
    found = _Found()
    host = _budgeted(host, store_report.Budget(host.clock, budget_s))
    check_agent(found, host, layout)
    check_app(found, host, layout, paths)
    check_settings(found, paths)
    return found.report()


def format_lines(report: store_report.StatusReport) -> list[str]:
    """What `status` prints: the verdict, each reason, then the rows as a table."""
    return store_report.format_lines(STEM, report)


def report_json(report: store_report.StatusReport) -> dict[str, object]:
    """`report` as the status JSON object every listensmith role prints."""
    return store_report.report_json(report, tool=JSON_TOOL)


def session_lines(host: Host, layout: Layout) -> list[str]:
    """One line per reason, home redacted; none when not installed; never raises."""
    plist = layout.paths(host.home).launch_agent_plist
    return store_report.session_lines(
        STEM,
        DETAILS,
        host.home,
        installed=plist.exists,
        gather=lambda: gather_status(
            host, layout, budget_s=store_report.SESSION_BUDGET_S
        ),
    )


def layout_failure_line() -> str:
    """The one session line for a layout the tool cannot trust; it names no path."""
    return (
        f"{STEM}: session check failed -- the layout file cannot be trusted; "
        f"details: {DETAILS}"
    )
