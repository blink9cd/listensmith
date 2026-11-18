"""The store's two LaunchAgents: the server, kept alive, and the daily export.

`server_plist` runs `store.py serve`, which launchd starts at load and restarts whenever
it exits; `export_plist` runs `store.py export --if-due` daily at the config's
`export_time` and at load, so a day the Mac slept through is caught up at the next login.
Both log into `<state>/logs`, which `install` makes because launchd does not, and both
name the interpreter and script of the checkout `install` runs from.

`install` loads the server first and the export second, each confirmed by
`launchd_agent.install_agent`'s read-back. A caller must first check the config (so
`export_time` reads as a schedule) and refuse a script in a linked git worktree, through
`store_config.refuse_linked_worktree`, before writing anything; neither is asked again
here. `uninstall`
removes the export first, and leaves the data, the config and the token.

Entry point assumptions: imported by the store's modules, with `src/` on `sys.path`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

import store_libs  # noqa: F401 - puts launchd_agent and os_schedule_gen on sys.path
import launchd_agent
import os_schedule_gen
import store_config
from store_config import StoreConfig
from store_host import Host

SERVER_LABEL: Final = "local.listensmith.store"
EXPORT_LABEL: Final = "local.listensmith.export.daily"
#: Each agent's whole PATH: launchd's own is minimal, and the store needs only git.
PATH_VALUE: Final = "/usr/bin:/bin"
#: The log folder's name inside the state folder.
LOGS_NAME: Final = "logs"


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
        program_arguments=[host.python, str(host.script), "serve"],
        working_directory=str(host.script.parent),
        log_paths=log_paths(config, "server"),
        path_value=PATH_VALUE,
        # The scrobbler, the relay and the Monitor wait on its answers; a Background job
        # is throttled under load until it misses them.
        process_type=launchd_agent.PROCESS_TYPE_STANDARD,
    )


def export_plist(host: Host, config: StoreConfig) -> bytes:
    """The export agent's plist: `store.py export --if-due`, daily and at load."""
    schedule = os_schedule_gen.parse_daily_time(config.export_time)
    # Unreachable: callers run check_config first, which refuses such a time.
    if schedule is None:  # pragma: no cover - unreachable, see above
        raise AssertionError("export_time reads no schedule")
    return os_schedule_gen.build_launchd_plist(
        schedule,
        host.python,
        str(host.script),
        store_config.state_dir(config),
        PATH_VALUE,
        label=EXPORT_LABEL,
        args=("export", "--if-due"),
        run_at_load=True,
        working_directory=str(host.script.parent),
        log_paths=log_paths(config, "export"),
    )


def install(host: Host, config: StoreConfig) -> None:
    """Load the server agent, then the export agent, each confirmed by launchd.

    The caller has checked `config` and refused a linked worktree (the module's note).
    """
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
