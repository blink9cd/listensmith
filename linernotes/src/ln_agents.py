"""linernotes' two LaunchAgents: the watch loop, kept alive, and an optional daily bulk run.

`watch_plist` runs `linernotes.py watch`, which launchd starts at load and restarts whenever
it exits; `daily_plist` runs `linernotes.py bulk` every day at `DAILY_TIME`. Both log
into `<data_dir>/linernotes/logs`, which `install` makes because launchd does not, and both
name the interpreter and script of the checkout `install` runs from, in the one form the
store's `store_launcher.agent_program` chose for both after one `locate` (through
Listensmith Launcher when it is present and healthy, else directly). Both carry the store's
`store_agent_env` environment beside PATH.

`install` describes the wanted state: it refuses a script in a linked git worktree, through
the store's `store_config.refuse_linked_worktree` (git can remove such a checkout while the
agents still run from it, leaving them nothing to run), checks the albums folder, chooses
the program (a launcher present but not healthy is refused here), writes the albums folder to
`linernotes.toml` when one is given, loads the watch agent, and loads the daily agent with
`daily` or removes one left from an earlier install without it.
Each load is confirmed by `launchd_agent.install_agent`'s read-back. `uninstall` removes
the daily agent first, then the watch agent, and keeps the cache, the overrides and the
config.

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

import ln_libs  # noqa: F401 - puts the store and the shared libraries on sys.path
import ln_paths
from ln_host import Host
from ln_types import Paths

import launchd_agent
import os_schedule_gen
import store_agent_env
import store_config
import store_launcher

WATCH_LABEL: Final = "local.listensmith.linernotes.watch"
DAILY_LABEL: Final = "local.listensmith.linernotes.daily"
#: The app this agent belongs to: System Settings' Login Items lists the agent under its
#: row (toolkit item 314). Restated from that app's layout.json, which a test pins.
APP_BUNDLE_ID: Final = "local.listensmith.monitor"
#: When the daily bulk runs, 24-hour local time.
DAILY_TIME: Final = "05:30"
#: Each agent's whole PATH: launchd's own is minimal, and linernotes needs nothing more.
PATH_VALUE: Final = "/usr/bin:/bin"
#: The log folder's name inside linernotes' data folder.
LOGS_NAME: Final = "logs"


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


def watch_plist(
    host: Host, paths: Paths, program: store_launcher.AgentProgram
) -> bytes:
    """The watch agent's plist: `linernotes.py watch` as `program`, kept alive."""
    return launchd_agent.build_keepalive_plist(
        label=WATCH_LABEL,
        program_arguments=program.arguments("watch"),
        working_directory=host.script.parent.as_posix(),
        log_paths=log_paths(paths, "watch"),
        path_value=PATH_VALUE,
        environment=store_agent_env.agent_environment(host.home, host.fstab),
        apps=(APP_BUNDLE_ID,),
    )


def daily_plist(
    host: Host, paths: Paths, program: store_launcher.AgentProgram
) -> bytes:
    """The daily agent's plist: `linernotes.py bulk` as `program` at `DAILY_TIME`."""
    schedule = os_schedule_gen.parse_daily_time(DAILY_TIME)
    assert schedule is not None  # a constant above, pinned by a test
    # The whole vector rides in `args` with no `script`: the working directory is given,
    # so the plist is the same bytes in the direct form and right in the launcher form.
    first, *rest = program.arguments("bulk")
    return os_schedule_gen.build_launchd_plist(
        schedule,
        first,
        None,
        None,
        PATH_VALUE,
        label=DAILY_LABEL,
        args=tuple(rest),
        working_directory=host.script.parent.as_posix(),
        log_paths=log_paths(paths, "daily"),
        environment=store_agent_env.agent_environment(host.home, host.fstab),
        apps=(APP_BUNDLE_ID,),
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
    store_config.refuse_linked_worktree(host.script, host.run, InstallError)
    if albums is not None:
        albums = absolute_albums(host, albums)
    _check_albums(host, albums, daily=daily)
    program = store_launcher.agent_program(
        host.python, host.script, host.run, InstallError
    )
    if albums is not None:
        ln_paths.write_albums_dir(host.home, albums)
    paths = ln_paths.paths_for(host.home)
    store_config.make_private_folder(paths.root)
    store_config.make_private_folder(logs_dir(paths))
    _load(host, WATCH_LABEL, watch_plist(host, paths, program))
    if daily:
        _load(host, DAILY_LABEL, daily_plist(host, paths, program))
    elif plist_path(host.home, DAILY_LABEL).exists():
        _unload(host, DAILY_LABEL)


def uninstall(host: Host) -> None:
    """Unload the daily agent, then the watch agent; the cache, overrides and config stay."""
    for label in (DAILY_LABEL, WATCH_LABEL):
        _unload(host, label)
