"""The listensmith liner notes role: artist info and album covers, found ahead of time.

`python listensmith.py linernotes <command>`, or this file run directly, as launchd runs
it. The commands are `bulk`, `watch`, `fetch`, `review`,
`override`, `show`, `list`, `status`, `install`, and `uninstall`; what each does is in
`src/ln_cli.py` (and `src/ln_cli_override.py`, `src/ln_cli_browse.py`) and in
`linernotes.md`, and this file holds only the parser and `main`. A refusal any command
meets is one `ERROR:` line and the command's refusal exit; any other exception is a bug
and propagates.

The role's modules live in the private `src/` folder beside this file, with the `ln_`
prefix. Importing this module puts `src/` on `sys.path`, and `ln_libs` there puts the
shared libraries, the store, and `cover_art` on it too.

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

import ln_libs  # noqa: E402, F401 - after the bootstrap; puts the shared libraries on sys.path
import help_formatter  # noqa: E402 - on sys.path once ln_libs is imported
import launchd_agent  # noqa: E402 - on sys.path once ln_libs is imported
import ln_agents  # noqa: E402 - on sys.path above
import ln_cache  # noqa: E402 - on sys.path above
import ln_cli  # noqa: E402 - on sys.path above
import ln_cli_browse  # noqa: E402 - on sys.path above
import ln_cli_override  # noqa: E402 - on sys.path above
import ln_host  # noqa: E402 - on sys.path above
import ln_overrides  # noqa: E402 - on sys.path above
import ln_paths  # noqa: E402 - on sys.path above
import ln_run  # noqa: E402 - on sys.path above
import stdio_utf8  # noqa: E402 - on sys.path once ln_libs is imported
import store_config  # noqa: E402 - on sys.path once ln_libs is imported
import store_db  # noqa: E402 - on sys.path once ln_libs is imported

#: The refusals a command meets: each is one ERROR line and the command's refusal exit.
REFUSALS: Final = (
    store_config.ConfigError,
    ln_overrides.OverrideError,
    ln_cache.CacheError,
    store_db.StoreError,
    ln_agents.InstallError,
    launchd_agent.LaunchdError,
)
_PREREQUISITES: Final = (
    "Prerequisites: the Python release requires-python names in the project's "
    "pyproject.toml, with its pinned mutagen; macOS for the agents (install, uninstall, "
    f"status). The config is {ln_paths.config_path(store_config.HELP_HOME)}; the "
    "cache, photos, "
    "covers, and overrides are in the store's data folder, under linernotes/. "
    "See linernotes.md."
)
_TOP_EXITS: Final = (
    "Exit codes: 0 done; 1 a finding (a failed artist, or a refusal by override, fetch "
    "--mbid, or fetch --artist) or, for status, needs attention; 2 could not run, "
    "refused by any other command, or, for status, cannot judge, not installed "
    "included; 75 status only ran out of time."
)

_Commands: TypeAlias = "argparse._SubParsersAction[stdio_utf8.EscapingArgumentParser]"


def real_host() -> ln_host.Host:  # pragma: no cover - the real host seam
    """This process's host, with this file as the script the agents run."""
    return ln_host.real_host(Path(__file__).resolve())


def _subparser(
    commands: _Commands,
    name: str,
    summary: str,
    handler: ln_cli.Command,
    *,
    refusal: int,
    exits: str,
) -> argparse.ArgumentParser:
    """One subcommand, its handler, the exit its refusals take, and its exit codes."""
    parser = commands.add_parser(
        name,
        help=summary,
        description=summary,
        epilog=f"{_PREREQUISITES} Exit codes: {exits}",
        formatter_class=help_formatter.UnsetHidingFormatter,
    )
    parser.set_defaults(handler=handler, refusal=refusal)
    return parser


