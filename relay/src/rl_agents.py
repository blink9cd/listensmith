"""The relay's LaunchAgent: `relay.py serve`, kept alive, installed and removed.

`plist_bytes` runs `relay.py serve` from the checkout `install` runs from, under
Listensmith Relay.app's executable (`rl_app`), a signed copy of the interpreter, with the
installing environment's site-packages as its PYTHONPATH, and beside it the store's
`store_agent_env` environment; launchd starts it at load and
restarts it whenever it exits. Its output goes to `<data_dir>/relay/logs`, beside the
app, in the store's data folder, which `install` makes because launchd does not.

`install` refuses a script in a linked git worktree (often removed with its branch, which
would leave the agent running nothing), works out the music roots (the ones given, else
linernotes' albums folder) and the `.local` name (the one given, else the Mac's
`LocalHostName` from `scutil`, lower-cased, with `.local`), keeps the port and idle
window of a config already there, refuses unless the store's token reads (the store
installs first), builds and swaps in the app (`rl_app.install_app`), so a failed build
writes no config and loads nothing, writes the config, and loads the agent, confirmed by
`launchd_agent.install_agent`'s read-back. `uninstall` unloads the agent and removes the
app, keeping the config. Every git and scutil call goes through `Host.run`, bounded.

The linked-worktree rule is the store's `store_config.refuse_linked_worktree`, which every
role's install runs.

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import rl_libs  # noqa: F401 - puts the store, linernotes and the libraries on sys.path
import ln_paths
import rl_app
import rl_config
import rl_credits
from rl_app import InstallError
from rl_host import Host

import contract
import launchd_agent
import os_schedule_gen
import store_agent_env
import store_config
import store_token

LABEL: Final = "local.listensmith.relay"
#: The agent's whole PATH, the one the app is confirmed under.
PATH_VALUE: Final = rl_app.AGENT_PATH
#: The log folder inside the relay's folder.
LOGS_NAME: Final = "logs"
#: The bound on one scutil call; git's is the store's `store_config.GIT_TIMEOUT_S`.
RUN_TIMEOUT_S: Final = 5.0
#: The question that names the Mac on the local network, and the suffix mDNS adds.
SCUTIL_ARGV: Final = ("/usr/sbin/scutil", "--get", "LocalHostName")
LOCAL_SUFFIX: Final = ".local"
_NO_ROOT: Final = (
    "no music root: give --music-root DIR, or set linernotes' albums folder with "
    f"`{contract.DISPATCHER_COMMAND} linernotes install --albums DIR`"
)


def plist_path(home: Path) -> Path:
    """Where the agent's plist lives under `home`."""
    return os_schedule_gen.launchd_plist_path(home, LABEL)


def logs_dir(home: Path) -> Path:
    """Where the agent's output goes: the relay's folder in the store's data folder."""
    return rl_app.relay_dir(home) / LOGS_NAME


def plist_bytes(host: Host) -> bytes:
    """The agent's plist: the app running `relay.py serve`, kept alive, logging into `logs_dir`."""
    logs = logs_dir(host.home)
    executable = rl_app.app_executable(host.home)
    return launchd_agent.build_keepalive_plist(
        label=LABEL,
        program_arguments=[str(executable), str(host.script), "serve"],
        working_directory=str(host.script.parent),
        log_paths=(str(logs / "relay.out.log"), str(logs / "relay.err.log")),
        path_value=PATH_VALUE,
        environment={
            **rl_app.agent_environment(host.interpreter),
            **store_agent_env.agent_environment(host.home, host.fstab),
        },
        # The live page and the Monitor wait on it; a Background job is throttled under
        # load until it misses them.
        process_type=launchd_agent.PROCESS_TYPE_STANDARD,
        apps=(rl_app.APP.bundle_id,),
    )


def absolute_root(host: Host, root: Path) -> Path:  # pragma: only-on posix
    """`root` as the agent will read it: `~` is the host's home, and relative is the cwd's.

    The agent runs from the script's folder, so a relative path kept as typed would name
    the wrong folder (and a `~` would be the real home, not the host's).
    """
    if root.parts[:1] == ("~",):
        root = host.home.joinpath(*root.parts[1:])
    return root.resolve()


def music_roots(
    host: Host, roots: Sequence[Path]
) -> tuple[Path, ...]:  # pragma: only-on posix
    """The roots given, else linernotes' albums folder; each must be a folder."""
    if not roots:
        albums = ln_paths.read_albums_dir(host.home)
        if albums is None:
            raise InstallError(_NO_ROOT)
        roots = (albums,)
    chosen = tuple(absolute_root(host, root) for root in roots)
    for root in chosen:
        if not root.is_dir():
            raise InstallError(f"a music root is not a folder: {root}")
    return chosen


