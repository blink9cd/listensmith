"""The relay's config file, `~/.config/listensmith/relay.toml`.

All keys are optional for streaming-only machines: `roots` (the music folders the relay
reads lyrics and art from, each absolute, empty `[]` when unset), `local_name` (the Mac's
`.local` name a page's `Host` header may carry, `None` when unset so loopback `127.0.0.1`
and `localhost` still work), `port` (the contract's relay port when unset),
`idle_after_seconds` (five minutes when unset), `bind` (`127.0.0.1`, which `serve` then
listens on alone; every interface when unset), `hide_lyric_lines` (the credit-line
patterns, `rl_credits`'s defaults when unset), and `scrobbler` (the scrobbler's entry
script for `/status`, omitted from `/status` when unset). A missing file reads as `None`;
`serve` falls back to `default_serve_config` (`127.0.0.1:47832`, empty `roots`, no
`local_name`). The retired `layouts` key (item 55: each device now sets its own page up)
is refused by its own message rather than as an unknown key.

Every value is checked when read and before it is written: no unknown key, the right
type, a port the contract's `check_defaults` accepts as `relay_port` beside the store's
port (its own `store.toml`'s, else the contract default): in the contract's user range
and not the store's, a lower-case DNS label ending `.local`, an idle window from 60 to 86400
seconds, a bind of `127.0.0.1` alone (`loopback_bind`, which `install --bind` checks
too), credit-line patterns that compile, and the config file outside every git work
tree, by the store's `check_paths` rule applied to the file's folder (as the store
applies it).

The writer emits TOML by hand, one `key = value` line per key (`bind`,
`hide_lyric_lines`, and `scrobbler` only when set), each string through
`store_config.toml_string`, atomically and owner-only in an owner-only folder.

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

import dataclasses
import ipaddress
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import rl_libs  # noqa: F401 - puts the store, the contract and the libraries on sys.path
import rl_credits
import rl_files
import rl_serving

import atomic_write
import contract
import launchd_agent
import store_config

#: The config file's name, which every refusal of its content starts with.
CONFIG_NAME: Final = store_config.RELAY_CONFIG_NAME
#: Maximum relay.toml size read into memory.
MAX_CONFIG_BYTES: Final = 64 * 1024
#: The idle window when the config names none: five minutes.
DEFAULT_IDLE_AFTER_S: Final = 300
#: The idle windows the config may name, in seconds: a minute to a day.
IDLE_RANGE: Final = range(60, 86400 + 1)
#: The credit-line patterns' key: unset is rl_credits' defaults, [] hides nothing.
HIDE_KEY: Final = "hide_lyric_lines"
#: The scrobbler's entry script key: unset omits the Scrobbler row from `/status`.
SCROBBLER_KEY: Final = "scrobbler"
#: The keys the config may hold, in the order the writer emits them.
CONFIG_KEYS: Final = (
    "port",
    "roots",
    "local_name",
    "idle_after_seconds",
    "bind",
    HIDE_KEY,
    SCROBBLER_KEY,
)
#: The live page's retired named arrangements: a config still holding
#: them is refused with `RETIRED_REFUSAL`, which says where the setting went, rather than
#: as an unknown key.
RETIRED_KEY: Final = "layouts"
RETIRED_REFUSAL: Final = (
    f"{CONFIG_NAME}: {RETIRED_KEY}: retired; set the live page up on each device "
    "(open it, tap, Layout)"
)
#: The bind when the config names none: every interface, dual-stack.
EVERY_INTERFACE: Final = rl_serving.EVERY_INTERFACE
#: The one address the agent's relay may be bound to: the one its clients post to.
LOOPBACK_BIND: Final = "127.0.0.1"
#: Why the agent's bind takes `LOOPBACK_BIND` only, as `install --bind` and the config say.
LOOPBACK_ONLY: Final = (
    f"must be {LOOPBACK_BIND}, or empty for every interface: the scrobbler, the Monitor, "
    f"and the other clients post to {LOOPBACK_BIND}, so any other address would stop "
    "their writes"
)
#: One lower-case DNS label, then `.local` (mDNS), as a page's `Host` header carries it.
LOCAL_NAME: Final = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.local")


class RelayConfigError(Exception):
    """The config cannot be read, or holds a value the relay refuses."""


class RelayConfigTimeout(RelayConfigError):
    """The config was not checked: git did not answer in time, so nothing was refused."""


@dataclass(frozen=True)
class RelayConfig:
    """The relay's settings, every one checked."""

    port: int
    roots: tuple[Path, ...]
    local_name: str | None
    idle_after_s: int
    bind: str = EVERY_INTERFACE
    hide_lyric_lines: tuple[str, ...] = rl_credits.DEFAULT_PATTERNS
    scrobbler: Path | None = None


