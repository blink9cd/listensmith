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
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import NoReturn, TextIO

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
    platform: str = "darwin"


def _no_launchctl(argv: Sequence[str], timeout: float) -> NoReturn:
    """Placeholder launchctl runner on non-macOS hosts."""
    del argv, timeout
    raise launchd_agent.LaunchdError("launchd exists only on macOS")


def non_darwin_launchctl(uid: int) -> launchd_agent.Launchctl:
    """A Launchctl carrying real monotonic time and sleep whose runner refuses launchd."""
    return launchd_agent.Launchctl(
        run=_no_launchctl,
        uid=uid,
        clock=time.monotonic,
        sleep=time.sleep,
    )


def local_now() -> datetime:
    """This moment, in this machine's local zone, carrying its UTC offset."""
    return datetime.now().astimezone()


def real_host(script: Path) -> Host:  # pragma: no cover - the real host seam
    """The Host of this process, whose entry script is `script`.

    The CLI passes its own resolved path, so a renamed entry point needs no edit here.
    """
    if sys.platform == "win32":
        uid = 0
        fstab: Path | None = None
    else:
        uid = os.getuid()
        fstab = store_agent_env.LIVE_FSTAB
    launchctl = (
        launchd_agent.real_launchctl()
        if sys.platform == "darwin"
        else non_darwin_launchctl(uid)
    )
    return Host(
        home=Path.home(),
        uid=uid,
        python=sys.executable,
        script=script,
        now=local_now,
        launchctl=launchctl,
        run=lambda argv, timeout: run_bounded(
            argv, timeout=timeout, env=store_config.untranslated(os.environ)
        ),
        out=sys.stdout,
        err=sys.stderr,
        fstab=fstab,
        platform=sys.platform,
    )
