#!/usr/bin/env python3
"""tray: the command line of ListenSmith's Windows system tray and PageApp backend.

Manages the Windows taskbar tray for ListenSmith through `tray_kit`:
`--mode install` publishes `ListenSmith.exe`, writes `settings.json` and `page-app.json`,
registers `local.listensmith.tray` and the 5-minute `local.listensmith.tray-check` task,
and runs an initial status check; `--mode uninstall` removes both scheduled tasks and the
Start-menu shortcut while keeping data files; `--mode status` reports tray and check-task
health; `--mode enable` / `--mode disable` toggle both tasks in lockstep; `--mode check`
polls `store`, `relay`, and `windows_adapter`, updates `tray.json`, and sends deduplicated
Windows toasts; and `--mode action` handles interactive `PageAppWindow` bridge requests.

Entry point assumptions: run as a script, invoked by `listensmith.py tray`, or imported
for `main` by the test suite.
"""

from __future__ import annotations

import argparse
import dataclasses
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

#: This file, resolved.
ENTRY_SCRIPT: Final = Path(__file__).resolve()
#: This tray's layout file, beside this script.
LAYOUT_FILE: Final = ENTRY_SCRIPT.parent / "layout.json"
#: Shared workspace libraries imported directly by this module and `src/`.
LIBRARIES: Final = (
    "tray_kit",
    "agent_scheduler",
    "atomic_write",
    "bounded_run",
    "desktop_notify",
    "help_formatter",
    "schtasks_agent",
    "status_report",
    "stdio_utf8",
)


def _find_library(name: str, start: Path) -> Path:
    """Locate `<name>/<name>.py` at the repository root, beside `tray/`."""
    candidate = start.parents[1] / name
    if (candidate / f"{name}.py").is_file():
        return candidate
    raise ImportError(f"{start.name}: library {name} not found")


def _put_first(folder: Path) -> None:
    """Insert *folder* at the front of `sys.path` when not already present."""
    text = str(folder)
    if text not in sys.path:
        sys.path.insert(0, text)


def _bootstrap(start: Path = ENTRY_SCRIPT) -> None:
    """Put private tray modules, `windows_adapter/src`, and shared libraries on `sys.path`."""
    _put_first(start.parent / "src")
    _put_first(start.parents[1] / "windows_adapter" / "src")
    for folder in (_find_library(name, start) for name in LIBRARIES):
        _put_first(folder)


_bootstrap()

import agent_scheduler  # noqa: E402 - after sys.path bootstrap
import help_formatter  # noqa: E402 - after sys.path bootstrap
import ls_tray_actions  # noqa: E402 - after sys.path bootstrap
import ls_tray_check  # noqa: E402 - after sys.path bootstrap
import ls_tray_config  # noqa: E402 - after sys.path bootstrap
import schtasks_agent  # noqa: E402 - after sys.path bootstrap
import status_report  # noqa: E402 - after sys.path bootstrap
import stdio_utf8  # noqa: E402 - after sys.path bootstrap
import tray_kit  # noqa: E402 - after sys.path bootstrap
import wa_swap  # noqa: E402 - after sys.path bootstrap

#: Supported CLI modes.
MODES: Final = (
    "install",
    "uninstall",
    "status",
    "enable",
    "disable",
    "check",
    "action",
)
#: Exit code for option misuse, layout errors, or pre-write refusals.
EXIT_CANNOT: Final = 2

EPILOG: Final = (
    "Prerequisites: Windows 10 or 11, Python 3.12 or later, the .NET 10 SDK (dotnet) "
    "for --mode install, and LOCALAPPDATA and APPDATA set in the environment. "
    "Run order: run --mode install once to publish ListenSmith.exe, register the tray "
    "and 5-minute check task, and open the tray icon; then install and manage store, "
    "relay, and windows_adapter from the tray's PageApp window. Use --mode status "
    "(add --json for one-line ASCII JSON), --mode enable / --mode disable to toggle "
    "Start at login and background polling together, --mode check [--no-notify] to "
    "refresh tray.json on demand, --mode action --request FILE for PageApp bridge "
    "requests, and --mode uninstall to remove scheduled tasks and the Start-menu "
    "shortcut while keeping data files. Exit codes: 0 done or healthy (or off for "
    "status); 1 installed but not confirmed running, or needs attention for status; "
    "2 invalid options, refusal, failure, or cannot judge for status."
)