def default_serve_config() -> RelayConfig:
    """Zero-config streaming-only loopback defaults when `relay.toml` is absent."""
    return RelayConfig(
        port=contract.load_defaults().relay_port,
        roots=(),
        local_name=None,
        idle_after_s=DEFAULT_IDLE_AFTER_S,
        bind=LOOPBACK_BIND,
    )


def bind_address(text: str) -> str:
    """`text` when it is "" (every interface) or an IP literal; ValueError otherwise."""
    if text:
        ipaddress.ip_address(text)
    return text


def loopback_bind(text: str) -> str:
    """`text` when it is "" (every interface) or exactly `LOOPBACK_BIND`.

    Raises ValueError saying `LOOPBACK_ONLY` otherwise. Every other loopback form is
    refused too: `::1` and a mapped or zoned spelling are not where the clients post, and
    macOS gives no 127.0.0.0/8 address but `LOOPBACK_BIND` to bind. `serve --bind` by hand
    takes any address (`bind_address`); the agent's, which the clients post to, takes this.
    """
    if text not in (EVERY_INTERFACE, LOOPBACK_BIND):
        raise ValueError(LOOPBACK_ONLY)
    return text


def config_path(home: Path) -> Path:
    """The config file under `home`."""
    return store_config.config_dir(home) / CONFIG_NAME


def read_document(path: Path) -> dict[str, object] | None:
    """The parsed config file, or None when there is none."""
    text = rl_files.read_text_capped(path, MAX_CONFIG_BYTES)
    if text is None:
        try:
            path.lstat()
        except FileNotFoundError:
            return None
        except OSError as error:
            raise RelayConfigError(
                f"{CONFIG_NAME} cannot be read ({type(error).__name__})"
            ) from None
        raise RelayConfigError(f"{CONFIG_NAME} cannot be read")
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise RelayConfigError(f"{CONFIG_NAME} is not valid TOML: {error}") from None


def integer_of(document: dict[str, object], key: str, default: int) -> int:
    """`document[key]` when it is an integer (a bool is not), `default` when absent."""
    value = document.get(key, default)
    if not isinstance(value, int) or isinstance(value, bool):
        raise RelayConfigError(f"{CONFIG_NAME}: {key} must be an integer")
    return value


def local_name_of(document: dict[str, object]) -> str | None:
    """`document["local_name"]` as a string when present, or None when absent."""
    if "local_name" not in document:
        return None
    value = document["local_name"]
    if not isinstance(value, str):
        raise RelayConfigError(f"{CONFIG_NAME}: local_name must be a string")
    return value


def bind_of(document: dict[str, object]) -> str:
    """`document["bind"]`, a string when present; every interface when absent."""
    value = document.get("bind", EVERY_INTERFACE)
    if not isinstance(value, str):
        raise RelayConfigError(f"{CONFIG_NAME}: bind must be a string")
    return value


def roots_of(document: dict[str, object]) -> tuple[Path, ...]:
    """`document["roots"]`, a list of folder strings (empty allowed); `()` when absent."""
    value = document.get("roots", [])
    if not isinstance(value, list) or not all(isinstance(root, str) for root in value):
        raise RelayConfigError(f"{CONFIG_NAME}: roots must be a list of folders")
    return tuple(Path(root) for root in value)


def hide_of(document: dict[str, object]) -> tuple[str, ...]:
    """`document["hide_lyric_lines"]`, a list of strings; the defaults when absent."""
    value = document.get(HIDE_KEY, list(rl_credits.DEFAULT_PATTERNS))
    if not isinstance(value, list) or not all(isinstance(p, str) for p in value):
        raise RelayConfigError(f"{CONFIG_NAME}: {HIDE_KEY} must be a list of strings")
    return tuple(value)


