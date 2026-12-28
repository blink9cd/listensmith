"""Listensmith Windows SMTC adapter CLI: build, serve, status, allow, and ignore.

Runs as ``python listensmith.py windows <command>`` or standalone as
``windows_adapter.py <command>``. Manages building and running the .NET 10 Windows
SMTC host (``WindowsAdapter.Host.exe``), inspecting its runtime health snapshot
(``status.json``), and managing the three-bucket player allow/ignore lists in
``~/.config/listensmith/windows.json``.

All shared libraries (``stdio_utf8``, ``help_formatter``, and ``atomic_write``) are
located at runtime via ``projects/listensmith/store/src/store_libs.py`` so no absolute
paths are hardcoded.

Entry point assumptions: run as a script, or imported for ``main`` by ``listensmith.py``.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final, TypeAlias

_HERE: Final = Path(__file__).resolve().parent
#: Private helpers folder beside this entry script.
SRC_DIR: Final = _HERE / "src"
#: Shared libraries located through the project's single ``store_libs`` lookup.
_LIBRARIES: Final = (
    "stdio_utf8",
    "help_formatter",
    "atomic_write",
    "bounded_run",
    "schtasks_agent",
    "agent_scheduler",
)

sys.path.insert(0, str(SRC_DIR))
sys.path.append(str(_HERE.parent / "store" / "src"))
import store_libs  # noqa: E402 - import follows the sys.path bootstrap above

sys.path += [
    str(folder) for folder in store_libs.library_folders(_LIBRARIES, SRC_DIR / "_")
]

import help_formatter  # noqa: E402 - on sys.path after store_libs lookup
import stdio_utf8  # noqa: E402 - on sys.path after store_libs lookup
import wa_ops  # noqa: E402 - on sys.path via SRC_DIR above
import wa_win_agent  # noqa: E402 - on sys.path via SRC_DIR above

# Re-exported constants and types for callers and tests.
AdapterHost = wa_ops.AdapterHost
AdapterOps = wa_ops.AdapterOps
DEFAULT_BUILD_CONFIG = wa_ops.DEFAULT_BUILD_CONFIG
DEFAULT_CONFIG_DISPLAY = wa_ops.DEFAULT_CONFIG_DISPLAY
DEFAULT_OPS = wa_ops.DEFAULT_OPS

#: Parser epilog documenting prerequisites and exit codes.
_EPILOG: Final = (
    "Prerequisites: Python 3.12+ and Windows 10 2004+ (build 19041) or Windows 11. "
    "build needs the .NET 10 SDK; serve needs a built WindowsAdapter.Host.exe. "
    "Exit codes: 0 done or status healthy; 1 build, host, config, or status degraded "
    "failure; 2 refused, invalid arguments, missing executable, or status file not found."
)

Handler: TypeAlias = Callable[
    [argparse.Namespace, wa_ops.AdapterHost, wa_ops.AdapterOps, str], int
]
_Commands: TypeAlias = "argparse._SubParsersAction[stdio_utf8.EscapingArgumentParser]"


def real_host() -> wa_ops.AdapterHost:  # pragma: no cover - real host seam
    """Return this process's host context with this file's directory."""
    return wa_ops.AdapterHost(
        home=Path.home(),
        adapter_dir=_HERE,
        out=sys.stdout,
        err=sys.stderr,
    )


def run_build(
    args: argparse.Namespace,
    host: wa_ops.AdapterHost,
    ops: wa_ops.AdapterOps,
    _prog: str,
) -> int:
    """Build ``WindowsAdapter.slnx`` with ``dotnet build -warnaserror``."""
    return wa_ops.build_adapter(host, configuration=args.configuration, ops=ops)


def run_serve(
    args: argparse.Namespace,
    host: wa_ops.AdapterHost,
    ops: wa_ops.AdapterOps,
    prog: str,
) -> int:
    """Run ``WindowsAdapter.Host.exe`` in the foreground."""
    return wa_ops.serve_adapter(host, config_arg=args.config, prog=prog, ops=ops)


def run_status(
    args: argparse.Namespace,
    host: wa_ops.AdapterHost,
    ops: wa_ops.AdapterOps,
    prog: str,
) -> int:
    """Read ``status.json`` and print human-readable or ``--json`` output."""
    task_state = (
        ops.read_task_state(host)
        if ops.read_task_state is not None
        else wa_win_agent.read_windows_task_state(host)
    )
    return wa_ops.report_status(
        host,
        as_json=args.json,
        config_arg=args.config,
        prog=prog,
        ops=ops,
        task_state=task_state,
    )


def run_allow(
    args: argparse.Namespace,
    host: wa_ops.AdapterHost,
    _ops: wa_ops.AdapterOps,
    _prog: str,
) -> int:
    """Add ``--player`` to ``allowed_players`` in ``windows.json``."""
    return wa_ops.allow_player(
        host, player=args.player, name=args.name, config_arg=args.config
    )


def run_ignore(
    args: argparse.Namespace,
    host: wa_ops.AdapterHost,
    _ops: wa_ops.AdapterOps,
    _prog: str,
) -> int:
    """Add ``--player`` to ``ignored_players`` in ``windows.json``."""
    return wa_ops.ignore_player(host, player=args.player, config_arg=args.config)


def run_install(
    args: argparse.Namespace,
    host: wa_ops.AdapterHost,
    ops: wa_ops.AdapterOps,
    _prog: str,
) -> int:
    """Publish, swap, register, and start the Windows Task Scheduler job."""
    return wa_win_agent.install_windows_adapter(host, config_arg=args.config, ops=ops)


def run_uninstall(
    _args: argparse.Namespace,
    host: wa_ops.AdapterHost,
    _ops: wa_ops.AdapterOps,
    _prog: str,
) -> int:
    """Stop and remove the Windows Task Scheduler job, keeping local files."""
    return wa_win_agent.uninstall_windows_adapter(host)


def _subparser(
    commands: _Commands, name: str, summary: str, handler: Handler
) -> argparse.ArgumentParser:
    """Register one subcommand with the shared epilog and help formatter."""
    parser: argparse.ArgumentParser = commands.add_parser(
        name,
        help=summary,
        description=summary,
        epilog=_EPILOG,
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    parser.set_defaults(handler=handler)
    return parser


def _add_config_option(parser: argparse.ArgumentParser) -> None:
    """Add the shared optional ``--config`` option to ``parser``."""
    parser.add_argument(
        "--config",
        default=wa_ops.DEFAULT_CONFIG_DISPLAY,
        metavar="PATH",
        help="path to the adapter JSON config file",
    )


def build_parser(prog: str | None = None) -> argparse.ArgumentParser:
    """Build the CLI parser, named ``prog`` (defaults to ``argv[0]``'s basename)."""
    parser = stdio_utf8.EscapingArgumentParser(
        prog=prog,
        description=(
            "listensmith windows: build, run, inspect, and configure the "
            "Windows SMTC adapter."
        ),
        epilog=_EPILOG,
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    build = _subparser(
        commands,
        "build",
        "build WindowsAdapter.slnx via dotnet build -warnaserror",
        run_build,
    )
    build.add_argument(
        "--configuration",
        choices=wa_ops.BUILD_CONFIGURATIONS,
        default=wa_ops.DEFAULT_BUILD_CONFIG,
        help="MSBuild configuration to compile",
    )

    serve = _subparser(
        commands,
        "serve",
        "run the built WindowsAdapter.Host.exe in the foreground",
        run_serve,
    )
    _add_config_option(serve)

    status = _subparser(
        commands,
        "status",
        "report the adapter's health from state/status.json",
        run_status,
    )
    status.add_argument(
        "--json",
        action="store_true",
        help="print the status as one JSON object",
    )
    _add_config_option(status)

    allow = _subparser(
        commands,
        "allow",
        "add a media player AppId to allowed_players in windows.json",
        run_allow,
    )
    allow.add_argument(
        "--player",
        required=True,
        metavar="APP_ID",
        help="SMTC source AppId or executable name to allow",
    )
    allow.add_argument(
        "--name",
        default=None,
        metavar="LABEL",
        help="optional friendly display name for the player",
    )
    _add_config_option(allow)

    ignore = _subparser(
        commands,
        "ignore",
        "add a media player AppId to ignored_players in windows.json",
        run_ignore,
    )
    ignore.add_argument(
        "--player",
        required=True,
        metavar="APP_ID",
        help="SMTC source AppId or executable name to ignore",
    )
    _add_config_option(ignore)

    install = _subparser(
        commands,
        "install",
        "publish WinExe host, swap into %%LOCALAPPDATA%%, and register Task Scheduler job",
        run_install,
    )
    _add_config_option(install)
    _subparser(
        commands,
        "uninstall",
        "stop and remove the Windows Task Scheduler job while keeping local files",
        run_uninstall,
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    prog: str | None = None,
    host: wa_ops.AdapterHost | None = None,
    ops: wa_ops.AdapterOps = wa_ops.DEFAULT_OPS,
) -> int:
    """Run one subcommand and return its exit code."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    parser = build_parser(prog)
    args = parser.parse_args(argv)
    active_host = host if host is not None else real_host()
    code: int = args.handler(args, active_host, ops, parser.prog)
    return code


if __name__ == "__main__":  # pragma: no cover - CLI entry point; main() is tested
    sys.exit(main())
