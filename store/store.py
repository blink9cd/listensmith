"""The listen store: listensmith's local log of every listen, and its command line.

`python listensmith.py store <command>`, or this file run directly, as launchd runs
it. The commands are `serve`, `import`, `export`, `correct`, `status`,
`install`, and `uninstall`; what each does is in `src/store_cli.py` and `store.md`, and
this file holds only the parser and `main`. A refusal any command meets is one `ERROR:`
line and the command's refusal exit; an `OSError`, `sqlite3.Error`, or `ValueError` is one
`ERROR:` line and exit 2; any other exception is a bug and propagates. Only
`correct`, which a person runs and reads, follows its refusal with the contract's
findings: what launchd runs (`serve`, `export --if-due`) writes into log files, where a
finding, which may quote a listen's values, must never land.

The store's modules live in the private `src/` folder beside this file: `store_db` and
`store_ingest` (the database and how a body is indexed), `store_correct` and
`store_count`, `store_server`, `store_serving`, and `store_token` (the endpoint),
`store_import`, `store_export`, `store_generation`, and `store_layout` (the files),
`store_config`, `store_agents`, `store_status`, and `store_report` (install and health),
`store_host` (the process facts every command reads), and `store_cli`, which wires the
commands. Importing this module
puts `src/` on `sys.path`, and `store_libs` there puts the shared libraries and the
contract on it too.
The commands are in `store.md`, the data model in `store-data.md`, and
import and export in `store-files.md`.

Entry point assumptions: run as a script, or imported for `main` by `listensmith.py`.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final, TypeAlias

#: This store's private modules.
SRC_DIR: Final = Path(__file__).resolve().parent / "src"

sys.path.insert(0, str(SRC_DIR))

import store_libs  # noqa: E402, F401 - after the bootstrap; puts the shared libraries on sys.path
import help_formatter  # noqa: E402 - on sys.path once store_libs is imported
import launchd_agent  # noqa: E402 - on sys.path once store_libs is imported
import stdio_utf8  # noqa: E402 - on sys.path once store_libs is imported
import store_agents  # noqa: E402 - on sys.path above
import store_cli  # noqa: E402 - on sys.path above
import store_config  # noqa: E402 - on sys.path above
import store_correct  # noqa: E402 - on sys.path above
import store_db  # noqa: E402 - on sys.path above
import store_export  # noqa: E402 - on sys.path above
import store_host  # noqa: E402 - on sys.path above
import store_token  # noqa: E402 - on sys.path above

#: The refusals a command meets: each is one ERROR line and the command's refusal exit.
REFUSALS: Final = (
    store_config.ConfigError,
    store_db.StoreError,
    store_token.TokenError,
    store_export.ExportError,
    store_correct.CorrectionError,
    store_agents.InstallError,
    launchd_agent.LaunchdError,
)
#: The default data folder as help shows it, in the `~` form.
_SHOWN_DATA_DIR: Final = store_config.default_data_dir(store_config.HELP_HOME)
#: What every command needs and where its config lives, ahead of its exit codes.
_EPILOG: Final = (
    "Prerequisites: the Python release requires-python names in the project's "
    "pyproject.toml; macOS for launchd or Windows for Task Scheduler (install, "
    "uninstall, status). The config "
    f"is {store_config.config_path(store_config.HELP_HOME)}, the token "
    f"{store_token.token_path(store_config.HELP_HOME)}, and the data "
    f"{_SHOWN_DATA_DIR} unless the config names another folder. "
    "Run install first; see store.md."
)
#: The top-level help's exit codes: every command's own, as its help and store.md's
#: command table state them.
_TOP_EXITS: Final = (
    "Exit codes: 0 done or, for status, healthy; 1 a refused import item or "
    "correction, an export lock another export holds, Windows install readiness timed "
    "out, or, for status, needs attention; 2 could not run, refused, or, for status, "
    "cannot judge, not installed included; 75 status only ran out of time."
)


#: The subcommand table the helpers below add to.
_Commands: TypeAlias = "argparse._SubParsersAction[stdio_utf8.EscapingArgumentParser]"


def real_host() -> store_host.Host:  # pragma: no cover - the real host seam
    """This process's host, with this file as the store script the agents run."""
    return store_host.real_host(Path(__file__).resolve())