def check_hide(patterns: tuple[str, ...]) -> None:
    """Refuse a credit-line pattern that will not compile, by its place."""
    try:
        rl_credits.compile_patterns(patterns)
    except ValueError as error:
        raise RelayConfigError(f"{CONFIG_NAME}: {HIDE_KEY}: {error}") from None


def scrobbler_of(document: dict[str, object]) -> Path | None:
    """`document["scrobbler"]` as a path when present, or None when absent."""
    if SCROBBLER_KEY not in document:
        return None
    value = document[SCROBBLER_KEY]
    if not isinstance(value, str):
        raise RelayConfigError(f"{CONFIG_NAME}: {SCROBBLER_KEY} must be a string")
    return Path(value)


def check_scrobbler(scrobbler: Path | None) -> None:
    """Refuse a configured scrobbler path that is not UTF-8 text or not absolute."""
    if scrobbler is None:
        return
    try:
        store_config.require_utf8(SCROBBLER_KEY, scrobbler, CONFIG_NAME)
    except store_config.ConfigError as error:
        raise RelayConfigError(str(error)) from None
    if not scrobbler.is_absolute():
        raise RelayConfigError(
            f"{CONFIG_NAME}: {SCROBBLER_KEY} must be an absolute path"
        )


def parse_document(document: dict[str, object]) -> RelayConfig:
    """The config a parsed file states, over the defaults; types and keys checked."""
    if RETIRED_KEY in document:
        raise RelayConfigError(RETIRED_REFUSAL)
    unknown = sorted(set(document) - set(CONFIG_KEYS))
    if unknown:
        raise RelayConfigError(f"{CONFIG_NAME}: unknown key {unknown[0]!r}")
    return RelayConfig(
        port=integer_of(document, "port", contract.load_defaults().relay_port),
        roots=roots_of(document),
        local_name=local_name_of(document),
        idle_after_s=integer_of(document, "idle_after_seconds", DEFAULT_IDLE_AFTER_S),
        bind=bind_of(document),
        hide_lyric_lines=hide_of(document),
        scrobbler=scrobbler_of(document),
    )


def store_port(home: Path) -> int:
    """The port the store listens on: its config's, else the contract default."""
    try:
        return store_config.read_config_file(home).port
    except store_config.ConfigError as error:
        # The store's message can carry an absolute path, which a status line must not
        # print, so only the error's class is named.
        raise RelayConfigError(
            f"{CONFIG_NAME}: the store's port cannot be read ({type(error).__name__})"
        ) from None


def port_refusal(port: int, store: int) -> str:
    """The refusal of the contract's port rule, in this file's own key, `port`.

    The contract names its keys (`relay_port`, `store_port`), which this file does not
    hold, so the message is rebuilt from the same `USER_PORTS` bounds.
    """
    bounds = f"from {contract.USER_PORTS.start} to {contract.USER_PORTS.stop - 1}"
    if port not in contract.USER_PORTS:
        return f"{CONFIG_NAME}: port {port} must be {bounds}"
    if port == store:
        return f"{CONFIG_NAME}: port {port} is the store's port"
    # Only the store's own port is left: its config reads any integer as the port.
    return f"{CONFIG_NAME}: the store's port {store} must be {bounds}"


def check_port(port: int, home: Path) -> None:
    """Refuse a port the contract refuses: outside its user range, or the store's own.

    The contract's defaults are checked with this port as `relay_port` and the store's
    configured one as `store_port`, as every tool checks its overrides; a refusal is
    reworded for this file's `port` key.
    """
    store = store_port(home)
    defaults = dataclasses.replace(
        contract.load_defaults(), relay_port=port, store_port=store
    )
    try:
        contract.check_defaults(defaults, source=CONFIG_NAME)
    except contract.ContractError:
        raise RelayConfigError(port_refusal(port, store)) from None


def check_path(name: str, path: Path, run: launchd_agent.RunCmd) -> None:
    """The store's path rule (UTF-8, absolute, outside every work tree), as our error."""
    try:
        store_config.check_paths({name: path}, run, CONFIG_NAME)
    except store_config.ConfigTimeout as error:
        raise RelayConfigTimeout(str(error)) from None
    except store_config.ConfigError as error:
        raise RelayConfigError(str(error)) from None