def _add_run_commands(commands: _Commands) -> None:
    """bulk, watch, and fetch."""
    bulk = _subparser(
        commands, "bulk", "fetch every artist in the albums folder not yet held",
        ln_cli.run_bulk, refusal=ln_cli.EXIT_CANNOT,
        exits="0 done; 1 an artist failed; 2 could not run (no albums folder, the lock "
        "held past the wait, or a bad config or overrides file).",
    )  # fmt: skip
    bulk.add_argument(
        "--albums", type=Path, metavar="DIR",
        help="the albums folder to walk; the configured folder when left out",
    )  # fmt: skip
    bulk.add_argument(
        "--retry-failed", action="store_true",
        help="retry failed artists now instead of waiting for their retry time",
    )  # fmt: skip
    watch = _subparser(
        commands, "watch", "fetch the artists and covers of the store's new listens",
        ln_cli.run_watch, refusal=ln_cli.EXIT_CANNOT,
        exits="0 done (the loop runs until it is stopped); 2 could not run.",
    )  # fmt: skip
    watch.add_argument(
        "--once", action="store_true",
        help="one pass, then exit; without it a pass every "
        f"{ln_run.WATCH_INTERVAL_S:g} seconds (the agent's form)",
    )  # fmt: skip
    fetch = _subparser(
        commands, "fetch", "fetch one artist now (the relay's entry point)",
        ln_cli.run_fetch, refusal=ln_cli.EXIT_CANNOT,
        exits="0 sure, review, no match, or already held; 1 failed or refused; "
        "2 could not run.",
    )  # fmt: skip
    fetch.add_argument("--artist", required=True, metavar="NAME", help="the artist")
    fetch.add_argument(
        "--album", action="append", metavar="TITLE",
        help="an album title to match on (repeatable); none when left out",
    )  # fmt: skip
    fetch.add_argument(
        "--mbid", metavar="ID", help="the artist's MusicBrainz ID, skipping the search"
    )


def _add_owner_commands(commands: _Commands) -> None:
    """review, override, and show."""
    review = _subparser(
        commands, "review",
        "list the unsure artists, albums and songs, and missed covers, with answers",
        ln_cli.run_review, refusal=ln_cli.EXIT_CANNOT,
        exits="0 listed (an empty list included); 2 could not run.",
    )  # fmt: skip
    review.add_argument(
        "--json",
        action="store_true",
        help="print the pending review items as one JSON object, for a program",
    )
    override = _subparser(
        commands, "override",
        "record your own answer for an artist, album, song or cover",
        ln_cli_override.run_override, refusal=ln_cli.EXIT_REFUSED,
        exits="0 saved; 1 refused (a bad value, file, or overrides file); 2 usage.",
    )  # fmt: skip
    override.add_argument("--artist", metavar="NAME", help="the artist ruled on")
    override.add_argument(
        "--album",
        metavar="NAME",
        help="the album ruled on (with --artist, or with --artist and --title)",
    )
    override.add_argument(
        "--title", metavar="NAME", help="the song title ruled on (with --artist)"
    )
    answers = override.add_mutually_exclusive_group()
    answers.add_argument(
        "--mbid",
        metavar="ID",
        help="this MusicBrainz ID is the artist, release group, or recording",
    )
    answers.add_argument(
        "--no-match",
        action="store_true",
        help="no MusicBrainz artist, release group, or recording is this one",
    )
    answers.add_argument(
        "--summary-file",
        type=Path,
        metavar="FILE",
        help="a UTF-8 summary to show instead",
    )
    answers.add_argument(
        "--photo",
        type=Path,
        metavar="FILE",
        help="a jpg, png, or webp photo to show instead",
    )
    override.add_argument(
        "--photo-credit", metavar="TEXT", help="the credit shown with --photo"
    )
    override.add_argument(
        "--cover-key", metavar="KEY", help="the cover ruled on, as `review` names it"
    )
    override.add_argument(
        "--image",
        type=Path,
        metavar="FILE",
        help="the jpg, png, or webp for --cover-key",
    )
    show = _subparser(
        commands,
        "show",
        "print what is held for an artist, album, or song, overrides applied",
        ln_cli_browse.run_show,
        refusal=ln_cli.EXIT_CANNOT,
        exits="0 shown; 1 not held; 2 could not run or invalid options.",
    )
    show.add_argument("--artist", required=True, metavar="NAME", help="the artist")
    show.add_argument(
        "--album",
        metavar="TITLE",
        help="the album (with --artist for an album, or with --title for a song)",
    )
    show.add_argument(
        "--title",
        metavar="SONG",
        help="the song title (with --artist, and optionally --album)",
    )
    show.add_argument(
        "--json",
        action="store_true",
        help="print the record as one JSON object, for a program",
    )
    list_cmd = _subparser(
        commands,
        "list",
        "list cached and override-only artists, albums, and songs",
        ln_cli_browse.run_list,
        refusal=ln_cli.EXIT_CANNOT,
        exits="0 listed (empty included); 2 could not run or invalid options.",
    )
    list_cmd.add_argument(
        "--kind",
        choices=ln_cli_browse.LIST_KINDS,
        default="all",
        help="which record kinds to include",
    )
    list_cmd.add_argument(
        "--state",
        choices=ln_cli_browse.LIST_STATES,
        default="all",
        help="filter by effective state",
    )
    list_cmd.add_argument(
        "--query",
        default="",
        metavar="TEXT",
        help="case-insensitive substring filter across display names",
    )
    list_cmd.add_argument(
        "--limit",
        type=int,
        default=0,
        metavar="N",
        help="maximum entries per kind; 0 means unlimited",
    )
    list_cmd.add_argument(
        "--json",
        action="store_true",
        help="print the listing as one JSON object, for a program",
    )


