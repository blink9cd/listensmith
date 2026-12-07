"""The listensmith relay role: now playing from the Mac, pushed to every live page.

`python listensmith.py relay <command>`, or this file run directly, as launchd runs it.
The commands are `serve`, `install`, `uninstall`, and `status`; what
each does is in `src/rl_cli.py` and in `relay.md`, and this file holds only the parser
and `main`. A refusal any command meets is one `ERROR:` line and exit 2; any other
exception is a bug and propagates.

The role's modules live in the private `src/` folder beside this file, with the `rl_`
prefix. Importing this module puts `src/` on `sys.path`, and `rl_libs` there puts the
shared libraries, the store, the contract, and linernotes on it too.

Entry point assumptions: run as a script, or imported for `main` by `listensmith.py`.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final, TypeAlias

#: This role's private modules.
SRC_DIR: Final = Path(__file__).resolve().parent / "src"

sys.path.insert(0, str(SRC_DIR))

import rl_libs  # noqa: E402, F401 - after the bootstrap; puts the shared libraries on sys.path
import contract  # noqa: E402 - on sys.path once rl_libs is imported
import help_formatter  # noqa: E402 - on sys.path once rl_libs is imported
import launchd_agent  # noqa: E402 - on sys.path once rl_libs is imported
import rl_agents  # noqa: E402 - on sys.path above
import rl_app  # noqa: E402 - on sys.path above
import rl_cli  # noqa: E402 - on sys.path above
import rl_config  # noqa: E402 - on sys.path above
import rl_host  # noqa: E402 - on sys.path above
import stdio_utf8  # noqa: E402 - on sys.path once rl_libs is imported
import store_config  # noqa: E402 - on sys.path once rl_libs is imported
import store_token  # noqa: E402 - on sys.path once rl_libs is imported

#: The exit for a command that could not run.
EXIT_COULD_NOT_RUN: Final = rl_cli.EXIT_CANNOT
#: The refusals a command meets: each is one ERROR line and exit 2.
REFUSALS: Final = (
    rl_config.RelayConfigError,
    rl_agents.InstallError,
    store_token.TokenError,
    store_config.ConfigError,
    launchd_agent.LaunchdError,
)
_PREREQUISITES: Final = (
    "Prerequisites: the Python release requires-python names in the project's "
    "pyproject.toml, with its pinned mutagen; macOS for the agent (install, uninstall, "
    "status). install and serve need the token the store makes, "
    f"{store_token.token_path(store_config.HELP_HOME)}, so "
    f"`{contract.DISPATCHER_COMMAND} store install` runs first; serve also needs the "
    f"config install writes, {rl_config.config_path(store_config.HELP_HOME)}. "
    "install also runs under a framework build of Python (Homebrew's), with otool, "
    "install_name_tool, codesign, sips, and iconutil on PATH, Inkscape for the app icon "
    "(through $INKSCAPE, on PATH, or as the macOS app), and a signing identity set in "
    f"{rl_app.signing_config(store_config.HELP_HOME)}, outside every checkout. "
    "See relay.md."
)
_TOP_EXITS: Final = (
    "Exit codes: 0 done or, for status, healthy; 1 status needs attention; 2 could not "
    "run, refused, or, for status, cannot judge, not installed included."
)

_Commands: TypeAlias = "argparse._SubParsersAction[stdio_utf8.EscapingArgumentParser]"


def real_host() -> rl_host.Host:  # pragma: no cover - the real host seam
    """This process's host, with this file as the script the agent runs."""
    return rl_host.real_host(Path(__file__).resolve())


def _subparser(
    commands: _Commands, name: str, summary: str, handler: rl_cli.Command, *, exits: str
) -> argparse.ArgumentParser:
    """One subcommand, its handler, and its exit codes."""
    parser = commands.add_parser(
        name,
        help=summary,
        description=summary,
        epilog=f"{_PREREQUISITES} Exit codes: {exits}",
        formatter_class=help_formatter.UnsetHidingFormatter,
    )
    parser.set_defaults(handler=handler)
    return parser


def _bind(text: str) -> str:
    """`--bind`'s value, checked: "" or an IP literal."""
    try:
        return rl_config.bind_address(text)
    except ValueError:
        raise argparse.ArgumentTypeError("must be an IP address") from None