class UsageError(Exception):
    """An option was passed with a mode it does not belong to."""


def shell_project_path() -> Path:
    """Return the path to `TrayKit.Shell.csproj`, derived from `tray_kit`'s location."""
    kit_dir = Path(tray_kit.__file__).resolve().parent
    return kit_dir / "windows" / "Shell" / "TrayKit.Shell.csproj"


def real_host() -> tray_kit.TrayHost:  # pragma: no cover - real Windows host seam
    """Build a `TrayHost` wired to the real Windows host (Task Scheduler and dotnet)."""
    return tray_kit.real_host(shell_project_path())


def build_parser(prog: str | None = None) -> argparse.ArgumentParser:
    """Build the CLI parser; every argument is a named option."""
    parser = argparse.ArgumentParser(
        prog=prog,
        description=(
            "Install, uninstall, check, and operate ListenSmith's Windows system tray."
        ),
        epilog=EPILOG,
        formatter_class=help_formatter.UnsetHidingFormatter,
    )
    parser.add_argument("--mode", required=True, choices=MODES, help="action to run")
    parser.add_argument(
        "--json",
        action="store_true",
        help="for --mode status: emit one-line ASCII status_report JSON",
    )
    parser.add_argument(
        "--no-notify",
        action="store_true",
        help="for --mode check: update tray.json without sending desktop toasts",
    )
    parser.add_argument(
        "--request",
        default=None,
        metavar="FILE",
        help="for --mode action: path to the PageApp JSON bridge request file",
    )
    parser.add_argument(
        "--action",
        default=None,
        metavar="NAME",
        help="for --mode action: explicit PageApp action name",
    )
    return parser


def _check_pairing(args: argparse.Namespace) -> None:
    """Refuse options passed with a mode that does not accept them."""
    if args.json and args.mode != "status":
        raise UsageError("--json is for --mode status only")
    if args.no_notify and args.mode != "check":
        raise UsageError("--no-notify is for --mode check only")
    if args.request is not None and args.mode != "action":
        raise UsageError("--request is for --mode action only")
    if args.action is not None and args.mode != "action":
        raise UsageError("--action is for --mode action only")
    if args.mode == "action" and args.request is None:
        raise UsageError("--mode action requires --request")


def _check_task_row(host: tray_kit.TrayHost) -> tuple[str, str]:
    """Read `local.listensmith.tray-check` state as a `(label, value)` status row."""
    reading = host.scheduler.read(ls_tray_config.CHECK_JOB_NAME)
    if reading.state is agent_scheduler.JobState.INSTALLED:
        state_text = "running" if reading.running else "installed (5m)"
    elif reading.state is agent_scheduler.JobState.DISABLED:
        state_text = "disabled"
    elif reading.state is agent_scheduler.JobState.ABSENT:
        state_text = "not installed"
    else:
        state_text = f"unknown ({reading.why or 'unreadable'})"
    return ("check task", state_text)


def _run_install(
    host: tray_kit.TrayHost,
    layout: tray_kit.TrayLayout,
    *,
    home: Path,
    run: ls_tray_check.RunFn,
) -> int:
    """Install ListenSmith tray, `page-app.json`, 5-minute check task, and initial `tray.json`."""
    data_dir = layout.paths(host.local_app_data).data_dir
    settings = ls_tray_config.build_settings(
        layout,
        data_dir,
        relay_url=ls_tray_config.relay_base_url(home),
        interpreter=sys.executable,
    )
    code = tray_kit.install_tray(host, layout, settings)
    if code == EXIT_CANNOT:
        return code

    page_app_path = data_dir / ls_tray_config.PAGE_APP_NAME
    if wa_swap.is_link_if_present(page_app_path):
        print(
            f"ERROR: {page_app_path} is a symbolic link or reparse point; refusing to overwrite it",
            file=host.err,
        )
        return EXIT_CANNOT
    ls_tray_config.write_page_app_settings(page_app_path, interpreter=sys.executable)

    try:
        pythonw = schtasks_agent.pythonw_beside(sys.executable)
    except (ValueError, schtasks_agent.SchtasksError):
        pythonw = sys.executable

    try:
        host.scheduler.install(ls_tray_config.check_job_spec(pythonw))
        host.scheduler.set_enabled(ls_tray_config.CHECK_JOB_NAME, True)
    except agent_scheduler.SchedulerError as error:
        print(
            f"ERROR: could not register {ls_tray_config.CHECK_JOB_NAME}: {error}",
            file=host.err,
        )
        return EXIT_CANNOT

    ls_tray_check.run_check(
        data_dir, interpreter=sys.executable, run=run, send_notify=False
    )
    return code


