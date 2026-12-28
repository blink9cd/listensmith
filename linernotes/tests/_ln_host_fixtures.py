"""Fake host seams for the agents, status, read and CLI suites: launchd, git, fetch and HOME.

`make_kit` builds an `ln_host.Host` whose home is a fresh temporary folder, whose
`launchctl` is a scripted `FakeLaunchd`, whose `run` is a scripted `FakeGit` and whose
`fetch` is a `FakeFetch`, so no test reaches the real HOME, `~/Library/LaunchAgents`,
launchd, a real repository or the network. The interpreter and script paths it names are
invented and never run, and the store's `store_launcher` seam is moved off the enclosing checkout
layout, so no kit install asks the real Listensmith Launcher. The shapes follow the store's
own host fixtures, copied rather than imported because those build the store's `Host`.

Entry point assumptions: imported only, after `_ln_fixtures`.
"""

from __future__ import annotations

import dataclasses
import io
import os
import subprocess
import sys
import unittest
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import _ln_fixtures
import ln_host

import launchd_agent
import store_launcher

#: This process's uid, or an invented one on Windows where launchd never runs.
if sys.platform == "win32":
    UID: int = 1000
else:
    UID = os.getuid()
#: A fixed, invented local time with its UTC offset.
NOW: datetime = datetime(2026, 11, 9, 9, 30, tzinfo=timezone(timedelta(hours=-5)))
#: NOW in epoch seconds, as the cache stores it.
NOW_EPOCH: int = int(NOW.timestamp())
#: An invented interpreter path the plists name; nothing runs it.
PYTHON = "/usr/local/invented/bin/python3"
#: launchctl print's answer for a label it does not hold.
ABSENT_RC = launchd_agent.PRINT_ABSENT_RC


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
        if verb == "enable":
            return done(args, 0)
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


def later(kit: Kit, seconds: float) -> ln_host.Host:
    """`kit`'s host, `seconds` further on."""
    then = kit.host.now() + timedelta(seconds=seconds)
    return dataclasses.replace(kit.host, now=lambda: then)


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
    # The store's launcher seam is moved off the enclosing checkout layout, so the kit's installs
    # build the direct form wherever the suite runs and never ask the real launcher CLI.
    off_layout = home.parent / "checkout" / "store" / "src" / "store_launcher.py"
    test.enterContext(mock.patch.object(store_launcher, "_LOCATION", off_layout))
    host = ln_host.Host(
        home=home,
        uid=UID,
        python=PYTHON,
        script=Path("/invented/checkout/linernotes/linernotes.py"),
        now=lambda: NOW,
        launchctl=launchd.launchctl(),
        run=git.run,
        fetch=_ln_fixtures.as_fetcher(fetch),
        out=out,
        err=err,
        # Beside the home and absent unless a test writes it: an absent fstab reads as
        # "no scratch volume", and the real /etc/fstab is never read.
        fstab=home.parent / "fstab",
    )
    return Kit(host, home, launchd, git, fetch, out, err)
