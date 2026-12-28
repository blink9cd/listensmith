"""The listensmith monitor role: build, install, and check the Listensmith Monitor menu-bar app.

`python listensmith.py monitor <command>`, or this file run directly. The Monitor has two
halves. The Swift package under ``app/`` is the menu-bar app; this file is the command
line that builds and installs it. Both read one layout file, ``layout.json`` beside this
file, through `mon_layout` here and through constants a Swift test holds equal to it
there.

The commands are ``version``, ``build``, ``install``, ``uninstall``, ``enable``,
``disable``, ``status``, ``doctor``, ``configure``, ``ack``, and ``unack``; what each does
is in ``monitor.md`` and in the modules under
``src/`` that hold it: `mon_bundle` (the build's options), `mon_agent` (the settings and
install), `mon_status` (status, its JSON form, and the session check), `mon_doctor`
(preflight checks and atomic settings updates), `mon_ack` (shared health acknowledgments),
`mon_layout` (the layout and the settings), and `mon_libs` (the library lookup, the kit's
included); the
build, install, uninstall, own-agent switch (`mk_switch`), and the agent and app checks
are the kit's (`menubar_kit`, at the repository root), found as `mon_libs` explains. A refusal is one
``ERROR:`` line and exit 2; a build, sign, or launchd step that fails, or any other
``OSError``, is one ``ERROR:`` line and exit 1, never a traceback. ``enable`` and
``disable`` are run by the app itself, which shows their first stdout line: each prints
one outcome line there, and exits 0 switched or 2 could not.

Importing this module puts ``src/`` on ``sys.path``, and `mon_libs` there puts the store's
modules, the shared libraries, and the menu-bar kit (and signed_app through it) on it too.

Entry point assumptions: run as a script, or imported for `main` by `listensmith.py`.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final, TypeAlias

#: This role's private modules.
SRC_DIR: Final = Path(__file__).resolve().parent / "src"
sys.path.insert(0, str(SRC_DIR))

import mon_libs  # noqa: E402, F401 - after the bootstrap; puts the libraries on sys.path
import app_host  # noqa: E402 - on sys.path once mon_libs is imported
import help_formatter  # noqa: E402 - on sys.path once mon_libs is imported
import launchd_agent  # noqa: E402 - on sys.path once mon_libs is imported
import mk_agent  # noqa: E402 - on sys.path once mon_libs is imported
import mk_layout  # noqa: E402 - on sys.path once mon_libs is imported
import mk_switch  # noqa: E402 - on sys.path once mon_libs is imported
import mon_ack  # noqa: E402 - on sys.path above
import mon_agent  # noqa: E402 - on sys.path above
import mon_bundle  # noqa: E402 - on sys.path above
import mon_doctor  # noqa: E402 - on sys.path above
import mon_layout  # noqa: E402 - on sys.path above
import mon_status  # noqa: E402 - on sys.path above
import stdio_utf8  # noqa: E402 - on sys.path once mon_libs is imported
import store_agent_env  # noqa: E402 - on sys.path once mon_libs is imported
import store_report  # noqa: E402 - on sys.path once mon_libs is imported

#: The layout file every command reads; a test points it elsewhere.
LAYOUT_FILE: Path = mon_layout.LAYOUT_FILE
#: The interpreter `install` names in the settings: this process's own, as launched,
#: never resolved (a virtual environment's interpreter is a link). A test points it
#: elsewhere.
INTERPRETER: str = sys.executable
#: A step that failed: a build, a signature, or launchd.
EXIT_FAILED: Final = 1
#: A command that could not run, as argparse's usage errors also exit.
EXIT_CANNOT: Final = 2
#: Every parser's epilog: what the tool needs, and its exit codes. The signing setting's
#: path is layout.json's `signing_config`, which a test holds this text to.
_EPILOG: Final = (
    "Prerequisites: the Python release requires-python names in the project's "
    "pyproject.toml, and macOS 14 or later. build and install need the Swift toolchain "
    "and Inkscape for the app icon (on PATH, through $INKSCAPE, or as the macOS app); "
    "build --sign and install also need codesign and a signing identity set in "
    "~/.config/swift_gate/signing.toml, outside every checkout. Run install from the "
    "repository's main checkout, never a linked worktree, with the interpreter the app "
    "should run every status command under; see monitor.md. Exit codes: 0 done or, for "
    "status, healthy; 1 a build, sign, verify, launchd, or file-system step that "
    "failed, an installed app not confirmed running, or, for status, needs attention; "
    "2 could not "
    "run or refused, or, for status, cannot judge, not installed included; 75 status only ran out of "
    "time; for enable "
    "and disable, 0 switched and 2 could not. A switched-off app's status is off, "
    "exit 0; turn it back on with enable."
)
#: The failures that end a command with exit 1, and the refusals that end it with 2.
#: OSError is a failure too: any the commands do not turn into one of their own (an
#: uninstall's plist that cannot be removed, say) is still one ERROR line.
_FAILURES: Final = (mon_bundle.BuildFailed, launchd_agent.LaunchdError, OSError)
_REFUSALS: Final = (mon_bundle.Refused, mk_layout.LayoutError)
#: How a command gets its host: built only when the command needs one.
HostSource = Callable[[], app_host.Host]
#: A command's handler: the parsed arguments and the host source in, the exit code out.
Handler = Callable[[argparse.Namespace, HostSource], int]


def real_host() -> app_host.Host:  # pragma: no cover - the real host seam
    """This process's host, with this file as the entry script.

    Its fstab is the one the store's `store_agent_env` routes a live install from.
    """
    return app_host.real_host(
        Path(__file__).resolve(), fstab=store_agent_env.LIVE_FSTAB
    )


def run_version(_args: argparse.Namespace, _host: HostSource) -> int:
    """Print the layout's version."""
    print(mon_layout.load_layout(LAYOUT_FILE).version)
    return 0


