"""`status`: the Monitor's health as rows and reasons, its JSON, and the session-start lines.

`gather_status` checks, in order: the agent's switch in launchd's override record (a
switched-off agent is the `off` report, exit 0, ahead of every other check), the agent's
plist (absent is "not installed", which cannot be judged, exit 2, and nothing else is
asked), the agent's state in launchd, the installed app and its strict signature, and
`settings.json`. Each check adds rows and, when something is wrong, a reason: "needs
attention" (exit 1) for something a person should act on, or "cannot judge" (exit 2, which
outranks it) when a check got no answer. A check that only ran out of time marks its
reason `timed_out`: with nothing else wrong the exit is 75, and any other reason decides
the code without it. An absent agent whose switch was read late is such a reason too,
since it may be switched off.

The agent and app checks are the kit's (`mk_status.check_agent` and `check_app`): a
running app is healthy, and so is one not running whose last exit was 0 or that has not
exited yet; one whose last exit was not 0, or that a signal ended, needs attention; the
launch-constraint row names the key launchd's constraint on the app is checked by
(`none`, `cdhash`, `signing-identity`, or `other`); codesign that does not finish or
cannot start cannot judge.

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
session check makes is clamped to what remains of `store_report.SESSION_BUDGET_S`, and
each launchctl call to the short session limit besides (`store_report.session_host`).
`status --json` runs within `store_report.JSON_BUDGET_S`, each launchctl call held to its
share (`store_report.BUDGETED_CALL_TIMEOUT_S`), so codesign is always really asked.

Entry point assumptions: imported by the Monitor's modules, with `src/`, the store's
`src/`, the kit's `src/`, and the shared libraries on `sys.path`.
"""

from __future__ import annotations

import dataclasses
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import app_location
import atomic_write
import contract
import mk_status
import mon_apple_music
import mon_layout
import mon_podcasts
import mon_spotify
import store_report
from app_host import Host
from mk_layout import Layout, Paths
from swgate_model import RunFn

#: The tool's name in the status JSON object.
JSON_TOOL: Final = "monitor"
#: What every text line and session line starts with.
STEM: Final = "listensmith monitor"
#: The command a session line points its reader at.
DETAILS: Final = f"{contract.DISPATCHER_COMMAND} monitor status"
#: The largest settings file read: the real one is a few hundred bytes.
SETTINGS_MAX_BYTES: Final = 64 * 1024
#: The row an off report carries.
OFF_ROW: Final = ("agent", "switched off")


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
    launchctl = store_report.budgeted_launchctl(host.launchctl, budget)
    return dataclasses.replace(
        host, launchctl=launchctl, run=_clamp_tools(host.run, budget)
    )


def _carry(
    found: store_report.Found,
    rows: list[mk_status.Row],
    reasons: list[mk_status.Reason],
) -> None:
    """Add the kit's rows and reasons to `found` as they are, timeout marks and all."""
    found.rows.extend(rows)
    found.reasons.extend(reasons)


def check_agent(
    found: store_report.Found,
    host: Host,
    layout: Layout,
    switch: Sequence[mk_status.Reason],
) -> None:
    """The agent's, its process's, and its launch constraint's rows (the kit's check).

    `switch` is what reading the agent's switch gave, so an absent agent is not called
    broken when nobody could read whether it is switched off.
    """
    _carry(found, *mk_status.check_agent(host, layout.launchd_label, switch=switch))


def check_app(
    found: store_report.Found, host: Host, layout: Layout, paths: Paths
) -> None:
    """The app's row: missing, or failing its strict signature check, needs attention."""
    legacy = (
        (
            paths.legacy_bundle,
            layout.bundle_id,
            app_location.agent_plists(paths.launch_agents_dir),
        )
        if paths.legacy_bundle != paths.app_bundle
        else None
    )
    _carry(
        found,
        *mk_status.check_app(
            host, paths.app_bundle, executable=layout.executable, legacy=legacy
        ),
    )


