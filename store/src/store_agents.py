"""The store's two LaunchAgents: the server, kept alive, and the daily export.

`server_plist` runs `store.py serve`, which launchd starts at load and restarts whenever
it exits; `export_plist` runs `store.py export --if-due` daily at the config's
`export_time` and at load, so a day the Mac slept through is caught up at the next login.
Both log into `<state>/logs`, which `install` makes because launchd does not, and both
name the interpreter and script of the checkout `install` runs from.

`install` refuses a script in a linked git worktree: such a checkout is deleted once its
task lands, and the agents would then run nothing. It loads the server first and the
export second, each confirmed by `launchd_agent.install_agent`'s read-back. `uninstall`
removes the export first, and leaves the data, the config and the token.

Entry point assumptions: imported by the store's modules, with `src/` on `sys.path`.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Final

import store_libs  # noqa: F401 - puts launchd_agent and os_schedule_gen on sys.path
import launchd_agent
import os_schedule_gen
import store_config
from store_config import ConfigError, StoreConfig
from store_host import Host

SERVER_LABEL: Final = "local.listensmith.store"
EXPORT_LABEL: Final = "local.listensmith.export.daily"
#: Each agent's whole PATH: launchd's own is minimal, and the store needs only git.
PATH_VALUE: Final = "/usr/bin:/bin"
#: The log folder's name inside the state folder.
LOGS_NAME: Final = "logs"
#: The bound on one git call.
GIT_TIMEOUT_S: Final = 5.0
#: What `rev-parse` is asked, one answer line each, in this order.
_DIR_QUESTIONS: Final = ("--git-dir", "--git-common-dir")


class InstallError(Exception):
    """The agents cannot be installed from this checkout."""


def logs_dir(config: StoreConfig) -> Path:
    """Where both agents' output goes."""
    return store_config.state_dir(config) / LOGS_NAME


def log_paths(config: StoreConfig, name: str) -> tuple[str, str]:
    """`name`'s stdout and stderr log files."""
    logs = logs_dir(config)
    return str(logs / f"{name}.out.log"), str(logs / f"{name}.err.log")


def plist_path(home: Path, label: str) -> Path:
    """Where `label`'s plist lives under `home`."""
    return os_schedule_gen.launchd_plist_path(home, label)


def server_plist(host: Host, config: StoreConfig) -> bytes:
    """The server agent's plist: `store.py serve`, kept alive."""
    return launchd_agent.build_keepalive_plist(
        label=SERVER_LABEL,
        program_arguments=[host.python, str(host.store_script), "serve"],
        working_directory=str(host.store_script.parent),
        log_paths=log_paths(config, "server"),
        path_value=PATH_VALUE,
    )


def export_plist(host: Host, config: StoreConfig) -> bytes:
    """The export agent's plist: `store.py export --if-due`, daily and at load."""
    schedule = os_schedule_gen.parse_daily_time(config.export_time)
    if schedule is None:
        raise ConfigError(f"export_time {config.export_time!r} must be HH:MM, 24-hour")
    return os_schedule_gen.build_launchd_plist(
        schedule,
        host.python,
        str(host.store_script),
        store_config.state_dir(config),
        PATH_VALUE,
        label=EXPORT_LABEL,
        args=("export", "--if-due"),
        run_at_load=True,
        working_directory=str(host.store_script.parent),
        log_paths=log_paths(config, "export"),
    )


def refuse_linked_worktree(host: Host) -> None:
    """InstallError when the store script sits in a linked git worktree.

    A linked worktree's `--git-dir` differs from its `--git-common-dir`. A folder outside
    every repository (an exported copy), as git's own message says, may install; any
    other git failure, an answer short of two lines, or a git that cannot answer refuses.
    """
    folder = host.store_script.parent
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


def install(host: Host, config: StoreConfig) -> None:
    """Load the server agent, then the export agent, each confirmed by launchd."""
    refuse_linked_worktree(host)
    store_config.prepare_state_dir(config)
    store_config.make_private_folder(logs_dir(config))
    agents = (
        (SERVER_LABEL, server_plist(host, config)),
        (EXPORT_LABEL, export_plist(host, config)),
    )
    for label, plist in agents:
        launchd_agent.install_agent(
            host.launchctl,
            label=label,
            plist_path=plist_path(host.home, label),
            plist=plist,
        )


def uninstall(host: Host) -> None:
    """Unload the export agent, then the server agent, removing each plist."""
    for label in (EXPORT_LABEL, SERVER_LABEL):
        launchd_agent.uninstall_agent(
            host.launchctl, label=label, plist_path=plist_path(host.home, label)
        )
