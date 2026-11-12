"""Fake host seams for the agents, status, read and CLI suites: launchd, git, fetch and HOME.

`make_kit` builds an `ln_host.Host` whose home is a fresh temporary folder, whose
`launchctl` is a scripted `FakeLaunchd`, whose `run` is a scripted `FakeGit` and whose
`fetch` is a `FakeFetch`, so no test reaches the real HOME, `~/Library/LaunchAgents`,
launchd, a real repository or the network. The interpreter and script paths it names are
invented and never run. The shapes follow the store's own host fixtures, copied rather than
imported because those build the store's `Host`.

Entry point assumptions: imported only, after `_ln_fixtures`.
"""

from __future__ import annotations

import io
import os
import subprocess
import sys
import unittest
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import _ln_fixtures
import ln_host

import launchd_agent

if sys.platform == "win32":
    # POSIX only, as ln_host is; also lets a win32 type-check pass skip POSIX names.
    raise unittest.SkipTest("linernotes runs on POSIX only")

#: This process's uid.
UID: int = os.getuid()
#: A fixed, invented local time with its UTC offset.
NOW: datetime = datetime(2026, 11, 9, 9, 30, tzinfo=timezone(timedelta(hours=-5)))
#: NOW in epoch seconds, as the cache stores it.
NOW_EPOCH: int = int(NOW.timestamp())
#: An invented interpreter path the plists name; nothing runs it.
PYTHON = "/usr/local/invented/bin/python3"
#: launchctl print's answer for a label it does not hold.
ABSENT_RC = launchd_agent.PRINT_ABSENT_RC
#: git's exit and stderr for a folder outside every repository.
NOT_A_REPO_RC = 128
NOT_A_REPO_ERR = (
    "fatal: not a git repository (or any of the parent directories): .git\n"
)


def done(
    argv: Sequence[str], code: int, out: str = "", err: str = ""
) -> subprocess.CompletedProcess[str]:
    """A finished process answering `argv` with `code`, `out` and `err`."""
    return subprocess.CompletedProcess(list(argv), code, out, err)


@dataclass
class FakeLaunchd:
    """launchd as a set of loaded labels: print, bootout and bootstrap act on it."""

    loaded: set[str] = field(default_factory=set)
    #: Labels bootstrap refuses to load.
    refuse: set[str] = field(default_factory=set)
    calls: list[list[str]] = field(default_factory=list)
    time: float = 0.0

    def run(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """Answer one launchctl call as launchd would, recording it."""
        args = list(argv)
        self.calls.append(args)
        verb = args[1]
        if verb == "bootstrap":
            label = Path(args[3]).stem
            if label not in self.refuse:
                self.loaded.add(label)
            return done(args, 0)
        label = args[2].rsplit("/", 1)[1]
        if verb == "bootout":
            self.loaded.discard(label)
            return done(args, 0)
        return done(args, 0 if label in self.loaded else ABSENT_RC)

    def clock(self) -> float:
        """The fake monotonic clock."""
        return self.time

    def sleep(self, seconds: float) -> None:
        """Advance the fake clock instead of waiting."""
        self.time += seconds

    def launchctl(self) -> launchd_agent.Launchctl:
        """The Launchctl a host hands launchd_agent."""
        return launchd_agent.Launchctl(
            run=self.run, uid=UID, clock=self.clock, sleep=self.sleep
        )


@dataclass
class FakeGit:
    """git rev-parse --git-dir --git-common-dir, answered from two fixed directories."""

    git_dir: str = ".git"
    common_dir: str = ".git"
    rc: int = 0
    err: str = ""
    calls: list[list[str]] = field(default_factory=list)

    def run(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """Answer one git call, recording it."""
        args = list(argv)
        self.calls.append(args)
        return done(args, self.rc, f"{self.git_dir}\n{self.common_dir}\n", self.err)


@dataclass
class Kit:
    """A fake host and the fakes and streams behind it."""

    host: ln_host.Host
    home: Path
    launchd: FakeLaunchd
    git: FakeGit
    fetch: _ln_fixtures.FakeFetch
    out: io.StringIO
    err: io.StringIO


def make_kit(
    test: unittest.TestCase,
    responses: dict[str, bytes | Exception] | None = None,
) -> Kit:
    """A host on a temporary home, removed when `test` ends, with fresh fakes."""
    home = _ln_fixtures.temp_home(test).resolve() / "home"
    home.mkdir()
    launchd, git = FakeLaunchd(), FakeGit()
    fetch = _ln_fixtures.FakeFetch(dict(responses or {}))
    out, err = io.StringIO(), io.StringIO()
    host = ln_host.Host(
        home=home,
        uid=UID,
        python=PYTHON,
        script=home.parent / "checkout" / "linernotes" / "linernotes.py",
        now=lambda: NOW,
        launchctl=launchd.launchctl(),
        run=git.run,
        fetch=_ln_fixtures.as_fetcher(fetch),
        out=out,
        err=err,
    )
    return Kit(host, home, launchd, git, fetch, out, err)