def run_build(
    args: argparse.Namespace, host: HostSource
) -> int:  # pragma: only-on posix
    """Build the bundle into --out, signed and verified with --sign."""
    built = host()
    layout = mon_layout.load_layout(LAYOUT_FILE)
    return mon_bundle.run_build(built, layout, args.out, sign=args.sign)


def run_install(args: argparse.Namespace, host: HostSource) -> int:
    """Build, sign, and install the app, its settings, and its agent, confirmed loaded."""
    built = host()
    layout = mon_layout.load_layout(LAYOUT_FILE)
    return mon_agent.install(
        built, layout, python=INTERPRETER, scrobbler=args.scrobbler
    )


def run_uninstall(_args: argparse.Namespace, host: HostSource) -> int:
    """Unload the agent; keep the app and its settings."""
    built = host()
    mk_agent.uninstall_app(built, mon_layout.load_layout(LAYOUT_FILE))
    return 0


def _switch_own(host: HostSource, *, on: bool) -> int:
    """Switch the Monitor's own login agent on or off; 0 switched, 2 could not."""
    try:
        built = host()
        layout = mon_layout.load_layout(LAYOUT_FILE)
    except (ValueError, launchd_agent.LaunchdError, OSError) as error:
        return mk_switch.report_unbuilt(tool=mon_status.STEM, on=on, error=error)
    return mk_switch.switch_own(built, layout, tool=mon_status.STEM, on=on)


def run_enable(_args: argparse.Namespace, host: HostSource) -> int:
    """Enable the Monitor's login agent and start the app if stopped."""
    return _switch_own(host, on=True)


def run_disable(_args: argparse.Namespace, host: HostSource) -> int:
    """Disable the Monitor's login agent; keep it loaded until the app quits."""
    return _switch_own(host, on=False)


def run_status(args: argparse.Namespace, host: HostSource) -> int:
    """Print the health report, as text or one JSON object, and exit by it.

    With --session-check, print the session lines instead and exit 0.
    """
    built = host()
    if args.session_check:
        for line in _session_lines(built):
            print(line, file=built.out)
        return 0
    # A program that reads the JSON gives the command a limit; a person can wait.
    budget_s = store_report.JSON_BUDGET_S if args.json else None
    layout = mon_layout.load_layout(LAYOUT_FILE)
    report = mon_status.gather_status(built, layout, budget_s=budget_s)
    if args.json:
        print(json.dumps(mon_status.report_json(report)), file=built.out)
        return report.exit_code
    for line in mon_status.format_lines(report):
        print(line, file=built.out)
    return report.exit_code


