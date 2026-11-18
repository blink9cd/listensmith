"""`install` and `uninstall`: the Monitor's login agent, its settings, and the bundle it runs.

`install` refuses an entry script in a linked git worktree: such a checkout is often
removed once its work is done, and an agent should run from the repository's main
checkout, which stays. It refuses an absent signing setting with how to write it, and
refuses when a file the settings must name is missing: the interpreter this command
runs under (an absolute path, kept as given, never resolved, since resolving a virtual
environment's interpreter link would lose the environment), and the dispatcher beside
this tool's folder. The scrobbler's script is the one `--scrobbler` names, refused when
it is not a file, and never one searched for above this tool, since a search above the
clone could take a same-named script planted outside it. With none named, install goes
on with no scrobbler and says so in one line: listens can come from any client, and the
settings then name none, so the app shows no Scrobbler row.

It then removes the work folders an install no longer running left, and builds, signs,
and verifies the bundle in a staging folder inside the data folder, so a failed build
leaves the running app, and its settings, untouched. Only then does it touch the
running app: an agent launchd answers about unexpectedly is refused before anything is
replaced, a loaded agent is stopped with its plist kept, the bundle is swapped in (the
new one and the old one exchanged in one atomic step), the staging folder, now holding
the old one, is deleted, a failure to delete it being a warning since the new app is in
place, and only then is `settings.json` written, mode 0600 and atomically. So a failed
swap leaves the old app with the settings it was installed with, never ones written
for the new app. The agent is then loaded through `launchd_agent`, whose read-back
confirms launchd loaded it. A failure after the old agent was stopped says so, since
the Monitor then stays stopped until the next login or a re-run of install
(`STOPPED_NOTE`).

Last, it polls `launchctl print` until the app's process is running, waiting
`RUNNING_WAITS_S` in turn (the last repeating) inside `RUNNING_DEADLINE_S`; an app never
seen running is exit 1, "loaded; not confirmed running", naming its last exit when the
print gives one, and its error log.

The agent runs the app at load and at every login, and restarts it only after a crash or
a failed exit (`RESTART_AFTER_FAILURE`): Quit exits 0, so the app stays quit until the
next login. It runs as an Interactive process, since a menu a
person clicks must not get launchd's background throttling.

`uninstall` unloads the agent and removes its plist; the app and its settings stay.

The linked-worktree check, the swap, and the private folders are signed_app's
(`app_install`); this module holds the order of steps and the Monitor's own messages.

Entry point assumptions: imported by the Monitor's modules, with `src/`, signed_app's
``src/``, and the shared libraries on `sys.path`.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import atomic_write
import launchd_agent
import mon_bundle
import mon_layout
import mon_status
import store_config
from app_install import (
    make_private,
    refuse_linked_worktree,
    swap_in,
    sweep_stale_work,
)
from mon_bundle import BuildFailed, Refused
from mon_host import Host
from mon_layout import Layout, MonPaths

__all__ = [
    "PATH_VALUE",
    "RUNNING_DEADLINE_S",
    "RUNNING_WAITS_S",
    "SETTINGS_MODE",
    "STOPPED_NOTE",
    "agent_plist",
    "install",
    "swap_in",
    "uninstall",
]

#: The agent's whole PATH: launchd's own is minimal, and the app runs every command it
#: needs by the absolute interpreter path its settings name.
PATH_VALUE: Final = "/usr/bin:/bin"
#: The settings file's mode: the user's alone, since it names paths under the home.
SETTINGS_MODE: Final = 0o600
#: The dispatcher's file name, in the folder above this tool's.
_DISPATCHER: Final = "listensmith.py"
#: What a failure after the old agent was stopped adds to its ERROR line.
STOPPED_NOTE: Final = (
    "the Monitor is stopped until the next login or a re-run of install"
)
#: How long install waits for the loaded app's process to be running.
RUNNING_DEADLINE_S: Final = 10.0
#: The waits between reads of launchctl print; the last repeats until the deadline.
RUNNING_WAITS_S: Final = (0.25, 0.5, 1.0, 2.0)


@dataclass(frozen=True)
class _Named:
    """The files the settings name, each checked to exist; no scrobbler is None."""

    python: Path
    listensmith: Path
    scrobbler: Path | None


def agent_plist(layout: Layout, paths: MonPaths) -> bytes:
    """The agent's plist: the installed app at load, restarted only after a failure."""
    executable = mon_bundle.bundle_executable(paths.app_bundle, layout)
    return launchd_agent.build_keepalive_plist(
        label=layout.launchd_label,
        program_arguments=[str(executable)],
        working_directory=str(paths.data_dir),
        log_paths=(str(paths.out_log), str(paths.err_log)),
        path_value=PATH_VALUE,
        keep_alive=launchd_agent.RESTART_AFTER_FAILURE,
        process_type=launchd_agent.PROCESS_TYPE_INTERACTIVE,
    )


