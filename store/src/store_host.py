"""The process-level facts the store's commands read, gathered into one injectable `Host`.

Every fact a command takes from its process (the home folder, the uid, the interpreter,
its own script, the clock, launchctl, the subprocess runner for git, and the two output
streams) arrives through a `Host`, so a test replaces each with a fake and nothing under
test reaches the machine. `real_host` builds this process's.

Entry point assumptions: imported by the store's modules, with `src/` on `sys.path`.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TextIO

import store_libs  # noqa: F401 - puts launchd_agent and bounded_run on sys.path
import launchd_agent
from bounded_run import run_bounded

if sys.platform == "win32":
    # The store runs under launchd only; this arm also lets a win32 type-check pass
    # treat the POSIX names below as unreachable rather than missing.
    raise ImportError("the listen store needs POSIX")


@dataclass(frozen=True)
class Host:
    """Every process-level fact a command reads.

    `python` is the interpreter the agents run the store under, kept unresolved as
    `sys.executable` names it, so a virtual environment's own `python` stays the one
    named; `store_script` is this checkout's `store.py`, resolved; `now` returns a
    timezone-aware local time; `run` runs git, bounded.
    """

    home: Path
    uid: int
    python: str
    store_script: Path
    now: Callable[[], datetime]
    launchctl: launchd_agent.Launchctl
    run: launchd_agent.RunCmd
    out: TextIO
    err: TextIO


def local_now() -> datetime:
    """This moment, in this machine's local zone, carrying its UTC offset."""
    return datetime.now().astimezone()


def untranslated(environ: Mapping[str, str]) -> dict[str, str]:
    """A copy of `environ` in which git speaks untranslated English.

    The store reads git's "not a git repository" as text, so a translated message would
    refuse every folder outside a repository; `LC_ALL=C` outranks every other locale
    variable, `LANGUAGE` included.
    """
    return {**environ, "LC_ALL": "C"}


def real_host(script: Path) -> Host:  # pragma: no cover - the real host seam
    """The Host of this process, whose entry script is `script`.

    The CLI passes its own resolved path, so a renamed entry point needs no edit here.
    """
    return Host(
        home=Path.home(),
        uid=os.getuid(),
        python=sys.executable,
        store_script=script,
        now=local_now,
        launchctl=launchd_agent.real_launchctl(),
        run=lambda argv, timeout: run_bounded(
            argv, timeout=timeout, env=untranslated(os.environ)
        ),
        out=sys.stdout,
        err=sys.stderr,
    )