def check_roots(roots: tuple[Path, ...]) -> None:
    """Refuse a root that is not UTF-8 text or not absolute; empty roots are allowed.

    A refusal names the key, never the path, which may not be printable.
    """
    for root in roots:
        try:
            store_config.require_utf8("roots", root, CONFIG_NAME)
        except store_config.ConfigError as error:
            raise RelayConfigError(str(error)) from None
        if not root.is_absolute():
            raise RelayConfigError(f"{CONFIG_NAME}: roots must be absolute paths")


def check_config(
    config: RelayConfig, home: Path, run: launchd_agent.RunCmd
) -> RelayConfig:
    """`config` when every value passes and its file is outside every work tree."""
    check_port(config.port, home)
    check_roots(config.roots)
    if (
        config.local_name is not None
        and LOCAL_NAME.fullmatch(config.local_name) is None
    ):
        raise RelayConfigError(
            f"{CONFIG_NAME}: local_name must be one lower-case DNS label ending .local"
        )
    if config.idle_after_s not in IDLE_RANGE:
        raise RelayConfigError(
            f"{CONFIG_NAME}: idle_after_seconds {config.idle_after_s} must be from "
            f"{IDLE_RANGE.start} to {IDLE_RANGE.stop - 1}"
        )
    try:
        loopback_bind(config.bind)
    except ValueError:
        raise RelayConfigError(
            f"{CONFIG_NAME}: bind {LOOPBACK_ONLY}; leave it unset for every interface"
        ) from None
    check_hide(config.hide_lyric_lines)
    check_scrobbler(config.scrobbler)
    # Last, so a git that is late (`RelayConfigTimeout`) leaves every other value checked.
    # The folder, not the file: git runs `-C` on the nearest existing path, and `-C` on a
    # file fails as "cannot change to", which reads as no answer. A file is in a work
    # tree exactly when its folder is, so the rule keeps its meaning.
    check_path("config", config_path(home).parent, run)
    return config


def read_config_file(home: Path) -> RelayConfig | None:
    """The config in `home` as its file states it, unchecked, or None when there is none."""
    document = read_document(config_path(home))
    return None if document is None else parse_document(document)


def load_config(home: Path, run: launchd_agent.RunCmd) -> RelayConfig | None:
    """The checked config in `home`, or None when it has no config file."""
    config = read_config_file(home)
    return None if config is None else check_config(config, home, run)


def hide_text(patterns: tuple[str, ...]) -> str:
    """The `hide_lyric_lines` line, or "" for the defaults, which need none."""
    if patterns == rl_credits.DEFAULT_PATTERNS:
        return ""
    listed = ", ".join(store_config.toml_string(pattern) for pattern in patterns)
    return f"{HIDE_KEY} = [{listed}]\n"


def config_text(config: RelayConfig) -> str:
    """The config as TOML: one `key = value` line per key, the optional ones when set.

    `bind`, the credit-line patterns, and `scrobbler` are written only when they differ
    from the defaults.
    """
    roots = ", ".join(store_config.toml_string(str(root)) for root in config.roots)
    local_name = (
        f"local_name = {store_config.toml_string(config.local_name)}\n"
        if config.local_name is not None
        else ""
    )
    bind = "" if config.bind == EVERY_INTERFACE else config.bind
    scrobbler = (
        f"{SCROBBLER_KEY} = {store_config.toml_string(str(config.scrobbler))}\n"
        if config.scrobbler is not None
        else ""
    )
    return (
        f"port = {config.port}\n"
        f"roots = [{roots}]\n"
        f"{local_name}"
        f"idle_after_seconds = {config.idle_after_s}\n"
        + (f"bind = {store_config.toml_string(bind)}\n" if bind else "")
        + hide_text(config.hide_lyric_lines)
        + scrobbler
    )


def write_config(home: Path, config: RelayConfig, run: launchd_agent.RunCmd) -> None:
    """Check `config`, then write it atomically, owner-only, in an owner-only folder."""
    check_config(config, home, run)
    path = config_path(home)
    store_config.make_private_folder(path.parent)
    atomic_write.replace_bytes(
        path, config_text(config).encode("utf-8"), mode=store_config.FILE_MODE
    )