def _scrobbler_file(named: Path | None) -> Path | None:
    """`named`, made absolute, once it is a file; None when nothing is named."""
    if named is None:
        return None
    if not named.is_file():
        raise Refused(f"--scrobbler {named} is not a file")
    return named.absolute()


def _named_files(host: Host, python: str, scrobbler: Path | None) -> _Named:
    """The interpreter and the scripts the settings name; Refused when one is missing."""
    interpreter = Path(python)
    if not interpreter.is_absolute() or not interpreter.is_file():
        raise Refused(
            f"the interpreter this command runs under ({python or 'unnamed'}) is not an "
            "absolute path to a file; run install with a named interpreter"
        )
    dispatcher = host.script.parent.parent / _DISPATCHER
    if not dispatcher.is_file():
        raise Refused(f"no {_DISPATCHER} beside this tool's folder, at {dispatcher}")
    return _Named(interpreter, dispatcher, _scrobbler_file(scrobbler))


def _stage_bundle(host: Host, layout: Layout, paths: MonPaths, identity: str) -> Path:
    """Build, sign, and verify a new bundle in a fresh staging folder; return the bundle.

    The staging folder is named by this process's id, so a folder of that name is one an
    earlier run of this command left, and is replaced. A failure removes it.
    """
    staging = paths.data_dir / f".staging-{host.pid}"
    if staging.exists():
        shutil.rmtree(staging)
    make_private(staging)
    try:
        return mon_bundle.build_bundle(host, layout, staging, identity)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def _write_settings(host: Host, paths: MonPaths, named: _Named) -> None:
    """Write settings.json, mode 0600, in one step no reader sees half of.

    The relay's port is the one its own config names (`store_config.relay_port`, the
    reader the store shares), else the contract's default, so a relay moved off the
    default is still the one the app reads.
    """
    document = mon_layout.settings_document(
        python=named.python,
        listensmith=named.listensmith,
        scrobbler=named.scrobbler,
        relay_port=store_config.relay_port(host.home),
    )
    data = (json.dumps(document, indent=2) + "\n").encode("utf-8")
    paths.settings_file.parent.mkdir(parents=True, exist_ok=True)
    atomic_write.replace_bytes(paths.settings_file, data, mode=SETTINGS_MODE)


def _swap(host: Host, paths: MonPaths, staged: Path) -> None:
    """Swap the staged bundle in, in one step, then remove the staging folder.

    After an upgrade the staging folder holds the old bundle, so removing it removes
    that too; a failure to remove it is a warning, since the new app is in place.
    """
    try:
        swap_in(staged, paths.app_bundle)
    except OSError as error:
        raise BuildFailed(
            f"could not swap the new app into {paths.app_bundle} "
            f"({type(error).__name__})"
        ) from None
    try:
        shutil.rmtree(staged.parent)
    except OSError as error:
        print(
            f"WARNING: the new app is in place, but could not remove the old app in "
            f"the staging folder {staged.parent} ({type(error).__name__}); remove it "
            "by hand",
            file=host.err,
        )


def _stop_old_agent(host: Host, layout: Layout) -> bool:
    """Stop a loaded agent, keeping its plist; refuse an agent launchd answers oddly about.

    Returns whether an agent was stopped.

    An unexpected answer is refused here, before the swap, because the swap deletes the
    old app and nothing after it can undo that.
    """
    label = layout.launchd_label
    state = launchd_agent.agent_state(host.launchctl, label)
    if state is launchd_agent.AgentState.UNKNOWN:
        raise launchd_agent.LaunchdError(
            f"{label}: launchctl gave an unexpected answer, so the running app was "
            "left untouched"
        )
    if state is not launchd_agent.AgentState.LOADED:
        return False
    launchd_agent.stop_agent(host.launchctl, label=label)
    return True


def _noted(message: str, stopped: bool) -> str:
    """`message`, with `STOPPED_NOTE` when an old agent was stopped before it."""
    return f"{message}; {STOPPED_NOTE}" if stopped else message