def _run_uninstall(host: tray_kit.TrayHost, layout: tray_kit.TrayLayout) -> int:
    """Remove `local.listensmith.tray-check` and uninstall the tray via `tray_kit`."""
    try:
        host.scheduler.uninstall(ls_tray_config.CHECK_JOB_NAME)
    except agent_scheduler.SchedulerError as error:
        print(
            f"ERROR: could not uninstall {ls_tray_config.CHECK_JOB_NAME}: {error}",
            file=host.err,
        )
        return EXIT_CANNOT
    return tray_kit.uninstall_tray(host, layout)


def _run_status(
    host: tray_kit.TrayHost, layout: tray_kit.TrayLayout, *, as_json: bool
) -> int:
    """Print tray + check-task health report in text or JSON form."""
    report = tray_kit.check_tray(host, layout)
    combined = dataclasses.replace(report, rows=(*report.rows, _check_task_row(host)))
    if as_json:
        print(status_report.report_json(combined), file=host.out)
    else:
        for line in status_report.format_lines(combined):
            print(line, file=host.out)
    return combined.exit_code


def _run_switch(
    host: tray_kit.TrayHost, layout: tray_kit.TrayLayout, *, on: bool
) -> int:
    """Toggle `local.listensmith.tray` and `local.listensmith.tray-check` in lockstep."""
    code = tray_kit.switch_login(host, layout, on=on)
    if code != 0:
        return code
    reading = host.scheduler.read(ls_tray_config.CHECK_JOB_NAME)
    if reading.state in (
        agent_scheduler.JobState.INSTALLED,
        agent_scheduler.JobState.DISABLED,
    ):
        try:
            host.scheduler.set_enabled(ls_tray_config.CHECK_JOB_NAME, on)
        except agent_scheduler.SchedulerError as error:
            print(
                f"ERROR: could not update {ls_tray_config.CHECK_JOB_NAME}: {error}",
                file=host.err,
            )
            return EXIT_CANNOT
    return 0


def main(
    argv: Sequence[str] | None = None,
    *,
    prog: str | None = None,
    host: tray_kit.TrayHost | None = None,
    host_factory: Callable[[], tray_kit.TrayHost] = real_host,
    home: Path | None = None,
    layout_file: Path = LAYOUT_FILE,
    run: ls_tray_check.RunFn = ls_tray_check.default_run,
    notify_fn: ls_tray_check.NotifyFn = ls_tray_check.default_notify,
    http_fn: ls_tray_actions.HttpFn = ls_tray_actions.default_http,
) -> int:
    """Run one CLI mode and return its exit code."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    args = build_parser(prog=prog).parse_args(argv)
    active_host: tray_kit.TrayHost | None = host
    active_home = Path.home() if home is None else home
    try:
        _check_pairing(args)
        layout = tray_kit.load_layout(layout_file)
        if active_host is None:
            active_host = host_factory()
        data_dir = layout.paths(active_host.local_app_data).data_dir
        if args.mode == "check":
            ls_tray_check.run_check(
                data_dir,
                interpreter=sys.executable,
                run=run,
                send_notify=not args.no_notify,
                notify_fn=notify_fn,
            )
            return 0
        if args.mode == "action":
            return ls_tray_actions.run_action(
                Path(args.request),
                explicit_action=args.action,
                home=active_home,
                data_dir=data_dir,
                out=active_host.out,
                err=active_host.err,
                interpreter=sys.executable,
                run=run,
                http_fn=http_fn,
            )
        if args.mode == "install":
            return _run_install(active_host, layout, home=active_home, run=run)
        if args.mode == "uninstall":
            return _run_uninstall(active_host, layout)
        if args.mode == "status":
            return _run_status(active_host, layout, as_json=args.json)
        return _run_switch(active_host, layout, on=(args.mode == "enable"))
    except (UsageError, tray_kit.LayoutError, ValueError, OSError) as error:
        err_stream = active_host.err if active_host is not None else sys.stderr
        print(f"ERROR: {error}", file=err_stream)
        return EXIT_CANNOT


if __name__ == "__main__":  # pragma: no cover - CLI entry point; main() is tested
    sys.exit(main(sys.argv[1:]))