def run_doctor(args: argparse.Namespace, host: HostSource) -> int:
    """Run Monitor preflight checks against settings.json; exit 0 ok, 1 fail."""
    built = host()
    layout = mon_layout.load_layout(LAYOUT_FILE)
    return mon_doctor.run_doctor(args, built.home, built.out, built.err, layout=layout)


def run_configure(args: argparse.Namespace, host: HostSource) -> int:
    """Merge supplied options into settings.json, validate, and write atomically."""
    built = host()
    layout = mon_layout.load_layout(LAYOUT_FILE)
    return mon_doctor.run_configure(
        args, built.home, built.out, built.err, layout=layout
    )


def run_ack(args: argparse.Namespace, host: HostSource) -> int:
    """List or record health-problem acknowledgments in shared acks.json."""
    built = host()
    layout = mon_layout.load_layout(LAYOUT_FILE)
    return mon_ack.run_ack(args, built.home, built.out, built.err, layout=layout)


def run_unack(args: argparse.Namespace, host: HostSource) -> int:
    """Remove one or all acknowledgments from shared acks.json."""
    built = host()
    return mon_ack.run_unack(args, built.home, built.out, built.err)


def _session_lines(host: app_host.Host) -> list[str]:
    """The session lines; a layout the tool cannot trust is one line, never an exit 2.

    The line names no path, since the layout error's text may hold one under the home.
    """
    try:
        layout = mon_layout.load_layout(LAYOUT_FILE)
    except mk_layout.LayoutError:
        return [mon_status.layout_failure_line()]
    return mon_status.session_lines(host, layout)


#: The subcommand table the helpers below add to.
_Commands: TypeAlias = "argparse._SubParsersAction[stdio_utf8.EscapingArgumentParser]"


def _subparser(
    commands: _Commands, name: str, summary: str, handler: Handler
) -> argparse.ArgumentParser:
    """One subcommand and its handler."""
    parser: argparse.ArgumentParser = commands.add_parser(
        name,
        help=summary,
        description=summary,
        epilog=_EPILOG,
        formatter_class=help_formatter.UnsetHidingFormatter,
    )
    parser.set_defaults(handler=handler)
    return parser


def _add_status(commands: _Commands) -> None:
    """status, and its two forms argparse refuses together."""
    status = _subparser(commands, "status", "report the Monitor's health", run_status)
    # One form is for a person and one for a program, so argparse refuses the pair.
    forms = status.add_mutually_exclusive_group()
    forms.add_argument(
        "--session-check",
        action="store_true",
        help="print one line per problem, and nothing when healthy or not installed; "
        "always exit 0",
    )
    forms.add_argument(
        "--json",
        action="store_true",
        help="print the health as one JSON object, for a program; same exit codes",
    )


def _add_doctor_and_configure(commands: _Commands) -> None:
    """Register the doctor and configure subcommands."""
    doctor = _subparser(
        commands,
        "doctor",
        "run preflight checks on settings.json and configured paths",
        run_doctor,
    )
    doctor.add_argument(
        "--json",
        action="store_true",
        help="print the preflight checks as one JSON object",
    )
    configure = _subparser(
        commands,
        "configure",
        "validate and atomically update settings.json without rebuilding the app",
        run_configure,
    )
    configure.add_argument(
        "--python",
        metavar="PATH",
        help="absolute path to the Python interpreter",
    )
    configure.add_argument(
        "--listensmith",
        metavar="PATH",
        help="absolute path to listensmith.py",
    )
    scrobbler_group = configure.add_mutually_exclusive_group()
    scrobbler_group.add_argument(
        "--scrobbler",
        metavar="PATH",
        help="absolute path to scrobbler.py",
    )
    scrobbler_group.add_argument(
        "--clear-scrobbler",
        action="store_true",
        help="remove the optional scrobbler path from settings.json",
    )
    configure.add_argument(
        "--relay-url",
        metavar="URL",
        help="base http or https URL of the local relay",
    )


