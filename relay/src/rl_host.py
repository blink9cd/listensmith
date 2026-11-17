"""The process-level facts the relay reads, gathered into one injectable `Host`.

Every fact a command takes from its process (the home folder, the uid, the interpreter,
its own script, the wall clock, launchctl, the subprocess runner for git and scutil, and
the two output streams) arrives through a `Host`, so a test replaces each with a fake
and nothing under test reaches the machine. `real_host` builds this process's. The shape
is linernotes' `ln_host.Host` with a wall clock in place of `now` and no fetcher; it is
not imported, because that one names linernotes' script.

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

import rl_libs  # noqa: F401 - puts launchd_agent, bounded_run and the store on sys.path

import launchd_agent
import store_config
from bounded_run import run_bounded

if sys.platform == "win32":
    # The relay runs under launchd only; this arm also lets a win32 type-check pass treat
    # the POSIX names below as unreachable rather than missing.
    raise ImportError("listensmith relay needs POSIX")


@dataclass(frozen=True)
class Host:
    """Every process-level fact a command reads.

    `python` is the interpreter the agent runs the relay under, kept unresolved as
    `sys.executable` names it; `script` is this checkout's `relay.py`, resolved; `clock`
    returns wall seconds (`time.time`); `run` runs git and scutil, bounded.
    """

    home: Path
    uid: int
    python: str
    script: Path
    clock: Callable[[], float]
    launchctl: launchd_agent.Launchctl
    run: launchd_agent.RunCmd
    out: TextIO
    err: TextIO


def real_host(script: Path) -> Host:  # pragma: no cover - real host seam
    """The Host of this process, whose entry script is `script`.

    git runs under `store_config.untranslated`, because `store_config` reads its "not a
    git repository" message as text.
    """
    return Host(
        home=Path.home(),
        uid=os.getuid(),
        python=sys.executable,
        script=script,
        clock=time.time,
        launchctl=launchd_agent.real_launchctl(),
        run=lambda argv, timeout: run_bounded(
            argv, timeout=timeout, env=store_config.untranslated(os.environ)
        ),
        out=sys.stdout,
        err=sys.stderr,
    )
