"""listensmith: one command for the family's roles, `python listensmith.py <role> ...`.

A thin dispatcher. Its parser knows only the role and --version. Everything
after the role goes untouched to that role's main(), whose own parser and companion doc
stay the authority on its options. Each role still runs alone as `<role>/<role>.py`, which
is how launchd runs each role. Only the chosen role is imported.

Importing it puts the two shared libraries the parser needs on `sys.path`, each the
folder of that name beside this file at the repository root, so it keeps working
wherever the repository is moved.

Entry point assumptions: run as a script, or imported by its suite.
"""

from __future__ import annotations

import argparse
import importlib
import sys
import tomllib
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import MappingProxyType
from typing import Final, Protocol

_HERE = Path(__file__).resolve().parent
#: The shared libraries the dispatcher's own parser needs.
_LIBRARIES: Final = ("stdio_utf8", "help_formatter")


def _sibling_library(name: str, start: Path) -> Path:
    """The `<name>` folder beside `start`, at the repository root, holding `<name>.py`."""
    folder = start.parent / name
    if (folder / f"{name}.py").is_file():
        return folder
    raise ImportError(f"listensmith: shared library {name} not found beside {start}")


sys.path += [
    str(_sibling_library(name, Path(__file__).resolve())) for name in _LIBRARIES
]

import help_formatter  # noqa: E402 - import follows the sys.path bootstrap above
import stdio_utf8  # noqa: E402 - import follows the sys.path bootstrap above

#: Each role, and the folder (and entry module) that answers it.
COMMANDS: Final[Mapping[str, str]] = MappingProxyType(
    {"store": "store", "linernotes": "linernotes", "relay": "relay"}
)
#: Each role's one line in the dispatcher's help; the role's own --help says the rest.
_SUMMARIES: Final[Mapping[str, str]] = MappingProxyType(
    {
        "store": "the local listen log: serve, import, export, correct, status, install, and uninstall",
        "linernotes": "artist info and streamed covers",
        "relay": "the now-playing relay and the live page",
    }
)
#: The program name a role is handed is this, then the role's: the command a reader
#: types from the clone's root, since installing the project installs no command. Each
#: role's usage line, and every command it prints for its reader to run, starts with it.
_PROG: Final = f"python {Path(__file__).name}"
#: The project manifest, whose [project].version --version prints.
PYPROJECT: Final = _HERE / "pyproject.toml"
#: What --version prints when the manifest cannot be read.
UNKNOWN_VERSION: Final = "unknown"


class ToolMain(Protocol):
    """A role's main: its arguments and the program name to show; its exit code."""

    def __call__(
        self, argv: Sequence[str] | None = ..., *, prog: str | None = ...
    ) -> int:
        """Run the role with *argv*, naming itself *prog*; return the exit code."""


def project_version(path: Path = PYPROJECT) -> str:
    """The manifest's `[project].version`, or `UNKNOWN_VERSION` when it cannot be read."""
    try:
        document = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return UNKNOWN_VERSION
    project = document.get("project")
    version = project.get("version") if isinstance(project, dict) else None
    return version if isinstance(version, str) else UNKNOWN_VERSION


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
            "this file; a role's own --help names anything more it needs."
        ),
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {project_version()}"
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
