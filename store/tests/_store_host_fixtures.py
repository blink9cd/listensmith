"""Fake host seams for the config, agents, status and CLI suites: launchd, git and HOME.

`make_kit` builds a `store_host.Host` whose home is a fresh temporary folder, whose
`launchctl` is a scripted `FakeLaunchd` and whose `run` is a scripted `FakeGit`, so no
test reaches the real HOME, `~/Library/LaunchAgents`, launchd or a real repository; it
also moves `store_launcher`'s location off the enclosing checkout layout, so no kit install asks
the real Listensmith Launcher. The interpreter and script paths it names are invented and
never run. `serve_on_user_port` binds a real store server on 127.0.0.1, on a port the
contract's port rule accepts.

Entry point assumptions: imported only, after `_store_fixtures`, which puts the store's
modules on `sys.path`.
"""

from __future__ import annotations

import io
import os
import random
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import _store_fixtures  # noqa: F401 - puts the store's modules on sys.path
import contract  # on sys.path once _store_fixtures is imported
import launchd_agent  # on sys.path once _store_fixtures is imported
import store_config  # on sys.path once _store_fixtures is imported
import store_host  # on sys.path once _store_fixtures is imported
import store_launcher  # on sys.path once _store_fixtures is imported
import store_server  # on sys.path once _store_fixtures is imported

#: This process's uid, or an invented one on Windows where launchd never runs.
if sys.platform == "win32":
    UID: int = 1000
else:
    UID = os.getuid()
#: A fixed, invented local time with its UTC offset.
NOW: datetime = datetime(2026, 11, 9, 9, 30, tzinfo=timezone(timedelta(hours=-5)))
#: An invented interpreter path the plists name; nothing runs it.
PYTHON = "/usr/local/invented/bin/python3"
#: launchctl print's answer for a label it does not hold.
ABSENT_RC = launchd_agent.PRINT_ABSENT_RC
#: git's exit for a folder outside every repository, and for any other fatal error.
NOT_A_REPO_RC = 128
#: git's stderr for a folder outside every repository.
NOT_A_REPO_ERR = (
    "fatal: not a git repository (or any of the parent directories): .git\n"
)
#: The same message when the search for a repository stops at a mount point.
MOUNT_POINT_ERR = (
    "fatal: not a git repository (or any parent up to mount point /invented)\n"
)
#: The message for a pruned linked worktree, whose `.git` file names a missing folder.
PRUNED_WORKTREE_ERR = (
    "fatal: not a git repository: /invented/repo/.git/worktrees/gone\n"
)
#: An invented stderr for a git failure that says nothing about where the folder is.
OTHER_FAILURE_ERR = "fatal: invented failure, unsafe repository\n"
#: How many user-range ports `serve_on_user_port` tries before giving up.
PORT_TRIES = 50


def done(
    argv: Sequence[str], code: int, out: str = "", err: str = ""
) -> subprocess.CompletedProcess[str]:
    """A finished process answering `argv` with `code`, `out` and `err`."""
    return subprocess.CompletedProcess(list(argv), code, out, err)


@dataclass
class FakeLaunchd:
    """launchd as a set of loaded labels: print, bootout and bootstrap act on it."""

    loaded: set[str] = field(default_factory=set)
    #: Labels whose print answers unknown (exit 1).
    unknown: set[str] = field(default_factory=set)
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
            self.loaded.add(Path(args[3]).stem)
            return done(args, 0)
        label = args[2].rsplit("/", 1)[1]
        if verb == "enable":
            return done(args, 0)
        if verb == "bootout":
            self.loaded.discard(label)
            return done(args, 0)
        if label in self.unknown:
            return done(args, 1)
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

    def verbs(self) -> list[tuple[str, str]]:
        """Each verb but print made, as (verb, label or target), in order."""
        return [
            (call[1], Path(call[3]).stem if call[1] == "bootstrap" else call[2])
            for call in self.calls
            if call[1] != "print"
        ]