def _read_settings(paths: Paths) -> bytes:
    """The settings file's bytes, read without following a link, at most the cap."""
    return atomic_write.read_bytes_nofollow(
        paths.settings_file, max_bytes=SETTINGS_MAX_BYTES
    ).data


def check_settings(
    found: store_report.Found, paths: Paths
) -> mon_layout.Settings | None:
    """The settings' rows: missing, unreadable, refused, or naming a gone file."""
    try:
        settings = mon_layout.parse_settings(_read_settings(paths))
    except FileNotFoundError:
        found.row(
            "settings",
            "missing",
            f"no settings at {paths.settings_file}; run monitor install",
        )
        return None
    except OSError as error:
        found.row(
            "settings",
            "unreadable",
            f"the settings cannot be read ({type(error).__name__})",
        )
        return None
    except mon_layout.SettingsError as error:
        found.row("settings", "refused", f"the settings are refused: {error}")
        return None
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
    return settings


def check_apple_music(
    found: store_report.Found,
    host: Host,
    layout: Layout,
    settings: mon_layout.Settings | None,
) -> None:
    """Optional Apple Music adapter row; quiet when the adapter is not installed."""
    if not mon_layout.apple_music_installed(host.home, layout):
        return
    if settings is None:
        return
    argv = mon_apple_music.status_argv(str(settings.python), str(settings.listensmith))
    try:
        done = host.run(argv, cwd=host.home, timeout=mon_apple_music.STATUS_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        found.rows.append((mon_apple_music.TOOL_NAME, "timed out"))
        found.reasons.append(
            mk_status.Reason(
                mk_status.CANNOT_JUDGE,
                "apple-music status timed out",
                timed_out=True,
            )
        )
        return
    except OSError as exc:
        found.rows.append((mon_apple_music.TOOL_NAME, "unchecked"))
        found.reasons.append(
            mk_status.Reason(
                mk_status.CANNOT_JUDGE,
                f"apple-music status could not start ({type(exc).__name__})",
            )
        )
        return
    report, parse_error = mon_apple_music.parse_status_json(
        done.stdout, done.returncode
    )
    if parse_error is not None or report is None:
        found.rows.append((mon_apple_music.TOOL_NAME, "unreadable"))
        found.reasons.append(
            mk_status.Reason(
                mk_status.CANNOT_JUDGE, f"apple-music status unreadable ({parse_error})"
            )
        )
        return
    if report.exit_code == 0:
        found.row(mon_apple_music.TOOL_NAME, "ok")
    elif report.exit_code == mon_apple_music.TIMED_OUT_EXIT_CODE:
        found.rows.append((mon_apple_music.TOOL_NAME, "timed out"))
        found.reasons.append(
            mk_status.Reason(
                mk_status.CANNOT_JUDGE,
                "apple-music status timed out",
                timed_out=True,
            )
        )
    elif report.exit_code == 1:
        found.row(mon_apple_music.TOOL_NAME, "needs attention", report.detail)
    else:
        found.rows.append((mon_apple_music.TOOL_NAME, "cannot judge"))
        found.reasons.append(mk_status.Reason(mk_status.CANNOT_JUDGE, report.detail))


def check_spotify(found: store_report.Found, home: Path, layout: Layout) -> None:
    """Optional Spotify adapter row; quiet when the adapter is not installed."""
    if not mon_layout.spotify_installed(home, layout):
        return
    payload, error = mon_spotify.read_status_file(
        mon_layout.spotify_status_path(home, layout)
    )
    if error == "missing":
        found.rows.append(("spotify", "status file missing"))
        found.reasons.append(
            mk_status.Reason(
                mk_status.CANNOT_JUDGE, "spotify adapter status file not found"
            )
        )
        return
    if error is not None or payload is None:
        found.row(
            "spotify",
            "unreadable",
            f"spotify status file cannot be read ({error})",
        )
        return
    problems = mon_spotify.evaluate_status(payload)
    if problems:
        found.row(
            "spotify",
            "needs attention",
            "; ".join(text for text, _cause in problems),
        )
    else:
        found.row("spotify", "ok")


def check_podcasts(found: store_report.Found, home: Path, layout: Layout) -> None:
    """Optional Podcasts adapter row; quiet when the adapter is not installed."""
    if not mon_layout.podcasts_installed(home, layout):
        return
    payload, error = mon_podcasts.read_status_file(
        mon_layout.podcasts_status_path(home, layout)
    )
    if error == "missing":
        found.rows.append(("podcasts", "status file missing"))
        found.reasons.append(
            mk_status.Reason(
                mk_status.CANNOT_JUDGE, "podcasts adapter status file not found"
            )
        )
        return
    if error is not None or payload is None:
        found.row(
            "podcasts",
            "unreadable",
            f"podcasts status file cannot be read ({error})",
        )
        return
    problems = mon_podcasts.evaluate_status(payload)
    if problems:
        found.row(
            "podcasts",
            "needs attention",
            "; ".join(text for text, _cause in problems),
        )
    else:
        found.row("podcasts", "ok")


def _as_store_report(report: mk_status.StatusReport) -> store_report.StatusReport:
    """View a kit report through the store's report frame."""
    return store_report.StatusReport(report.rows, report.reasons)


def gather_status(
    host: Host, layout: Layout, *, budget_s: float | None = None
) -> mk_status.StatusReport:
    """Every check, each adding rows and, when wrong, a reason; off ahead of them all."""
    host = _budgeted(host, store_report.Budget(host.clock, budget_s))
    is_off, switch_rows, switch_reasons = mk_status.check_switch(
        host, layout.launchd_label
    )
    if is_off:
        return mk_status.off_report(JSON_TOOL, (OFF_ROW,))
    paths = layout.paths(host.home)
    if not paths.launch_agent_plist.exists():
        return mk_status.StatusReport(
            JSON_TOOL,
            (*switch_rows, ("agent", "not installed")),
            (
                *switch_reasons,
                mk_status.Reason(mk_status.CANNOT_JUDGE, "not installed"),
            ),
        )
    found = store_report.Found()
    _carry(found, switch_rows, switch_reasons)
    check_agent(found, host, layout, switch_reasons)
    check_app(found, host, layout, paths)
    settings = check_settings(found, paths)
    check_apple_music(found, host, layout, settings)
    check_spotify(found, host.home, layout)
    check_podcasts(found, host.home, layout)
    return mk_status.StatusReport(JSON_TOOL, tuple(found.rows), tuple(found.reasons))


def format_lines(report: mk_status.StatusReport) -> list[str]:
    """What `status` prints: the verdict, each reason, then the rows as a table."""
    if report.off:
        return mk_status.format_lines(report, stem=STEM)
    return store_report.format_lines(STEM, _as_store_report(report))


def report_json(report: mk_status.StatusReport) -> dict[str, object]:
    """`report` as the status JSON object every listensmith role prints."""
    return store_report.framed_json(report)


def session_lines(host: Host, layout: Layout) -> list[str]:
    """One line per reason, home redacted; none when not installed or off; never raises."""
    plist = layout.paths(host.home).launch_agent_plist
    return store_report.session_lines(
        STEM,
        DETAILS,
        host.home,
        installed=plist.exists,
        gather=lambda: _as_store_report(
            gather_status(
                store_report.session_host(host),
                layout,
                budget_s=store_report.SESSION_BUDGET_S,
            )
        ),
    )


def layout_failure_line() -> str:
    """The one session line for a layout the tool cannot trust; it names no path."""
    return (
        f"{STEM}: session check failed -- the layout file cannot be trusted; "
        f"details: {DETAILS}"
    )
