"""The store's config file, `~/.config/listensmith/store.toml`, and the folders it names.

Four keys, each optional: `data_dir` (the database and the state folder), the
`export_destination` (no default), the endpoint's `port` and the daily
`export_time`. A missing file is the defaults. Every value is checked when read and
before it is written: no unknown key, the right type, an absolute path, a port the
contract's port rule accepts, a 24-hour `HH:MM`, and neither folder inside a git work
tree, so a listen never lands where it could be staged. git is asked through
the caller's runner about each path's nearest existing folder; an answer it cannot give
refuses the config rather than passing it.

Two git helpers every role shares live here too, beside the "not a git repository"
reading they depend on: `untranslated`, the environment each role's real host runs git
under, and `refuse_linked_worktree`, the check each role's install runs first. So do the
names every role's files share: `config_dir`, the one folder every config file and the
token sit in; `read_config_file`, this config read from the file alone, without git;
`FILE_MODE` and `FOLDER_MODE`; and `make_private_folder`. `HELP_HOME` is the home as help
text spells it, so a path built from it prints in the `~` form, never an expanded home.

The writer emits TOML by hand, one `key = value` line per key set, each string through
`toml_string`, atomically and owner-only.

Entry point assumptions: imported by the store's modules, with `src/` on `sys.path`.
"""

from __future__ import annotations

import dataclasses
import json
import os
import stat
import subprocess
import sys
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import store_libs  # noqa: F401 - puts the shared libraries and the contract on sys.path
import atomic_write
import contract
import launchd_agent
import os_schedule_gen

#: The export's daily time when the config names none.
DEFAULT_EXPORT_TIME: Final = "05:40"
#: The config file's name, which every refusal of its content starts with.
CONFIG_SOURCE: Final = "store.toml"
#: The relay's config file, beside the store's, read only for its `port`.
RELAY_CONFIG_NAME: Final = "relay.toml"
#: The keys the config may hold, in the order the writer emits them.
CONFIG_KEYS: Final = ("data_dir", "export_destination", "port", "export_time")
#: The database's file name inside the data folder.
DATABASE_NAME: Final = "listens.sqlite3"
#: The state folder's name inside the data folder: the export's lock and record, logs.
STATE_NAME: Final = "state"
#: The owner-only modes: a private file's, and a private folder's.
FILE_MODE: Final = 0o600
FOLDER_MODE: Final = 0o700
#: The home as help text shows it, so a help line never prints an expanded home path.
HELP_HOME: Final = Path("~")
#: The bound on one git call, every role's.
GIT_TIMEOUT_S: Final = 5.0
#: What the linked-worktree check asks `rev-parse`, one answer line each, in this order.
DIR_QUESTIONS: Final = ("--git-dir", "--git-common-dir")
#: What git's stderr says, untranslated, about a folder in no repository: the whole
#: phrase, in both forms (the search ended at the root, or at a mount point). A pruned
#: linked worktree says "not a git repository: <path>" instead, which is not "outside".
NOT_A_REPOSITORY: Final = (
    "not a git repository (or any of the parent directories)",
    "not a git repository (or any parent up to mount point",
)
#: What an export, an install and status say when no destination is set.
NO_DESTINATION: Final = (
    "no export destination is set; set one with "
    f"`{contract.DISPATCHER_COMMAND} store install --export-destination DIR`"
)
#: The one character TOML forbids raw in a basic string that JSON leaves raw.
_DELETE: Final = "\x7f"


class ConfigError(Exception):
    """The config cannot be read, or holds a value the store refuses."""


@dataclass(frozen=True)
class StoreConfig:
    """The store's settings, every one checked."""

    data_dir: Path
    export_destination: Path | None  # no default
    port: int
    export_time: str


def config_dir(home: Path) -> Path:
    """The folder under `home` that holds every config file and the token."""
    return home / ".config" / "listensmith"


def config_path(home: Path) -> Path:
    """The config file under `home`."""
    return config_dir(home) / CONFIG_SOURCE


def default_data_dir(home: Path) -> Path:
    """The data folder under `home` when the config names none."""
    return home / ".local" / "share" / "listensmith"


def database_path(config: StoreConfig) -> Path:
    """The store's database inside the data folder."""
    return config.data_dir / DATABASE_NAME


def state_dir(config: StoreConfig) -> Path:
    """The state folder inside the data folder."""
    return config.data_dir / STATE_NAME


