"""The process-level facts linernotes' commands read, gathered into one injectable `Host`.

Every fact a command takes from its process (the home folder, the uid, the interpreter,
its own script, the clock, launchctl, the subprocess runner for git, the network fetch,
the two output streams, and the fstab handed to its agents' environment seam) arrives
through a `Host`, so a test replaces each with a fake and nothing under test reaches the
machine or the network. `real_host` builds this process's. The shape is the store's
`store_host.Host`, plus `fetch`; it is its own class, not the store's, because that one
has no fetcher. git runs under the store's `store_config.untranslated`, because the
linked-worktree check reads git's message as text.

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TextIO

import ln_cover
import ln_http
import ln_libs  # noqa: F401 - puts launchd_agent, bounded_run and the store on sys.path
import ln_paths
from ln_http import Fetcher

import launchd_agent
import store_agent_env
import store_config
import store_host
from bounded_run import run_bounded


@dataclass(frozen=True)
class Host:
    """Every process-level fact a command reads.

    `python` is the interpreter the agents run linernotes under, kept unresolved as
    `sys.executable` names it in the direct form (the launcher form names the virtual
    environment's `bin/python`, the store's `store_launcher.agent_program`); `script` is this checkout's `linernotes.py`, resolved;
    `now` returns a timezone-aware local time; `run` runs git, bounded; `fetch` is the
    paced real fetcher, or a fake; `fstab` is the file handed to the store's
    `store_agent_env` at install, which reads none when it is None.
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
    fstab: Path | None
    platform: str = "darwin"


def local_now() -> datetime:
    """This moment, in this machine's local zone, carrying its UTC offset."""
    return datetime.now().astimezone()


def epoch(host: Host) -> int:
    """The host's clock in whole epoch seconds, as the cache stores times."""
    return int(host.now().timestamp())


def cover_guarded_fetcher(general: Fetcher, cover: Fetcher) -> Fetcher:
    """Route cover-host URLs through `cover` (enforcing redirect allowlist) and others through `general`."""

    def dispatch(url: str, timeout: float) -> bytes:
        if ln_cover.on_cover_host(url):
            return cover(url, timeout)
        return general(url, timeout)

    return dispatch


def real_fetch(home: Path) -> Fetcher:  # pragma: no cover - real network seam
    """The paced real fetcher, sending `listensmith-linernotes/<version>`.

    Its MusicBrainz pacing reads and writes the pace file under `home`'s data folder
    (`Paths.pace`, beside the run lock) on the wall clock, so every process that fetches
    under the run lock shares one interval. The file is located per request, so building
    the fetcher reads no config.
    """
    try:
        contact = ln_paths.read_user_agent_contact(home)
    except (OSError, store_config.ConfigError):
        contact = None
    agent = ln_http.user_agent(contact=contact)
    general = ln_http.real_fetcher(agent)
    cover = ln_http.real_fetcher(agent, redirect_validator=ln_cover.on_cover_host)
    return ln_http.paced(
        cover_guarded_fetcher(general, cover),
        clock=time.time,
        sleep=time.sleep,
        last_sent=ln_http.PaceFile(lambda: ln_paths.paths_for(home).pace),
    )


def real_host(script: Path) -> Host:  # pragma: no cover - real host seam
    """The Host of this process, whose entry script is `script`."""
    if sys.platform == "win32":
        uid = 0
        fstab: Path | None = None
    else:
        uid = os.getuid()
        fstab = store_agent_env.LIVE_FSTAB
    launchctl = (
        launchd_agent.real_launchctl()
        if sys.platform == "darwin"
        else store_host.non_darwin_launchctl(uid)
    )
    # Read once, so the Host's home and the pace file's cannot differ.
    home = Path.home()
    return Host(
        home=home,
        uid=uid,
        python=sys.executable,
        script=script,
        now=local_now,
        launchctl=launchctl,
        run=lambda argv, timeout: run_bounded(
            argv, timeout=timeout, env=store_config.untranslated(os.environ)
        ),
        fetch=real_fetch(home),
        out=sys.stdout,
        err=sys.stderr,
        fstab=fstab,
        platform=sys.platform,
    )