def scrobbler_file(
    host: Host, named: Path | None
) -> Path | None:  # pragma: only-on posix
    """`named`, made absolute, once it is a file; None when nothing is named."""
    if named is None:
        return None
    chosen = absolute_root(host, named)
    if not chosen.is_file():
        raise InstallError(f"--scrobbler is not a file: {chosen}")
    return chosen


def mac_local_name(host: Host) -> str:  # pragma: only-on posix
    """The Mac's `LocalHostName`, lower-cased, with `.local`: the name a tablet reaches."""
    hint = "give --local-name NAME"
    try:
        done = host.run(list(SCUTIL_ARGV), RUN_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise InstallError(
            f"could not ask scutil for the Mac's LocalHostName "
            f"({type(error).__name__}); {hint}"
        ) from None
    name = done.stdout.strip()
    if done.returncode != 0 or not name:
        raise InstallError(
            f"scutil did not say the Mac's LocalHostName (exit {done.returncode}); {hint}"
        )
    return name.lower() + LOCAL_SUFFIX


def kept_settings(
    home: Path,
) -> tuple[int, int, str, tuple[str, ...]]:  # pragma: only-on posix
    """The settings a reinstall keeps from the config in `home`, else the defaults.

    The port, idle window, bind, and credit-line patterns. So a reinstall (new roots, say)
    keeps a hand-set port and the credit-line patterns written by hand, and keeps a relay
    bound to this Mac bound there: `status` tells a reader to install again, which must not
    open the relay to the network. A config that cannot be read is refused rather than
    replaced: it says what is wrong with it.
    """
    document = rl_config.read_document(rl_config.config_path(home))
    if document is None:
        return (
            contract.load_defaults().relay_port,
            rl_config.DEFAULT_IDLE_AFTER_S,
            rl_config.EVERY_INTERFACE,
            rl_credits.DEFAULT_PATTERNS,
        )
    config = rl_config.parse_document(document)
    return (
        config.port,
        config.idle_after_s,
        config.bind,
        config.hide_lyric_lines,
    )


def require_store_token(host: Host) -> None:
    """Refuse unless the store's token reads: the relay installs after the store.

    Without it the agent would load and then refuse every write, so the order is caught
    here, before anything is written or loaded.
    """
    try:
        store_token.read_token(store_token.token_path(host.home), uid=host.uid)
    except store_token.TokenError as error:
        raise InstallError(
            f"the token the store makes is unreadable ({type(error).__name__}); "
            f"run `{contract.DISPATCHER_COMMAND} store install` first"
        ) from None


def _finish_install(
    host: Host, config: rl_config.RelayConfig
) -> None:  # pragma: only-on posix
    """Build the macOS app bundle, write config and logs, load the agent, and retire any legacy copy."""
    rl_app.install_app(host)
    rl_config.write_config(host.home, config, host.run)
    store_config.make_private_folder(logs_dir(host.home).parent)
    store_config.make_private_folder(logs_dir(host.home))
    launchd_agent.install_agent(
        host.launchctl,
        label=LABEL,
        plist_path=plist_path(host.home),
        plist=plist_bytes(host),
    )
    rl_app.retire_legacy(host)


def install(
    host: Host,
    *,
    roots: Sequence[Path],
    local_name: str | None,
    bind: str | None = None,
    scrobbler: Path | None = None,
) -> None:
    """Build the app, write the config, make the log folder, and load the agent, confirmed.

    `bind` None keeps the bind an earlier install recorded (every interface on a first
    install); "" is every interface. `scrobbler` None omits it from the config (`install`
    never searches upward for one).
    """
    store_config.refuse_linked_worktree(host.script, host.run, InstallError)
    chosen = music_roots(host, roots)
    chosen_scrobbler = scrobbler_file(host, scrobbler)
    name = mac_local_name(host) if local_name is None else local_name.lower()
    port, idle_after_s, kept_bind, hide = kept_settings(host.home)
    chosen_bind = kept_bind if bind is None else bind
    config = rl_config.RelayConfig(
        port,
        chosen,
        name,
        idle_after_s,
        chosen_bind,
        hide_lyric_lines=hide,
        scrobbler=chosen_scrobbler,
    )
    require_store_token(host)
    _finish_install(host, config)  # pragma: only-on posix


def uninstall(host: Host) -> bool:  # pragma: only-on posix
    """Unload the agent, remove its plist, remove the app, and retire any legacy copy.

    Whether there was an app at `rl_app.app_path`. The config stays.
    """
    launchd_agent.uninstall_agent(
        host.launchctl, label=LABEL, plist_path=plist_path(host.home)
    )
    removed = rl_app.remove_app(host.home)
    rl_app.retire_legacy(host)
    return removed