def _subparser(
    commands: _Commands,
    name: str,
    summary: str,
    handler: store_cli.Command,
    refusal: int,
    *,
    exits: str,
    shows_findings: bool = False,
) -> argparse.ArgumentParser:
    """One subcommand, its handler, the exit its refusals take, and its exit codes.

    `shows_findings` marks a command a person runs and reads, whose refusal is followed
    by the contract's findings; nothing launchd runs may set it.
    """
    parser = commands.add_parser(
        name,
        help=summary,
        description=summary,
        epilog=f"{_EPILOG} Exit codes: {exits}",
        formatter_class=help_formatter.UnsetHidingFormatter,
    )
    parser.set_defaults(handler=handler, refusal=refusal, shows_findings=shows_findings)
    return parser


def _add_data_commands(
    commands: _Commands,
) -> None:
    """serve, import, and export."""
    serve = _subparser(
        commands,
        "serve",
        "serve the submit endpoint on 127.0.0.1",
        store_cli.run_serve,
        store_cli.EXIT_CANNOT,
        exits="0 stopped by SIGTERM or SIGINT; 2 it cannot start.",
    )
    serve.add_argument(
        "--port",
        type=int,
        metavar="N",
        help="port to bind; the config's port when left out",
    )
    imported = _subparser(
        commands,
        "import",
        "import records, baselines, or an export generation",
        store_cli.run_import,
        store_cli.EXIT_CANNOT,
        exits="0 every item ok; 1 an item refused, an existing path that cannot be read "
        "included; 2 a path that does not exist, or it could not run.",
    )
    imported.add_argument(
        "--path",
        type=Path,
        required=True,
        metavar="PATH",
        help="a record or baseline file, a folder of them, or an export generation",
    )
    export = _subparser(
        commands,
        "export",
        "write one export generation to the destination",
        store_cli.run_export,
        store_cli.EXIT_CANNOT,
        exits="0 written or skipped; 1 another export holds the lock; 2 no destination, "
        "or it could not run.",
    )
    export.add_argument(
        "--if-due",
        action="store_true",
        help="skip when an export already succeeded today (the daily agent's form)",
    )
    export.add_argument(
        "--output",
        type=Path,
        metavar="DIR",
        help="write one handoff generation directly into DIR without touching "
        "export_destination, last.json, or pruning; DIR must not exist or be empty",
    )
    export.add_argument(
        "--since",
        metavar="VALUE",
        help="with --output, include only listens, baselines, and corrections on or "
        "after VALUE (YYYY-MM-DD in UTC, RFC 3339, or Unix integer seconds)",
    )


def _add_correct_command(
    commands: _Commands,
) -> None:
    """correct: one of make (ignore or amend), undo, list, or recent."""
    correct = _subparser(
        commands,
        "correct",
        "ignore or amend a play, undo a correction, or list them",
        store_cli.run_correct,
        store_cli.EXIT_REFUSED,
        exits="0 done; 1 refused; 2 it could not run.",
        shows_findings=True,
    )
    correct.add_argument(
        "--client", metavar="NAME", help="the play's submission_client"
    )
    correct.add_argument(
        "--play-id", metavar="UUID", help="the play's ls_play_id, a lowercase UUID"
    )
    forms = correct.add_mutually_exclusive_group(required=True)
    forms.add_argument(
        "--ignore", action="store_true", help="leave the play out of every view"
    )
    forms.add_argument(
        "--amend-json",
        metavar="JSON",
        help="read the play through this JSON object of track fields",
    )
    forms.add_argument("--undo", metavar="ID", help="undo the correction with this ID")
    forms.add_argument("--list", action="store_true", help="list every correction")
    forms.add_argument(
        "--recent",
        action="store_true",
        help="list recent plays with their active corrections",
    )
    correct.add_argument(
        "--limit",
        type=int,
        metavar="N",
        help="maximum recent plays to list with --recent; "
        f"{store_correct.DEFAULT_RECENT_LIMIT} when left out",
    )
    correct.add_argument(
        "--json",
        action="store_true",
        help="print --list or --recent as one JSON object, for a program",
    )