@dataclass
class FakeGit:
    """git rev-parse, answered from a list of fake work trees and two directories."""

    work_trees: list[Path] = field(default_factory=list)
    git_dir: str = ".git"
    common_dir: str = ".git"
    #: The exit `--git-dir --git-common-dir` answers, with `dir_err` on stderr.
    dir_rc: int = 0
    dir_err: str = NOT_A_REPO_ERR
    #: Its stdout, when set, instead of the two directories.
    dir_out: str | None = None
    #: The stderr `--is-inside-work-tree` answers outside every tree, with exit 128.
    tree_err: str = NOT_A_REPO_ERR
    #: An exception every call raises instead of answering, when set.
    error: BaseException | None = None
    calls: list[list[str]] = field(default_factory=list)

    def run(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """Answer one git call, recording it."""
        args = list(argv)
        self.calls.append(args)
        if self.error is not None:
            raise self.error
        folder = Path(args[2])
        if "--is-inside-work-tree" in args:
            inside = any(
                tree == folder or tree in folder.parents for tree in self.work_trees
            )
            if inside:
                return done(args, 0, "true\n")
            return done(args, NOT_A_REPO_RC, err=self.tree_err)
        out = f"{self.git_dir}\n{self.common_dir}\n"
        err = self.dir_err if self.dir_rc else ""
        return done(
            args, self.dir_rc, out if self.dir_out is None else self.dir_out, err
        )


@dataclass
class Kit:
    """A fake host and the fakes and streams behind it."""

    host: store_host.Host
    home: Path
    launchd: FakeLaunchd
    git: FakeGit
    out: io.StringIO
    err: io.StringIO


def make_kit(test: unittest.TestCase, now: datetime = NOW) -> Kit:
    """A host on a temporary home, removed when `test` ends, with fresh fakes."""
    folder = tempfile.TemporaryDirectory()
    test.addCleanup(folder.cleanup)
    home = Path(folder.name).resolve() / "home"
    home.mkdir()
    launchd, git = FakeLaunchd(), FakeGit()
    out, err = io.StringIO(), io.StringIO()
    # The launcher seam's location is moved off the enclosing checkout layout, so the kit's
    # installs build the direct form wherever the suite runs, and never ask the real
    # launcher CLI; a launcher case plants its own checkout (`_store_launcher_tree`).
    off_layout = home.parent / "checkout" / "store" / "src" / "store_launcher.py"
    test.enterContext(mock.patch.object(store_launcher, "_LOCATION", off_layout))
    host = store_host.Host(
        home=home,
        uid=UID,
        python=PYTHON,
        script=Path("/invented/checkout/store/store.py"),
        now=lambda: now,
        launchctl=launchd.launchctl(),
        run=git.run,
        out=out,
        err=err,
        # Beside the home and absent unless a test writes it: an absent fstab reads as
        # "no scratch volume", and the real /etc/fstab is never read.
        fstab=home.parent / "fstab",
    )
    return Kit(host, home, launchd, git, out, err)


def default_config(kit: Kit) -> store_config.StoreConfig:
    """The config `kit`'s home holds when it has no config file."""
    return store_config.StoreConfig(
        data_dir=store_config.default_data_dir(kit.home),
        export_destination=None,
        port=contract.load_defaults().store_port,
        export_time=store_config.DEFAULT_EXPORT_TIME,
    )


def user_ports() -> list[int]:
    """Ports the contract's port rule accepts, shuffled, other than the relay's."""
    defaults = contract.load_defaults()
    ports = [
        port
        for port in random.sample(contract.USER_PORTS, PORT_TRIES)
        if port not in (defaults.relay_port, defaults.store_port)
    ]
    return ports


def free_user_port() -> int:
    """A user-range port nothing listens on at the moment of asking."""
    for port in user_ports():
        with socket.socket() as probe:
            try:
                probe.bind((store_server.LOOPBACK_HOST, port))
            except OSError:
                continue
            return port
    raise AssertionError("no free user-range port")  # pragma: no cover - a full host


def serve_on_user_port(
    test: unittest.TestCase, *, token: str, database: Path
) -> store_server.StoreServer:
    """A real store server on a free user-range port, served on a thread until `test` ends."""
    for port in user_ports():
        try:
            server = store_server.make_server(
                port=port, token=token, database=database, log=io.StringIO()
            )
        except OSError:
            continue
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        test.addCleanup(server.server_close)
        test.addCleanup(server.shutdown)
        return server
    raise AssertionError("no free user-range port")  # pragma: no cover - a full host
