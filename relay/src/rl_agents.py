"""The relay's LaunchAgent: `relay.py serve`, kept alive, installed and removed.

`plist_bytes` runs `relay.py serve` under the interpreter and from the checkout `install`
runs from; launchd starts it at load and restarts it whenever it exits. Its output goes
to `<data_dir>/relay/logs`, beside linernotes' folder in the store's data folder, which
`install` makes because launchd does not.

`install` refuses a script in a linked git worktree (often removed with its branch, which
would leave the agent running nothing), works out the music roots (the ones given, else
linernotes' albums folder) and the `.local` name (the one given, else the Mac's
`LocalHostName` from `scutil`, lower-cased, with `.local`), keeps the port and idle
window of a config already there, refuses unless the store's token reads (the store
installs first), writes the config, and loads the agent, confirmed by
`launchd_agent.install_agent`'s read-back. `uninstall` unloads the agent and keeps the
config. Every git and scutil call goes through `Host.run`, bounded.

The linked-worktree rule is a copy of linernotes' `ln_agents.refuse_linked_worktree`:
change the two together.

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import rl_libs  # noqa: F401 - puts the store, linernotes and the libraries on sys.path
import ln_paths
import rl_config
from rl_host import Host

import contract
import launchd_agent
import os_schedule_gen
import store_config
import store_token

LABEL: Final = "local.listensmith.relay"
#: The agent's whole PATH: launchd's own is minimal, and the relay needs nothing more.
PATH_VALUE: Final = "/usr/bin:/bin"
#: The relay's folder inside the store's data folder, and its log folder inside that.
RELAY_NAME: Final = "relay"
LOGS_NAME: Final = "logs"
#: The bound on one git or scutil call.
RUN_TIMEOUT_S: Final = 5.0
#: What `rev-parse` is asked, one answer line each, in this order.
_DIR_QUESTIONS: Final = ("--git-dir", "--git-common-dir")
#: The question that names the Mac on the local network, and the suffix mDNS adds.
SCUTIL_ARGV: Final = ("/usr/sbin/scutil", "--get", "LocalHostName")
LOCAL_SUFFIX: Final = ".local"
_NO_ROOT: Final = (
    "no music root: give --music-root DIR, or set linernotes' albums folder with "
    f"`{contract.DISPATCHER_COMMAND} linernotes install --albums DIR`"
)


class InstallError(Exception):
    """The agent cannot be installed as asked from this checkout."""


def plist_path(home: Path) -> Path:
    """Where the agent's plist lives under `home`."""
    return os_schedule_gen.launchd_plist_path(home, LABEL)


def logs_dir(home: Path) -> Path:
    """Where the agent's output goes: the relay's folder in the store's data folder."""
    return ln_paths.store_data_dir(home) / RELAY_NAME / LOGS_NAME


def plist_bytes(host: Host) -> bytes:
    """The agent's plist: `relay.py serve`, kept alive, logging into `logs_dir`."""
    logs = logs_dir(host.home)
    return launchd_agent.build_keepalive_plist(
        label=LABEL,
        program_arguments=[host.python, str(host.script), "serve"],
        working_directory=str(host.script.parent),
        log_paths=(str(logs / "relay.out.log"), str(logs / "relay.err.log")),
        path_value=PATH_VALUE,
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
        done = host.run(argv, RUN_TIMEOUT_S)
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


def absolute_root(host: Host, root: Path) -> Path:
    """`root` as the agent will read it: `~` is the host's home, and relative is the cwd's.

    The agent runs from the script's folder, so a relative path kept as typed would name
    the wrong folder (and a `~` would be the real home, not the host's).
    """
    if root.parts[:1] == ("~",):
        root = host.home.joinpath(*root.parts[1:])
    return root.resolve()


def music_roots(host: Host, roots: Sequence[Path]) -> tuple[Path, ...]:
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


def mac_local_name(host: Host) -> str:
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


def kept_settings(home: Path) -> tuple[int, int]:
    """The port and idle window of the config already in `home`, else the defaults.

    So a reinstall (new roots, say) keeps a hand-set port. A config that cannot be read
    is refused rather than replaced: it says what is wrong with it.
    """
    document = rl_config.read_document(rl_config.config_path(home))
    if document is None:
        return contract.load_defaults().relay_port, rl_config.DEFAULT_IDLE_AFTER_S
    config = rl_config.parse_document(document)
    return config.port, config.idle_after_s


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


def install(host: Host, *, roots: Sequence[Path], local_name: str | None) -> None:
    """Write the config, make the log folder, and load the agent, confirmed."""
    refuse_linked_worktree(host)
    chosen = music_roots(host, roots)
    name = mac_local_name(host) if local_name is None else local_name.lower()
    port, idle_after_s = kept_settings(host.home)
    config = rl_config.RelayConfig(port, chosen, name, idle_after_s)
    require_store_token(host)
    rl_config.write_config(host.home, config, host.run)
    store_config.make_private_folder(logs_dir(host.home).parent)
    store_config.make_private_folder(logs_dir(host.home))
    launchd_agent.install_agent(
        host.launchctl,
        label=LABEL,
        plist_path=plist_path(host.home),
        plist=plist_bytes(host),
    )


def uninstall(host: Host) -> None:
    """Unload the agent and remove its plist; the config stays."""
    launchd_agent.uninstall_agent(
        host.launchctl, label=LABEL, plist_path=plist_path(host.home)
    )