def _add_ack_and_unack(commands: _Commands) -> None:
    """Register the ack and unack subcommands."""
    ack = _subparser(
        commands,
        "ack",
        "list or acknowledge active health problems in shared acks.json",
        run_ack,
    )
    ack_mode = ack.add_mutually_exclusive_group(required=True)
    ack_mode.add_argument(
        "--list",
        action="store_true",
        help="print currently acknowledged tools and their problem signatures",
    )
    ack_mode.add_argument(
        "--tool",
        choices=mon_ack.TOOLS,
        metavar="TOOL",
        help="query and acknowledge the active problem for one tool "
        f"({', '.join(mon_ack.TOOLS)})",
    )
    ack_mode.add_argument(
        "--all",
        action="store_true",
        help="query and acknowledge active problems for all configured tools",
    )
    ack.add_argument(
        "--json",
        action="store_true",
        help="print output as one JSON object",
    )
    unack = _subparser(
        commands,
        "unack",
        "clear one or all health acknowledgments from shared acks.json",
        run_unack,
    )
    unack_mode = unack.add_mutually_exclusive_group(required=True)
    unack_mode.add_argument(
        "--tool",
        choices=mon_ack.TOOLS,
        metavar="TOOL",
        help=f"clear acknowledgment for one tool ({', '.join(mon_ack.TOOLS)})",
    )
    unack_mode.add_argument(
        "--all",
        action="store_true",
        help="clear all acknowledgments",
    )


def build_parser(prog: str | None = None) -> argparse.ArgumentParser:
    """The command line, named `prog` (argv[0]'s file name when None)."""
    parser = stdio_utf8.EscapingArgumentParser(
        prog=prog,
        description="listensmith monitor: build, install, and check the menu-bar app.",
        epilog=_EPILOG,
        formatter_class=help_formatter.UnsetHidingFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    _subparser(commands, "version", "print the Monitor's version", run_version)
    build = _subparser(
        commands, "build", "build the app bundle, and with --sign sign it", run_build
    )
    build.add_argument(
        "--out",
        type=Path,
        required=True,
        metavar="DIR",
        help="folder to assemble the bundle in; it must not already hold one",
    )
    build.add_argument(
        "--sign",
        action="store_true",
        help="sign the bundle with the configured identity, then verify it",
    )
    install = _subparser(
        commands,
        "install",
        "build, sign, and install the app, its settings, and its login agent",
        run_install,
    )
    install.add_argument(
        "--scrobbler",
        type=Path,
        metavar="FILE",
        help="the scrobbler's scrobbler.py, whose status the Scrobbler row shows; pass "
        "it if you run the scrobbler, which does not ship here; when left out, no "
        "Scrobbler row",
    )
    _subparser(
        commands,
        "uninstall",
        "unload the login agent; keep the app and its settings",
        run_uninstall,
    )
    _subparser(
        commands,
        "enable",
        "enable the login agent and start the app if stopped",
        run_enable,
    )
    _subparser(
        commands,
        "disable",
        "disable the login agent; keep the app loaded until quit",
        run_disable,
    )
    _add_status(commands)
    _add_doctor_and_configure(commands)
    _add_ack_and_unack(commands)
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    prog: str | None = None,
    host: app_host.Host | None = None,
) -> int:
    """Run one command and return its exit code; `host` replaces this process's."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    args = build_parser(prog).parse_args(argv)
    built: list[app_host.Host] = []

    def source() -> app_host.Host:
        # Each command asks once; the host is kept so a failure prints on its stream.
        built.append(host if host is not None else real_host())
        return built[-1]

    try:
        code: int = args.handler(args, source)
    except _REFUSALS as error:
        return _report(error, built, EXIT_CANNOT)
    except _FAILURES as error:  # pragma: only-on posix
        return _report(error, built, EXIT_FAILED)
    return code


def _report(error: Exception, built: list[app_host.Host], code: int) -> int:
    """Print `error` as one ERROR line on the host's stderr, and return `code`.

    A host already built owns the stream; a command that failed before building one
    writes to this process's stderr, as the real host would.
    """
    print(f"ERROR: {error}", file=built[0].err if built else sys.stderr)
    return code


if __name__ == "__main__":  # pragma: no cover - the CLI entry point; main() is tested
    sys.exit(main())