def _add_admin_commands(
    commands: _Commands,
) -> None:
    """status, install, and uninstall."""
    status = _subparser(
        commands,
        "status",
        "show the store's health",
        store_cli.run_status,
        store_cli.EXIT_CANNOT,
        exits="0 healthy; 1 needs attention; 2 cannot judge, not installed included; "
        "75 only ran out of time; --session-check always 0.",
    )
    # One form is for a person and one for a program, so argparse refuses the pair.
    forms = status.add_mutually_exclusive_group()
    forms.add_argument(
        "--session-check",
        action="store_true",
        help="print one line per problem and nothing when healthy or not installed; "
        "always exit 0",
    )
    forms.add_argument(
        "--json",
        action="store_true",
        help="print the health as one JSON object, for a program; same exit codes",
    )
    install = _subparser(
        commands,
        "install",
        "write the config, make the token, and load both agents",
        store_cli.run_install,
        store_cli.EXIT_CANNOT,
        exits="0 installed; 1 Windows task registered and started but loopback "
        "readiness timed out; 2 refused or could not run.",
    )
    install.add_argument(
        "--export-destination",
        type=Path,
        metavar="DIR",
        help="folder the daily export writes to; required on the first install, "
        "kept as configured when left out; made when missing, but only that last "
        "folder: its parent must already exist",
    )
    install.add_argument(
        "--data-dir",
        type=Path,
        metavar="DIR",
        help="folder for the database and state; kept as configured when left out, "
        f"{_SHOWN_DATA_DIR} when never set",
    )
    install.add_argument(
        "--port",
        type=int,
        metavar="N",
        help="the endpoint's port; kept as configured when left out, the contract's "
        "when never set",
    )
    install.add_argument(
        "--export-time",
        metavar="HH:MM",
        help="daily export time, 24-hour; kept as configured when left out, "
        f"{store_config.DEFAULT_EXPORT_TIME} when never set",
    )
    _subparser(
        commands,
        "uninstall",
        "unload both launchd agents on macOS or remove the Task Scheduler task on "
        "Windows; keep data, config, and token",
        store_cli.run_uninstall,
        store_cli.EXIT_CANNOT,
        exits="0 uninstalled; 2 launchd or Task Scheduler did not confirm, or it "
        "could not run.",
    )


def build_parser(prog: str | None = None) -> argparse.ArgumentParser:
    """The store's command line, named `prog` (argv[0]'s file name when None)."""
    parser = stdio_utf8.EscapingArgumentParser(
        prog=prog,
        description="The listen store: listensmith's local log of every listen.",
        epilog=f"{_EPILOG} {_TOP_EXITS}",
        formatter_class=help_formatter.UnsetHidingFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    _add_data_commands(commands)
    _add_correct_command(commands)
    _add_admin_commands(commands)
    return parser


def check_export_forms(
    parser: argparse.ArgumentParser, args: argparse.Namespace
) -> None:
    """Exit 2 when --since lacks --output or --if-due combines with --output/--since."""
    if args.since is not None and args.output is None:
        parser.error("export: --since requires --output")
    if args.if_due and (args.output is not None or args.since is not None):
        parser.error("export: --if-due cannot be combined with --output or --since")


def check_correct_forms(
    parser: argparse.ArgumentParser, args: argparse.Namespace
) -> None:
    """Exit 2 unless --client/--play-id, --json, and --limit match the chosen form."""
    making = args.ignore or args.amend_json is not None
    given = (args.client is not None, args.play_id is not None)
    if making and given != (True, True):
        parser.error("correct: --ignore and --amend-json need --client and --play-id")
    if not making and any(given):
        parser.error(
            "correct: --client and --play-id go only with --ignore or --amend-json"
        )
    if args.json and not (args.list or args.recent):
        parser.error("correct: --json goes only with --list or --recent")
    if args.limit is not None:
        if not args.recent:
            parser.error("correct: --limit goes only with --recent")
        if args.limit < 1:
            parser.error("correct: --limit must be at least 1")


def main(
    argv: Sequence[str] | None = None,
    *,
    prog: str | None = None,
    host: store_host.Host | None = None,
) -> int:
    """Run one store command and return its exit code; `host` replaces the real one."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    parser = build_parser(prog)
    args = parser.parse_args(argv)
    if args.command == "correct":
        check_correct_forms(parser, args)
    if args.command == "export":
        check_export_forms(parser, args)
    host = real_host() if host is None else host
    try:
        code: int = args.handler(host, args)
    except REFUSALS as error:
        store_cli.complain(host, str(error))
        if args.shows_findings:
            for finding in getattr(error, "findings", ()):
                print(f"  finding: {finding.path}: {finding.message}", file=host.err)
        return int(args.refusal)
    except (OSError, sqlite3.Error) as error:
        return store_cli.cannot_run(host, args.command, error)
    except ValueError as error:
        reason = str(error) or "no detail"
        store_cli.complain(
            host,
            f"store {args.command} could not run ({type(error).__name__}: {reason})",
        )
        return store_cli.EXIT_CANNOT
    return code


if __name__ == "__main__":  # pragma: no cover - the CLI entry point; main() is tested
    sys.exit(main())
