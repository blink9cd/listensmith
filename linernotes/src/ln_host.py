"""The process-level facts linernotes' commands read, gathered into one injectable `Host`.

Every fact a command takes from its process (the home folder, the uid, the interpreter,
its own script, the clock, launchctl, the subprocess runner for git, the network fetch,
and the two output streams) arrives through a `Host`, so a test replaces each with a fake
and nothing under test reaches the machine or the network. `real_host` builds this
process's. The shape is the store's `store_host.Host`, plus `fetch`; it is not imported,
because the store's names the store's script.

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TextIO

import ln_http
import ln_libs  # noqa: F401 - puts launchd_agent and bounded_run on sys.path
from ln_http import Fetcher

import launchd_agent
from bounded_run import run_bounded

if sys.platform == "win32":
    # The agents run under launchd only; this arm also lets a win32 type-check pass treat
    # the POSIX names below as unreachable rather than missing.
    raise ImportError("listensmith linernotes needs POSIX")


@dataclass(frozen=True)
class Host:
    """Every process-level fact a command reads.

    `python` is the interpreter the agents run linernotes under, kept unresolved as
    `sys.executable` names it; `script` is this checkout's `linernotes.py`, resolved;
    `now` returns a timezone-aware local time; `run` runs git, bounded; `fetch` is the
    paced real fetcher, or a fake.
    """

    home: Path
    uid: int
    python: str
    script: Path
    now: Callable[[], datetime]
    launchctl: launchd_agent.Launchctl
    run: launchd_agent.RunCmd
    fetch: Fetcher
    out: TextIO
    err: TextIO


def local_now() -> datetime:
    """This moment, in this machine's local zone, carrying its UTC offset."""
    return datetime.now().astimezone()


def epoch(host: Host) -> int:
    """The host's clock in whole epoch seconds, as the cache stores times."""
    return int(host.now().timestamp())


def untranslated(environ: Mapping[str, str]) -> dict[str, str]:
    """A copy of `environ` in which git speaks untranslated English.

    The linked-worktree check reads git's "not a git repository" as text; `LC_ALL=C`
    outranks every other locale variable.
    """
    return {**environ, "LC_ALL": "C"}


def real_fetch() -> Fetcher:  # pragma: no cover - real network seam
    """The paced real fetcher, sending `listensmith-linernotes/<version>`."""
    agent = ln_http.user_agent(ln_http.PYPROJECT)
    return ln_http.paced(
        ln_http.real_fetcher(agent), clock=time.monotonic, sleep=time.sleep
    )


def real_host(script: Path) -> Host:  # pragma: no cover - real host seam
    """The Host of this process, whose entry script is `script`."""
    return Host(
        home=Path.home(),
        uid=os.getuid(),
        python=sys.executable,
        script=script,
        now=local_now,
        launchctl=launchd_agent.real_launchctl(),
        run=lambda argv, timeout: run_bounded(
            argv, timeout=timeout, env=untranslated(os.environ)
        ),
        fetch=real_fetch(),
        out=sys.stdout,
        err=sys.stderr,
    )
