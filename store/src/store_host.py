"""The process-level facts the store's commands read, gathered into one injectable `Host`.

Every fact a command takes from its process (the home folder, the uid, the interpreter,
its own script, the clock, launchctl, the subprocess runner for git, the two output
streams, and the fstab handed to its agents' environment seam) arrives through a
`Host`, so a test replaces each with a fake and nothing under test reaches the machine.
`real_host` builds this process's.

Entry point assumptions: imported by the store's modules, with `src/` on `sys.path`.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TextIO

import store_libs  # noqa: F401 - puts launchd_agent and bounded_run on sys.path
import launchd_agent
import store_agent_env
import store_config
from bounded_run import run_bounded


@dataclass(frozen=True)
class Host:
    """Every process-level fact a command reads.

    `python` is the interpreter the agents run the store under, kept unresolved as
    `sys.executable` names it, so a virtual environment's own `python` stays the one
    named in the direct form (the launcher form names that environment's `bin/python`,
    `store_launcher.agent_program`); `script` is this checkout's `store.py`, resolved; `now` returns a
    timezone-aware local time; `run` runs git, bounded; `fstab` is the file handed to
    `store_agent_env` at install, which reads none when it is None.
    """

    home: Path
    uid: int
    python: str
    script: Path
    now: Callable[[], datetime]
    launchctl: launchd_agent.Launchctl
    run: launchd_agent.RunCmd
    out: TextIO
    err: TextIO
    fstab: Path | None


def local_now() -> datetime:
    """This moment, in this machine's local zone, carrying its UTC offset."""
    return datetime.now().astimezone()


def real_host(script: Path) -> Host:  # pragma: no cover - the real host seam
    """The Host of this process, whose entry script is `script`.

    The CLI passes its own resolved path, so a renamed entry point needs no edit here.
    """
    if sys.platform == "win32":
        raise RuntimeError("the listen store needs POSIX")
    return Host(
        home=Path.home(),
        uid=os.getuid(),
        python=sys.executable,
        script=script,
        now=local_now,
        launchctl=launchd_agent.real_launchctl(),
        run=lambda argv, timeout: run_bounded(
            argv, timeout=timeout, env=store_config.untranslated(os.environ)
        ),
        out=sys.stdout,
        err=sys.stderr,
        fstab=store_agent_env.LIVE_FSTAB,
    )
