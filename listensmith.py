"""listensmith: one command for the family's roles, `python listensmith.py <role> ...`.

A thin dispatcher. Its parser knows only the role and --version. Everything
after the role goes untouched to that role's main(), whose own parser and companion doc
stay the authority on its options. Each role also runs alone from its own folder (as
`<role>/<role>.py`, or `<folder>/<folder>.py` where the folder name differs, such as
`importers/importers.py` or `*_adapter/*_adapter.py`), which
is how launchd runs each role. Only the chosen role is imported.

Importing it puts the two shared libraries the parser needs on `sys.path`, each found by
the store's one library lookup in `store/src/store_libs.py`, the folder of that name
beside this file at the repository root, so it keeps working wherever the repository is
moved.

It also puts the project's `contract/` folder, beside this file, on `sys.path`: the
contract's `project_version` is the one reader of the version --version prints.

Entry point assumptions: run as a script, or imported by its suite.
"""

from __future__ import annotations

import argparse
import importlib
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import MappingProxyType
from typing import Final, Protocol

_HERE = Path(__file__).resolve().parent
#: The shared libraries the dispatcher's own parser needs.
_LIBRARIES: Final = ("stdio_utf8", "help_formatter")


# store/src/, below this folder, holds the one library lookup every role shares.
sys.path.append(str(_HERE / "store" / "src"))
import store_libs  # noqa: E402 - import follows the sys.path line above

# Searched from store_libs' own file rather than this one, so the dispatcher's libraries
# are found from where every role's are.
sys.path += [
    str(folder)
    for folder in store_libs.library_folders(
        _LIBRARIES, Path(store_libs.__file__).resolve()
    )
]

# The project's contract, beside this file, holds the one reader of the project version.
sys.path.append(str(_HERE / "contract"))

import contract  # noqa: E402 - import follows the sys.path bootstrap above
import help_formatter  # noqa: E402 - import follows the sys.path bootstrap above
import stdio_utf8  # noqa: E402 - import follows the sys.path bootstrap above

#: Each role, and the folder (and entry module) that answers it.
COMMANDS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "store": "store",
        "linernotes": "linernotes",
        "relay": "relay",
        "monitor": "monitor",
        "recap": "recap",
        "import": "importers",
        "insights": "insights",
        "studio": "studio",
        "lastfm": "lastfm",
        "compare": "compare",
        "apple-music": "apple_music_adapter",
        "spotify": "spotify_adapter",
        "podcasts": "podcasts_adapter",
        "windows": "windows_adapter",
        "tray": "tray",
    }
)
#: Each role's one line in the dispatcher's help; the role's own --help says the rest.
_SUMMARIES: Final[Mapping[str, str]] = MappingProxyType(
    {
        "store": "the local listen log: serve, import, export, correct, status, install, and uninstall",
        "linernotes": "artist info and streamed covers",
        "relay": "the now-playing relay and the live page",
        "monitor": "the menu-bar app: build, install, uninstall, and status",
        "recap": "year-in-review and date-range listening analysis",
        "import": "import historical listens from Spotify, Last.fm, Apple Music, or YouTube Music",
        "insights": "metadata cleanup suggestions and deep-cut listening analytics",
        "studio": "local loopback GUI dashboard for imports, cleanup, and insights",
        "lastfm": "read-only Last.fm enrichment cache, obscurity/genre stats, and optional scrobbler bridge",
        "compare": "taste-card export, multi-source Blend matching, and offline SVG share cards",
        "apple-music": "the macOS Apple Music adapter: build, install, uninstall, status, and refused-play recovery",
        "spotify": "the macOS Spotify adapter: build, install, uninstall, and status",
        "podcasts": "the macOS Apple Podcasts adapter: build, install, uninstall, and status",
        "windows": "the Windows SMTC adapter: build, install, uninstall, serve, status, allow, and ignore",
        "tray": "the Windows system tray and control panel (--mode install, uninstall, status, enable, disable, check, or action)",
    }
)
#: The program name a role is handed is this, then the role's: the command a reader
#: types from the clone's root, since installing the project installs no command. Each
#: role's usage line, and every command it prints for its reader to run, starts with it.
_PROG: Final = f"python {Path(__file__).name}"


class ToolMain(Protocol):
    """A role's main: its arguments and the program name to show; its exit code."""

    def __call__(
        self, argv: Sequence[str] | None = ..., *, prog: str | None = ...
    ) -> int:
        """Run the role with *argv*, naming itself *prog*; return the exit code."""


def _load_main(command: str) -> ToolMain:
    """Import the role folder's entry module by its path and return its main."""
    folder = str(_HERE / COMMANDS[command])
    # Inserted once: a second load in one process must not stack copies on sys.path.
    if folder not in sys.path:
        sys.path.insert(0, folder)
    module = importlib.import_module(COMMANDS[command])
    tool: ToolMain = module.main
    return tool


def _parser() -> argparse.ArgumentParser:
    """The dispatcher's own CLI: the role, and --version.

    Its name is `_PROG`, the command a reader types, so its usage and epilog name a
    command that runs: the file has no shebang and is not executable.
    """
    parser = stdio_utf8.EscapingArgumentParser(
        prog=_PROG,
        description="The listensmith family: a local listen log and its tools.",
        epilog=(
            "Run `%(prog)s ROLE --help` for a role's own options. Prerequisites: the "
            "Python release that requires-python names in the pyproject.toml beside "
            "this file, with the dependencies it pins installed; a role's own --help "
            "names anything more it needs."
        ),
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {contract.project_version()}"
    )
    # A subcommand rather than a positional argument: the role names a tool, the way
    # `git log` does. Each sub-parser has no options and no --help, so nothing after the
    # role could be read here even if it reached this parser.
    commands = parser.add_subparsers(dest="command", required=True, metavar="ROLE")
    for name in COMMANDS:
        commands.add_parser(name, add_help=False, help=_SUMMARIES[name])
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the chosen role with the remaining arguments and return its exit code."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    args = list(sys.argv[1:] if argv is None else argv)
    # Only the first argument is the dispatcher's: a role's own options, --help among
    # them, are never read here, so `python listensmith.py store --help` is the store's help.
    namespace = _parser().parse_args(args[:1])
    tool = _load_main(namespace.command)
    return tool(args[1:], prog=f"{_PROG} {namespace.command}")


if __name__ == "__main__":  # pragma: no cover - the CLI entry point; main() is tested
    sys.exit(main())