def _add_admin_commands(commands: _Commands) -> None:
    """status, install, and uninstall."""
    status = _subparser(
        commands, "status", "show linernotes' health",
        ln_cli.run_status, refusal=ln_cli.EXIT_CANNOT,
        exits="0 healthy; 1 needs attention; 2 not installed or cannot judge; "
        "75 only ran out of time; --session-check always 0.",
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
    install = _subparser(
        commands, "install", "write the config and load the watch agent",
        ln_cli.run_install, refusal=ln_cli.EXIT_CANNOT,
        exits="0 installed; 2 refused or could not run.",
    )  # fmt: skip
    install.add_argument(
        "--albums", type=Path, metavar="DIR",
        help="the albums folder bulk walks; kept as configured when left out",
    )  # fmt: skip
    install.add_argument(
        "--daily", action="store_true",
        help=f"also load a daily bulk run at {ln_agents.DAILY_TIME}; "
        "without it one is removed",
    )  # fmt: skip
    _subparser(
        commands, "uninstall", "unload both agents; keep the cache, overrides, and config",
        ln_cli.run_uninstall, refusal=ln_cli.EXIT_CANNOT,
        exits="0 uninstalled; 2 could not run.",
    )  # fmt: skip


def build_parser(prog: str | None = None) -> argparse.ArgumentParser:
    """The command line, named `prog` (argv[0]'s file name when None)."""
    parser = stdio_utf8.EscapingArgumentParser(
        prog=prog,
        description=(
            "listensmith linernotes: artist info and album covers, fetched before the "
            "live page needs them."
        ),
        epilog=f"{_PREREQUISITES} {_TOP_EXITS}",
        formatter_class=help_formatter.UnsetHidingFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    _add_run_commands(commands)
    _add_owner_commands(commands)
    _add_admin_commands(commands)
    return parser


def check_override_forms(
    parser: argparse.ArgumentParser, args: argparse.Namespace
) -> None:
    """Exit 2 unless the options make one artist, album, song, or cover ruling."""
    answered = (
        args.mbid is not None
        or args.no_match
        or args.summary_file is not None
        or args.photo is not None
    )
    if (args.artist is None) == (args.cover_key is None):
        parser.error("override: give --artist NAME or --cover-key KEY, not both")
    if args.cover_key is not None and (
        answered or args.album is not None or args.title is not None
    ):
        parser.error(
            "override: --cover-key goes only with --image, never with another answer"
        )
    if args.artist is not None and not answered:
        parser.error(
            "override: --artist needs one of --mbid, --no-match, --summary-file, --photo"
        )
    if (args.album is not None or args.title is not None) and args.photo is not None:
        parser.error(
            "override: --photo applies only to an artist, not an album or song"
        )
    if args.photo_credit is not None and args.photo is None:
        parser.error("override: --photo-credit goes only with --photo")
    if (args.image is not None) != (args.cover_key is not None):
        parser.error("override: --cover-key and --image go together")


def main(
    argv: Sequence[str] | None = None,
    *,
    prog: str | None = None,
    host: ln_host.Host | None = None,
) -> int:
    """Run one linernotes command and return its exit code; `host` replaces the real one."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    parser = build_parser(prog)
    args = parser.parse_args(argv)
    if args.command == "override":
        check_override_forms(parser, args)
    args.prog = parser.prog
    host = real_host() if host is None else host
    try:
        code: int = args.handler(host, args)
    except REFUSALS as error:
        ln_cli.complain(host, str(error))
        return int(args.refusal)
    return code


if __name__ == "__main__":  # pragma: no cover - the CLI entry point; main() is tested
    sys.exit(main())