def defaults(home: Path) -> StoreConfig:
    """The config a home with no config file has."""
    return StoreConfig(
        data_dir=default_data_dir(home),
        export_destination=None,
        port=contract.load_defaults().store_port,
        export_time=DEFAULT_EXPORT_TIME,
    )


def read_document(path: Path) -> dict[str, object] | None:
    """The parsed config file, or None when there is none."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as error:
        raise ConfigError(f"{path} cannot be read ({type(error).__name__})") from None
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(f"{CONFIG_SOURCE} is not valid TOML: {error}") from None


def string_of(document: dict[str, object], key: str) -> str | None:
    """`document[key]` when it is a string, None when absent; ConfigError otherwise."""
    if key not in document:
        return None
    value = document[key]
    if not isinstance(value, str):
        raise ConfigError(f"{CONFIG_SOURCE}: {key} must be a string")
    return value


def integer_of(document: dict[str, object], key: str) -> int | None:
    """`document[key]` when it is an integer (a bool is not), None when absent."""
    if key not in document:
        return None
    value = document[key]
    if not isinstance(value, int) or isinstance(value, bool):
        raise ConfigError(f"{CONFIG_SOURCE}: {key} must be an integer")
    return value


def parse_document(document: dict[str, object], home: Path) -> StoreConfig:
    """The config a parsed file states, over the defaults; types and keys checked."""
    unknown = sorted(set(document) - set(CONFIG_KEYS))
    if unknown:
        raise ConfigError(f"{CONFIG_SOURCE}: unknown key {unknown[0]!r}")
    base = defaults(home)
    data_dir = string_of(document, "data_dir")
    destination = string_of(document, "export_destination")
    port = integer_of(document, "port")
    export_time = string_of(document, "export_time")
    return StoreConfig(
        data_dir=base.data_dir if data_dir is None else Path(data_dir),
        export_destination=None if destination is None else Path(destination),
        port=base.port if port is None else port,
        export_time=base.export_time if export_time is None else export_time,
    )


def relay_port(home: Path) -> int:
    """The port the relay's config in `home` names, else the contract's default.

    Read git-free, for its `port` alone. A missing or unreadable file, or one naming no
    port the contract's rule accepts, falls back to the default: the relay refuses such
    a file itself, so it never listens on that value.
    """
    default: int = contract.load_defaults().relay_port
    try:
        document = read_document(config_dir(home) / RELAY_CONFIG_NAME)
    except ConfigError:
        return default
    value = None if document is None else document.get("port")
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return value if value in contract.USER_PORTS else default


def read_config_file(home: Path) -> StoreConfig:
    """The config in `home` as its file states it, over the defaults, without asking git.

    For a reader that needs a value and never writes under it; whatever binds or writes
    goes through `load_config`, which checks every path against git.
    """
    document = read_document(config_path(home))
    return defaults(home) if document is None else parse_document(document, home)


def check_port(port: int, *, source: str, relay_port: int | None = None) -> int:
    """`port` when the contract's port rule accepts it as the store's; ConfigError naming `source`.

    The rule's relay port is `relay_port` when given (where the store picks or binds
    its port, the relay's configured one), else the contract's default.
    """
    defaults = contract.load_defaults()
    relay = defaults.relay_port if relay_port is None else relay_port
    try:
        contract.check_defaults(
            dataclasses.replace(defaults, store_port=port, relay_port=relay),
            source=source,
        )
    except contract.ContractError as error:
        raise ConfigError(str(error)) from None
    return port


def nearest_existing(path: Path) -> Path:
    """`path` itself when it exists, else its nearest existing ancestor."""
    for candidate in (path, *path.parents):
        if candidate.exists():
            return candidate
    return Path(path.anchor)  # pragma: no cover - the root of an absolute path exists


def outside_every_repository(done: subprocess.CompletedProcess[str]) -> bool:
    """Whether a failed git call failed because its folder is in no repository.

    Any other failure (an unsafe repository, a damaged one) says nothing about where the
    folder is, so it must not read as "outside".
    """
    return any(phrase in done.stderr for phrase in NOT_A_REPOSITORY)


def untranslated(environ: Mapping[str, str]) -> dict[str, str]:
    """A copy of `environ` in which git speaks untranslated English.

    Every role reads git's "not a git repository" as text, so a translated message would
    refuse every folder outside a repository; `LC_ALL=C` outranks every other locale
    variable, `LANGUAGE` included. Each role's real host runs git under it.
    """
    return {**environ, "LC_ALL": "C"}


def refuse_linked_worktree(
    script: Path, run: launchd_agent.RunCmd, error: type[Exception]
) -> None:
    """Raise `error` when `script` sits in a linked git worktree.

    Every role's install runs this, raising its own InstallError: git can remove a linked
    worktree while the agents still run from it, leaving them nothing to run. A linked
    worktree's `--git-dir` differs from its `--git-common-dir`. A folder outside every
    repository (an exported copy), as git's own message says, may install; any other git
    failure, an answer short of two lines, or a git that cannot answer refuses.
    """
    folder = script.parent
    argv = ["git", "-C", str(folder), "rev-parse", *DIR_QUESTIONS]
    try:
        done = run(argv, GIT_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as failure:
        raise error(
            f"could not ask git whether {folder} is a linked worktree "
            f"({type(failure).__name__})"
        ) from None
    if done.returncode != 0 and outside_every_repository(done):
        return
    lines = done.stdout.splitlines()
    if done.returncode != 0 or len(lines) < len(DIR_QUESTIONS):
        raise error(
            f"git could not say whether {folder} is a linked worktree "
            f"(exit {done.returncode})"
        )
    git_dir, common_dir = ((folder / line).resolve() for line in lines[:2])
    if git_dir != common_dir:
        raise error(
            f"{folder} is in a linked git worktree, which git can remove while the "
            "agent still runs from it; run install from a clone, not a linked git worktree"
        )


def inside_work_tree(path: Path, run: launchd_agent.RunCmd) -> bool:
    """Whether git places `path`'s nearest existing folder inside a work tree.

    git's own answer for a folder outside every repository is a nonzero exit saying so,
    which reads as outside. Any other failure, or a git that cannot be run or does not
    answer in time, raises ConfigError: the check fails closed.
    """
    folder = nearest_existing(path)
    argv = ["git", "-C", str(folder), "rev-parse", "--is-inside-work-tree"]
    try:
        done = run(argv, GIT_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ConfigError(
            f"could not ask git whether {folder} is in a work tree "
            f"({type(error).__name__})"
        ) from None
    if done.returncode == 0:
        return done.stdout.strip() == "true"
    if outside_every_repository(done):
        return False
    raise ConfigError(
        f"git could not say whether {folder} is in a work tree (exit {done.returncode})"
    )


def require_utf8(name: str, path: Path, source: str) -> None:
    """Refuse a path the config file cannot hold: one that is not UTF-8 text.

    A name holding a byte that is not UTF-8 reaches Python as a lone surrogate, which
    no UTF-8 encoder accepts. The refusal names the key, never the path, which could not
    be printed either.
    """
    try:
        str(path).encode("utf-8")
    except UnicodeEncodeError:
        raise ConfigError(f"{source}: {name} is not UTF-8 text") from None


def check_path(name: str, path: Path, run: launchd_agent.RunCmd, source: str) -> None:
    """Refuse a path that is not UTF-8, is relative, or is inside a git work tree."""
    require_utf8(name, path, source)
    if not path.is_absolute():
        raise ConfigError(f"{source}: {name} must be an absolute path")
    if inside_work_tree(path, run):
        raise ConfigError(
            f"{source}: {name} {path} is inside a git work tree, where a listen "
            "could be staged"
        )


def check_config(
    config: StoreConfig,
    run: launchd_agent.RunCmd,
    *,
    source: str,
    relay_port: int | None = None,
) -> StoreConfig:
    """`config` when every value passes; ConfigError naming `source` and the rule.

    `relay_port` is the port the store's may not be, as `check_port` takes it.
    """
    check_port(config.port, source=source, relay_port=relay_port)
    if os_schedule_gen.parse_daily_time(config.export_time) is None:
        raise ConfigError(f"{source}: export_time must be HH:MM, 24-hour")
    check_path("data_dir", config.data_dir, run, source)
    if config.export_destination is not None:
        check_path("export_destination", config.export_destination, run, source)
    return config


def load_config(
    home: Path, run: launchd_agent.RunCmd, *, with_relay: bool = False
) -> StoreConfig:
    """The checked config in `home`, or the defaults when it has no config file.

    `with_relay` checks the port against the relay's configured one, for the commands
    that bind it; every other command checks against the contract's default alone, so
    one bad edit to the relay's config cannot stop the daily export.
    """
    config = read_config_file(home)
    relay = relay_port(home) if with_relay else None
    return check_config(config, run, source=CONFIG_SOURCE, relay_port=relay)


def toml_string(value: str) -> str:
    """`value` as a TOML basic string.

    JSON's string form is a TOML basic string for every character but DEL, which JSON
    leaves raw and TOML forbids raw; characters outside ASCII stay raw, because JSON's
    surrogate-pair escape for one outside the Basic Multilingual Plane is not TOML.
    """
    return json.dumps(value, ensure_ascii=False).replace(_DELETE, "\\u007f")


def config_text(config: StoreConfig) -> str:
    """The config as TOML: one `key = value` line per key set."""
    values: dict[str, object] = {
        "data_dir": str(config.data_dir),
        "export_destination": (
            None
            if config.export_destination is None
            else str(config.export_destination)
        ),
        "port": config.port,
        "export_time": config.export_time,
    }
    lines = [
        f"{key} = {toml_string(value) if isinstance(value, str) else value}\n"
        for key, value in values.items()
        if value is not None
    ]
    return "".join(lines)


def make_private_folder(folder: Path, *, keep_existing: bool = False) -> None:
    """Create `folder` owner-only, or make an existing one owner-only.

    `keep_existing` leaves a folder that is already there as it is, for one the user may
    have made or chosen; a folder made here is owner-only either way. Only `folder`
    itself is set: a parent made on the way keeps the umask's mode.
    """
    if keep_existing and folder.exists():
        return
    folder.mkdir(mode=FOLDER_MODE, parents=True, exist_ok=True)
    # mkdir's mode passes through the umask, and an existing folder keeps its own.
    folder.chmod(FOLDER_MODE)


def write_config(home: Path, config: StoreConfig) -> None:
    """Write `config` to the config file, atomically, owner-only, in an owner-only folder."""
    paths = (
        ("data_dir", config.data_dir),
        ("export_destination", config.export_destination),
    )
    for name, value in paths:
        if value is not None:
            require_utf8(name, value, CONFIG_SOURCE)
    path = config_path(home)
    make_private_folder(path.parent)
    atomic_write.replace_bytes(
        path, config_text(config).encode("utf-8"), mode=FILE_MODE
    )


def prepare_export_destination(destination: Path, source: str) -> None:
    """Make the export folder owner-only when missing; ConfigError when it cannot be one.

    A folder already there keeps its mode, since the user chose it (a cloud drive's
    folder, say). Anything else holding the name, a dangling link included, is refused
    and never replaced, and so is a folder that cannot be made, or whose parent is missing
    (an unmounted drive, a typo), so the export never goes quietly to a local tree. The
    export refuses a missing destination at run time, so `install` settles it here.
    """
    if destination.is_dir():
        return
    if destination.exists() or destination.is_symlink():
        raise _not_a_folder(destination, source)
    try:
        _make_leaf_folder(destination, source)
    except OSError as error:
        raise ConfigError(
            f"{source}: export_destination cannot be made "
            f"({type(error).__name__}): {destination}"
        ) from None


def _not_a_folder(destination: Path, source: str) -> ConfigError:
    """The refusal of a destination name held by something that is not a folder."""
    return ConfigError(f"{source}: export_destination is not a folder: {destination}")


def _make_leaf_folder(destination: Path, source: str) -> None:
    """Make `destination` owner-only, never following a link planted meanwhile.

    The mkdir is exclusive and the mode is set through a descriptor that refuses a link,
    so a link planted before or after the mkdir is refused, its target's mode unchanged.
    """
    if sys.platform == "win32":  # the descriptor calls below are POSIX-only
        raise OSError("an export folder needs POSIX")
    try:
        os.mkdir(destination, FOLDER_MODE)
    except FileNotFoundError:
        raise ConfigError(
            f"{source}: export_destination has no parent folder "
            f"{destination.parent}; mount or make it first: {destination}"
        ) from None
    except FileExistsError:
        # Made meanwhile: a real folder is kept as it is, like one found at the start.
        if stat.S_ISDIR(os.lstat(destination).st_mode):
            return
        raise _not_a_folder(destination, source) from None
    descriptor = os.open(destination, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
    try:  # mkdir's mode passes through the umask
        os.fchmod(descriptor, FOLDER_MODE)
    finally:
        os.close(descriptor)


def prepare_state_dir(config: StoreConfig) -> Path:
    """The state folder, made owner-only; a data folder made here is too.

    A data folder that already exists keeps its mode: the user may have chosen it.
    """
    make_private_folder(config.data_dir, keep_existing=True)
    state = state_dir(config)
    make_private_folder(state)
    return state
