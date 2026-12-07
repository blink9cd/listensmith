"""Run one linernotes command against the invented responses in `responses/`, offline.

`--command bulk|review|show|override` runs `linernotes.main` with a `Host` whose `fetch` answers
each URL from `responses/index.json` (URL to file name) and refuses every other URL with
an `UnknownUrl` naming it, so nothing reaches the network and a changed request fails
loudly. An image URL (`IMAGE` in the index) is answered with a few JPEG signature bytes.
launchctl and git are refused too: none of the four commands needs them. The clock is
fixed, so the output is the same on every run and `expected/` can be compared with
`diff`. Every value served is invented.

Entry point assumptions: run as a script with the venv's Python (3.12 or newer), as
`README.md` shows,
with `HOME` set to the same temporary folder as `--home`.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Final

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent))

import linernotes  # noqa: E402 - the entry point, one folder up
import contract  # noqa: E402 - on sys.path once linernotes is imported
import help_formatter  # noqa: E402 - on sys.path once linernotes is imported
import launchd_agent  # noqa: E402 - on sys.path once linernotes is imported
import ln_host  # noqa: E402 - on sys.path once linernotes is imported
from ln_http import Fetcher  # noqa: E402 - on sys.path once linernotes is imported

RESPONSES: Final = _HERE / "responses"
#: The index value that means "answer with the sample image".
IMAGE: Final = "IMAGE"
#: The sample image: a JPEG signature and a word, enough for linernotes' image check.
IMAGE_BODY: Final = b"\xff\xd8\xff" + b"sample"
#: The fixed moment every run happens at.
NOW: Final = datetime(2026, 11, 9, 9, 30, tzinfo=timezone.utc)
#: The dispatcher's program name for linernotes, which the printed commands start with.
PROG: Final = f"{contract.DISPATCHER_COMMAND} linernotes"
COMMANDS: Final = ("bulk", "review", "show", "override")


class UnknownUrl(Exception):
    """A request the sample responses do not hold."""


class Refused(Exception):
    """A host seam the sample commands never need."""


def replay_fetch(index: dict[str, str]) -> Fetcher:
    """A `Fetcher` answering from `index`, refusing every other URL."""

    def fetch(url: str, timeout: float) -> bytes:
        name = index.get(url)
        if name is None:
            raise UnknownUrl(f"the sample responses do not hold {url}")
        if name == IMAGE:
            return IMAGE_BODY
        return (RESPONSES / name).read_bytes()

    return fetch


def refuse(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
    """Refuse a launchctl or git call."""
    raise Refused(f"the sample does not run {argv[0]}")


def _uid() -> int:
    """This process's uid, or 0 on Windows where launchd never runs."""
    if sys.platform == "win32":  # pragma: only-on win32
        return 0
    return os.getuid()  # pragma: only-on posix


def sample_host(home: Path) -> ln_host.Host:
    """A Host on `home` that answers from the sample responses and touches no system."""
    index = json.loads((RESPONSES / "index.json").read_text(encoding="utf-8"))
    uid = _uid()
    return ln_host.Host(
        home=home,
        uid=uid,
        python=sys.executable,
        script=Path(linernotes.__file__).resolve(),
        now=lambda: NOW,
        launchctl=launchd_agent.Launchctl(
            run=refuse, uid=uid, clock=time.monotonic, sleep=time.sleep
        ),
        run=refuse,
        fetch=replay_fetch(index),
        out=sys.stdout,
        err=sys.stderr,
        # The sample never installs, so this is never read; it names a file under the
        # sample's own home rather than the real /etc/fstab all the same.
        fstab=home / "fstab",
    )


def command_argv(args: argparse.Namespace) -> list[str]:
    """The linernotes arguments for the chosen command."""
    if args.command == "bulk":
        return ["bulk", "--albums", str(args.albums)]
    if args.command == "show":
        return ["show", "--artist", args.artist]
    if args.command == "override":
        return ["override", "--artist", args.artist, "--mbid", args.mbid]
    return ["review"]


def build_parser() -> argparse.ArgumentParser:
    """The command line."""
    parser = argparse.ArgumentParser(
        description="Run a linernotes command against the invented sample responses.",
        epilog="Prerequisites: Python 3.12 or newer; make_albums.py run first for bulk, "
        "and bulk first for review, show and override. "
        "Exit codes: the linernotes command's own; 2 usage.",
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    parser.add_argument(
        "--home", type=Path, required=True, metavar="DIR", help="the temporary home"
    )
    parser.add_argument(
        "--albums", type=Path, metavar="DIR", help="the sample albums folder, for bulk"
    )
    parser.add_argument(
        "--command", required=True, choices=COMMANDS, help="the command to run"
    )
    parser.add_argument(
        "--artist", metavar="NAME", help="the artist, for show and override"
    )
    parser.add_argument("--mbid", metavar="ID", help="the ruling's MBID, for override")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the chosen command and return its exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "bulk" and args.albums is None:
        parser.error("bulk needs --albums")
    if args.command in ("show", "override") and args.artist is None:
        parser.error(f"{args.command} needs --artist")
    if args.command == "override" and args.mbid is None:
        parser.error("override needs --mbid")
    return linernotes.main(command_argv(args), prog=PROG, host=sample_host(args.home))


if __name__ == "__main__":  # pragma: no cover - the script entry point
    sys.exit(main())