def _replace_agent(
    host: Host, layout: Layout, paths: MonPaths, staged: Path, named: _Named
) -> None:
    """Stop the old agent, swap the bundle in, write the settings, and load the agent.

    The settings are written only once the new app is in place, so an old app is never
    left reading settings written for the new one.
    """
    # Made first: a refused folder (a planted symlink) must stop install before the old
    # agent is stopped or its app swapped out.
    make_private(paths.logs_dir)
    stopped = _stop_old_agent(host, layout)
    try:
        _swap(host, paths, staged)
        _write_settings(host, paths, named)
        launchd_agent.install_agent(
            host.launchctl,
            label=layout.launchd_label,
            plist_path=paths.launch_agent_plist,
            plist=agent_plist(layout, paths),
        )
    except BuildFailed as error:
        raise BuildFailed(_noted(str(error), stopped)) from None
    except OSError as error:
        message = f"install failed: {type(error).__name__}: {error}"
        raise BuildFailed(_noted(message, stopped)) from None
    except launchd_agent.LaunchdError as error:
        raise launchd_agent.LaunchdError(_noted(str(error), stopped)) from error


def _install_bundle(
    host: Host, layout: Layout, paths: MonPaths, identity: str, named: _Named
) -> None:
    """Stage the new bundle and put it in place under a loaded agent.

    A file-system failure anywhere here (a folder that cannot be made, a plist that cannot
    be written) is BuildFailed, one line naming its type, never a traceback.
    """
    try:
        make_private(paths.data_dir)
        sweep_stale_work(paths.data_dir, host.pid, host.err)
        staged = _stage_bundle(host, layout, paths, identity)
        try:
            _replace_agent(host, layout, paths, staged, named)
        finally:
            # Gone already once the swap succeeds; left when a step before it failed
            # (launchd, the swap itself) or its removal after the swap did.
            shutil.rmtree(staged.parent, ignore_errors=True)
    except OSError as error:
        raise BuildFailed(f"install failed: {type(error).__name__}: {error}") from None


def _read_process(host: Host, label: str) -> launchd_agent.PrintFields:
    """The agent's process fields from one launchctl print; all None unless loaded."""
    reading = launchd_agent.print_service(host.launchctl, label)
    return launchd_agent.print_fields(reading.stdout)


def confirm_running(host: Host, label: str) -> launchd_agent.PrintFields:
    """Poll until the agent's process is running, or the deadline; return the last read.

    The waits escalate through `RUNNING_WAITS_S`, never one fixed sleep, so a fast start
    is seen at once and a slow one still inside `RUNNING_DEADLINE_S`.
    """
    deadline = host.clock() + RUNNING_DEADLINE_S
    attempt = 0
    while (fields := _read_process(host, label)).state != mon_status.RUNNING:
        remaining = deadline - host.clock()
        if remaining <= 0:
            return fields
        wait = RUNNING_WAITS_S[min(attempt, len(RUNNING_WAITS_S) - 1)]
        host.sleep(min(wait, remaining))
        attempt += 1
    return fields


def install(
    host: Host, layout: Layout, *, python: str, scrobbler: Path | None = None
) -> int:
    """Install the app, its settings, and its agent under `python`; 0 once the app runs.

    `scrobbler` is the scrobbler's script `--scrobbler` names; None installs without one.
    """
    refuse_linked_worktree(host)
    identity = mon_bundle.read_identity(host, layout)
    named = _named_files(host, python, scrobbler)
    if named.scrobbler is None:
        print(
            "no scrobbler: --scrobbler named none, so the Monitor shows no Scrobbler "
            "row; pass --scrobbler with the scrobbler's scrobbler.py if you run it",
            file=host.out,
        )
    paths = layout.paths(host.home)
    _install_bundle(host, layout, paths, identity, named)
    fields = confirm_running(host, layout.launchd_label)
    if fields.state != mon_status.RUNNING:
        _, problem = mon_status.process_judgment(fields)
        detail = f" ({problem})" if problem is not None else ""
        print(
            f"ERROR: {layout.launchd_label} loaded; not confirmed running within "
            f"{RUNNING_DEADLINE_S:g} s{detail}; read {paths.err_log}",
            file=host.err,
        )
        return 1
    print(
        f"installed {paths.app_bundle} and loaded it under launchd: it runs now and at "
        "each login. Quit keeps it closed until the next login.",
        file=host.out,
    )
    return 0


def uninstall(host: Host, layout: Layout) -> None:
    """Unload the agent and remove its plist; keep the app and its settings."""
    paths = layout.paths(host.home)
    launchd_agent.uninstall_agent(
        host.launchctl, label=layout.launchd_label, plist_path=paths.launch_agent_plist
    )
    print(
        f"uninstalled the agent; kept the app and its settings in {paths.data_dir}",
        file=host.out,
    )
