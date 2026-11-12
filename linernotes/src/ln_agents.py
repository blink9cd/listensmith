"""linernotes' two LaunchAgents: the watch loop, kept alive, and an optional daily bulk run.

`watch_plist` runs `linernotes.py watch`, which launchd starts at load and restarts whenever
it exits (L1); `daily_plist` runs `linernotes.py bulk` every day at `DAILY_TIME`. Both log
into `<data_dir>/linernotes/logs`, which `install` makes because launchd does not, and both
name the interpreter and script of the checkout `install` runs from.

`install` describes the wanted state: it refuses a script in a linked git worktree (git can
remove such a checkout while the agents still run from it, leaving them nothing to run),
writes the albums folder to `linernotes.toml` when one is given, loads the watch agent, and
loads the daily agent with `daily` or removes one left from an earlier install without it.
Each load is confirmed by `launchd_agent.install_agent`'s read-back. `uninstall` removes
the daily agent first, then the watch agent, and keeps the cache, the overrides and the
config.

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Final

import ln_libs  # noqa: F401 - puts the store and the shared libraries on sys.path
import ln_paths
from ln_host import Host
from ln_types import Paths

import launchd_agent
import os_schedule_gen
import store_config

WATCH_LABEL: Final = "local.listensmith.linernotes.watch"
DAILY_LABEL: Final = "local.listensmith.linernotes.daily"
#: When the daily bulk runs, 24-hour local time.
DAILY_TIME: Final = "05:30"
#: Each agent's whole PATH: launchd's own is minimal, and linernotes needs nothing more.
PATH_VALUE: Final = "/usr/bin:/bin"
#: The log folder's name inside linernotes' data folder.
LOGS_NAME: Final = "logs"
#: The bound on one git call.
GIT_TIMEOUT_S: Final = 5.0
#: What `rev-parse` is asked, one answer line each, in this order.
_DIR_QUESTIONS: Final = ("--git-dir", "--git-common-dir")


class InstallError(Exception):
    """The agents cannot be installed as asked from this checkout."""


def logs_dir(paths: Paths) -> Path:
    """Where both agents' output goes."""
    return paths.root / LOGS_NAME


def log_paths(paths: Paths, name: str) -> tuple[str, str]:
    """`name`'s stdout and stderr log files."""
    logs = logs_dir(paths)
    return str(logs / f"{name}.out.log"), str(logs / f"{name}.err.log")


def plist_path(home: Path, label: str) -> Path:
    """Where `label`'s plist lives under `home`."""
    return os_schedule_gen.launchd_plist_path(home, label)


def watch_plist(host: Host, paths: Paths) -> bytes:
    """The watch agent's plist: `linernotes.py watch`, kept alive."""
    return launchd_agent.build_keepalive_plist(
        label=WATCH_LABEL,
        program_arguments=[host.python, str(host.script), "watch"],
        working_directory=str(host.script.parent),
        log_paths=log_paths(paths, "watch"),
        path_value=PATH_VALUE,
    )


def daily_plist(host: Host, paths: Paths) -> bytes:
    """The daily agent's plist: `linernotes.py bulk` at `DAILY_TIME`."""
    schedule = os_schedule_gen.parse_daily_time(DAILY_TIME)
    assert schedule is not None  # a constant above, pinned by a test
    return os_schedule_gen.build_launchd_plist(
        schedule,
        host.python,
        str(host.script),
        None,
        PATH_VALUE,
        label=DAILY_LABEL,
        args=("bulk",),
        working_directory=str(host.script.parent),
        log_paths=log_paths(paths, "daily"),
    )


def refuse_linked_worktree(host: Host) -> None:
    """InstallError when the script sits in a linked git worktree.

    A linked worktree's `--git-dir` differs from its `--git-common-dir`. A folder outside
    every repository (an exported copy), as git's own message says, may install; any other
    git failure, an answer short of two lines, or a git that cannot answer refuses.
    """
    folder = host.script.parent
    argv = ["git", "-C", str(folder), "rev-parse", *_DIR_QUESTIONS]
    try:
        done = host.run(argv, GIT_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise InstallError(
            f"could not ask git whether {folder} is a linked worktree "
            f"({type(error).__name__})"
        ) from None
    if done.returncode != 0 and store_config.outside_every_repository(done):
        return
    lines = done.stdout.splitlines()
    if done.returncode != 0 or len(lines) < len(_DIR_QUESTIONS):
        raise InstallError(
            f"git could not say whether {folder} is a linked worktree "
            f"(exit {done.returncode})"
        )
    git_dir, common_dir = ((folder / line).resolve() for line in lines[:2])
    if git_dir != common_dir:
        raise InstallError(
            f"{folder} is in a linked git worktree, which git can remove while the "
            "agent still runs from it; run install from a clone, not a linked git worktree"
        )


def _check_albums(host: Host, albums: Path | None, *, daily: bool) -> None:
    """Refuse a given folder that is missing, and a daily run with no folder at all."""
    if albums is not None and not albums.is_dir():
        raise InstallError("the albums folder does not exist")
    if daily and albums is None and ln_paths.read_albums_dir(host.home) is None:
        raise InstallError(
            "the daily bulk run needs an albums folder: give --albums DIR"
        )


def _load(host: Host, label: str, plist: bytes) -> None:
    """Write `plist` and load it as `label`, confirmed by launchd."""
    launchd_agent.install_agent(
        host.launchctl,
        label=label,
        plist_path=plist_path(host.home, label),
        plist=plist,
    )


def _unload(host: Host, label: str) -> None:
    """Unload `label` and remove its plist; an agent never installed is fine."""
    launchd_agent.uninstall_agent(
        host.launchctl, label=label, plist_path=plist_path(host.home, label)
    )


def absolute_albums(host: Host, albums: Path) -> Path:
    """`albums` as the agents will read it: `~` is the host's home, and relative is the cwd's.

    The daily agent runs from the script's folder, so a relative path kept as typed would
    walk the wrong folder (and a `~` would be the real home, not the host's).
    """
    if albums.parts[:1] == ("~",):
        albums = host.home.joinpath(*albums.parts[1:])
    return albums.resolve()


def install(host: Host, *, albums: Path | None, daily: bool) -> None:
    """Write the config, load the watch agent, and load or remove the daily agent."""
    refuse_linked_worktree(host)
    if albums is not None:
        albums = absolute_albums(host, albums)
    _check_albums(host, albums, daily=daily)
    if albums is not None:
        ln_paths.write_albums_dir(host.home, albums)
    paths = ln_paths.paths_for(host.home)
    store_config.make_private_folder(paths.root)
    store_config.make_private_folder(logs_dir(paths))
    _load(host, WATCH_LABEL, watch_plist(host, paths))
    if daily:
        _load(host, DAILY_LABEL, daily_plist(host, paths))
    elif plist_path(host.home, DAILY_LABEL).exists():
        _unload(host, DAILY_LABEL)


def uninstall(host: Host) -> None:
    """Unload the daily agent, then the watch agent; the cache, overrides and config stay."""
    for label in (DAILY_LABEL, WATCH_LABEL):
        _unload(host, label)
