"""Fake host seams for the relay's suites: launchd, git, the clock and HOME.

`make_kit` builds an `rl_host.Host` whose home is a fresh temporary folder, whose
`launchctl` is a scripted `FakeLaunchd`, whose `run` is a scripted `FakeGit`, whose
`run_tool` and interpreter are `_rl_app_fixtures`' fakes, and whose clock is a
`FakeClock`, so no test reaches the real HOME, `~/Library/LaunchAgents`, launchd, a
real repository, a real interpreter or the real signing setting. The script path it
names is invented and never run. The shapes are linernotes' host fixtures', copied
rather than imported because those build linernotes' `Host`.

Entry point assumptions: imported only, after `_rl_fixtures`.
"""

from __future__ import annotations

import io
import os
import subprocess
import sys
import unittest
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

import _rl_app_fixtures
import _rl_fixtures
import rl_host

import launchd_agent
import rl_libs

# signed_app's fixtures, in the tests/ folder of the signed_app rl_libs found.
sys.path.insert(0, str(rl_libs.signed_app_folder(Path(rl_libs.__file__)) / "tests"))

from _app_fixtures import IconTools  # noqa: E402 - import follows the sys.path bootstrap above

#: This process's uid, or an invented one on Windows where launchd never runs.
if sys.platform == "win32":
    UID: Final[int] = 1000
else:
    UID = os.getuid()
#: launchctl print's answer for a label it does not hold.
ABSENT_RC: Final[int] = launchd_agent.PRINT_ABSENT_RC
#: An invented pid, naming the app build's staging folder.
PID: Final[int] = 31337
#: git's exit and stderr for a folder outside every repository.
NOT_A_REPO_RC: Final[int] = 128
NOT_A_REPO_ERR: Final = (
    "fatal: not a git repository (or any of the parent directories): .git\n"
)


#: git's exit when `-C` names a path it cannot change into, such as a file.
CANNOT_CHANGE_RC: Final[int] = 128


def cannot_change_err(path: Path) -> str:
    """The stderr git writes when `-C` names `path`, an existing file."""
    return f"fatal: cannot change to '{path}': Not a directory\n"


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
    """git's answer to `rev-parse --is-inside-work-tree`, from fixed values.

    The default is git's answer for a folder outside every repository, as a temporary
    home is.
    """

    rc: int = NOT_A_REPO_RC
    out: str = ""
    err: str = NOT_A_REPO_ERR
    calls: list[list[str]] = field(default_factory=list)

    def run(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """Answer one git call, recording it.

        `-C` naming an existing path that is not a folder fails as real git does, before
        any fixed answer: git cannot change into a file.
        """
        args = list(argv)
        self.calls.append(args)
        if "-C" in args[:-1]:
            target = Path(args[args.index("-C") + 1])
            if target.exists() and not target.is_dir():
                return done(args, CANNOT_CHANGE_RC, "", cannot_change_err(target))
        return done(args, self.rc, self.out, self.err)


@dataclass
class Kit:
    """A fake host and the fakes and streams behind it."""

    host: rl_host.Host
    home: Path
    launchd: FakeLaunchd
    git: FakeGit
    clock: _rl_fixtures.FakeClock
    out: io.StringIO
    err: io.StringIO
    #: The app build's tools and the invented interpreter it copies.
    tools: _rl_app_fixtures.FakeTools
    interpreter: rl_host.Interpreter
    #: The icon tools' fake, which sits in front of `tools` in the host's run_tool.
    icons: EnvIconTools


@dataclass
class EnvIconTools(IconTools):
    """`IconTools`, for a tool seam that also takes ``env``: only the other tools get it."""

    def run(  # type: ignore[override]  # adds an optional env, which the base never passes
        self,
        argv: Sequence[str],
        *,
        cwd: Path,
        timeout: float,
        env: Mapping[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        """An icon tool's answer; any other call goes on to `base` with its `env`."""
        if Path(argv[0]).name in ("inkscape", "sips", "iconutil"):
            return super().run(argv, cwd=cwd, timeout=timeout)
        return self.base(argv, cwd=cwd, timeout=timeout, env=env)


def make_kit(test: unittest.TestCase) -> Kit:
    """A host on a temporary home, removed when `test` ends, with fresh fakes.

    The home holds an invented signing setting, so an install signs with a fake identity.
    """
    home = _rl_fixtures.temp_home(test) / "home"
    home.mkdir()
    launchd, git, clock = FakeLaunchd(), FakeGit(), _rl_fixtures.FakeClock()
    out, err = io.StringIO(), io.StringIO()
    tools = _rl_app_fixtures.FakeTools()
    icons = EnvIconTools(tools.run)
    interpreter = _rl_app_fixtures.make_interpreter(home.parent / "interpreter")
    _rl_app_fixtures.write_signing_config(home)
    host = rl_host.Host(
        home=home,
        uid=UID,
        pid=PID,
        script=home.parent / "checkout" / "relay" / "relay.py",
        clock=clock,
        launchctl=launchd.launchctl(),
        run=git.run,
        run_tool=icons.run,
        interpreter=interpreter,
        out=out,
        err=err,
        # Beside the home and absent unless a test writes it: an absent fstab reads as
        # "no scratch volume", and the real /etc/fstab is never read.
        fstab=home.parent / "fstab",
    )
    return Kit(host, home, launchd, git, clock, out, err, tools, interpreter, icons)