def _install_bind(text: str) -> str:
    """`install --bind`'s value, checked: "" or 127.0.0.1, saying why not."""
    try:
        return rl_config.loopback_bind(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from None


def _add_commands(commands: _Commands) -> None:
    """serve, install, uninstall, and status."""
    serve = _subparser(
        commands, "serve", "run the relay in the foreground, as the agent does",
        rl_cli.run_serve,
        exits="0 stopped by SIGTERM or SIGINT; 2 not installed, the token unreadable, "
        "or the port cannot be bound.",
    )  # fmt: skip
    serve.add_argument(
        "--bind", type=_bind, metavar="ADDRESS",
        help="listen on this one IP address; every interface, IPv4 and IPv6, when "
        "left out",
    )  # fmt: skip
    serve.add_argument(
        "--no-fetch", action="store_true",
        help="never fetch an artist's info, so nothing leaves the Mac (the sample's form)",
    )  # fmt: skip
    install = _subparser(
        commands, "install",
        "build Listensmith Relay.app, write the config, and load the relay's agent",
        rl_cli.run_install, exits="0 installed; 2 refused or could not run.",
    )  # fmt: skip
    install.add_argument(
        "--music-root", type=Path, action="append", metavar="DIR",
        help="a folder the relay reads lyrics and art from (repeatable); "
        "linernotes' albums folder when left out",
    )  # fmt: skip
    install.add_argument(
        "--local-name", metavar="NAME",
        help="the Mac's .local name a tablet reaches; scutil's LocalHostName when left out",
    )  # fmt: skip
    install.add_argument(
        "--bind", type=_install_bind, metavar="ADDRESS",
        help="127.0.0.1 keeps the agent's relay to this Mac, and \"\" opens it to every "
        "interface again; left out, the bind an earlier install recorded is kept (every "
        "interface on a first install)",
    )  # fmt: skip
    install.add_argument(
        "--scrobbler", type=Path, metavar="FILE",
        help="the scrobbler's scrobbler.py, whose status the Scrobbler row on /status "
        "shows; pass it if you run the scrobbler, which does not ship here; when left "
        "out, no Scrobbler row",
    )  # fmt: skip
    _subparser(
        commands, "uninstall", "unload the agent and remove the app; keep the config",
        rl_cli.run_uninstall, exits="0 uninstalled; 2 could not run.",
    )  # fmt: skip
    status = _subparser(
        commands, "status", "show the relay's health and the page's addresses",
        rl_cli.run_status,
        exits="0 healthy; 1 needs attention; 2 not installed or cannot judge; "
        "--session-check always 0.",
    )  # fmt: skip
    # One form is for a person and one for a program, so argparse refuses the pair.
    forms = status.add_mutually_exclusive_group()
    forms.add_argument(
        "--session-check", action="store_true",
        help="print one line per problem, and nothing when healthy or not installed; "
        "always exit 0",
    )  # fmt: skip
    forms.add_argument(
        "--json", action="store_true",
        help="print the health as one JSON object, for a program; same exit codes",
    )  # fmt: skip


def build_parser(prog: str | None = None) -> argparse.ArgumentParser:
    """The command line, named `prog` (argv[0]'s file name when None)."""
    parser = stdio_utf8.EscapingArgumentParser(
        prog=prog,
        description="listensmith relay: now playing from the Mac, on every live page.",
        epilog=f"{_PREREQUISITES} {_TOP_EXITS}",
        formatter_class=help_formatter.UnsetHidingFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    _add_commands(commands)
    return parser


def main(  # pragma: only-on posix
    argv: Sequence[str] | None = None,
    *,
    prog: str | None = None,
    host: rl_host.Host | None = None,
) -> int:
    """Run one relay command and return its exit code; `host` replaces the real one."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    args = build_parser(prog).parse_args(argv)
    host = real_host() if host is None else host
    try:
        code: int = args.handler(host, args)
    except REFUSALS as error:
        rl_cli.complain(host, str(error))
        return EXIT_COULD_NOT_RUN
    return code


if __name__ == "__main__":  # pragma: no cover - the CLI entry point; main() is tested
    sys.exit(main())
