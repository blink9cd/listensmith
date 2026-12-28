"""The process-level facts the relay reads, gathered into one injectable `Host`.

Every fact a command takes from its process (the home folder, the uid, the pid, the
facts of the interpreter's build, its own script, the wall clock, launchctl, the
subprocess runner for git and scutil, the runner for the app build's tools, and the two
output streams) arrives through a `Host`, so a test replaces each with a fake and
nothing under test reaches the machine. `real_host` builds this process's. The shape
is linernotes' `ln_host.Host` with a wall clock in place of `now` and no fetcher; it is
not imported, because that one names linernotes' script.

`Interpreter` is what Listensmith Relay.app is built from (`rl_app`): the build's
`sys.base_prefix`, its minor version, whether it is a framework build, and the
site-packages folders of the environment `install` runs in. `interpreter_facts` makes
one from those raw values, and `current_interpreter` reads this process's.

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

import os
import subprocess
import sys
import sysconfig
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, TextIO

import rl_libs  # noqa: F401 - puts launchd_agent, bounded_run, the store and signed_app on sys.path

import app_host
import launchd_agent
import store_agent_env
import store_config
import store_host
from bounded_run import run_bounded


class ToolRun(Protocol):
    """The app build's process seam: run `argv` in `cwd`, bounded by `timeout`.

    `env` None is the tool environment, untranslated and with no git location; the
    confirm run passes the agent's own. Its shape without `env` is signed_app's runner.
    """

    def __call__(
        self,
        argv: Sequence[str],
        *,
        cwd: Path,
        timeout: float,
        env: Mapping[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        """Run one command; raise `subprocess.TimeoutExpired` past `timeout`."""
        ...  # pragma: no cover - a Protocol body is never executed


@dataclass(frozen=True)
class Interpreter:
    """The facts of the interpreter build Listensmith Relay.app is copied from.

    `base_prefix` is `sys.base_prefix`, the build's own folder (a stable link for
    Homebrew's, never a version-stamped one); `version` is its `X.Y`; `framework` is
    whether it is a macOS framework build; `site_packages` are the folders of the
    environment `install` runs in, purelib first, that the app's PYTHONPATH names.
    """

    base_prefix: Path
    version: str
    framework: bool
    site_packages: tuple[Path, ...]


def interpreter_facts(
    *,
    base_prefix: str,
    framework: str,
    purelib: str,
    platlib: str,
    version: tuple[int, int],
) -> Interpreter:
    """The `Interpreter` the raw values describe; platlib only when it differs.

    `framework` is the build's `PYTHONFRAMEWORK` setting, empty for any other build.
    """
    folders = dict.fromkeys(Path(each) for each in (purelib, platlib))
    return Interpreter(
        base_prefix=Path(base_prefix),
        version=f"{version[0]}.{version[1]}",
        framework=bool(framework),
        site_packages=tuple(folders),
    )


def current_interpreter() -> Interpreter:
    """This process's interpreter, read from `sys` and `sysconfig`."""
    return interpreter_facts(
        base_prefix=sys.base_prefix,
        framework=str(sysconfig.get_config_var("PYTHONFRAMEWORK") or ""),
        purelib=sysconfig.get_path("purelib"),
        platlib=sysconfig.get_path("platlib"),
        version=(sys.version_info.major, sys.version_info.minor),
    )


def run_tool(
    argv: Sequence[str],
    *,
    cwd: Path,
    timeout: float,
    env: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run `argv` in `cwd` on this machine, bounded, in `env` or the tool environment.

    A system tool named bare (codesign, sips, iconutil) runs from its fixed path in
    `/usr/bin`, through signed_app's `system_tool_argv`, so a same-named program earlier
    on PATH never receives the signing identity or decides what was signed.
    """
    chosen = app_host.tool_environment(os.environ) if env is None else env
    return run_bounded(
        app_host.system_tool_argv(argv), timeout=timeout, cwd=cwd, env=chosen
    )


@dataclass(frozen=True)
class Host:
    """Every process-level fact a command reads.

    `script` is this checkout's `relay.py`, resolved; `clock`
    returns wall seconds (`time.time`); `run` runs git and scutil, bounded; `pid` names
    the app build's staging folder; `run_tool` runs the app build's tools;
    `interpreter` is the build the app is copied from; and `fstab` is the file handed
    to the store's `store_agent_env` at install, which reads none when it is None.
    """

    home: Path
    uid: int
    pid: int
    script: Path
    clock: Callable[[], float]
    launchctl: launchd_agent.Launchctl
    run: launchd_agent.RunCmd
    run_tool: ToolRun
    interpreter: Interpreter
    out: TextIO
    err: TextIO
    fstab: Path | None
    platform: str = "darwin"


def real_host(script: Path) -> Host:  # pragma: no cover - real host seam
    """The Host of this process, whose entry script is `script`.

    git runs under `store_config.untranslated`, because `store_config` reads its "not a
    git repository" message as text.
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
        else store_host.non_darwin_launchctl(uid)
    )
    return Host(
        home=Path.home(),
        uid=uid,
        pid=os.getpid(),
        script=script,
        clock=time.time,
        launchctl=launchctl,
        run=lambda argv, timeout: run_bounded(
            argv, timeout=timeout, env=store_config.untranslated(os.environ)
        ),
        run_tool=run_tool,
        interpreter=current_interpreter(),
        out=sys.stdout,
        err=sys.stderr,
        fstab=fstab,
        platform=sys.platform,
    )
