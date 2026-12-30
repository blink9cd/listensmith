"""Atomic port configuration writer for the Listensmith Apple Music adapter.

Writes ``store_port`` and/or ``relay_port`` into ``~/.config/listensmith/apple-music.json``
at mode 0600, preserving any other keys already present in the file. Refuses out-of-range
ports, symlinked targets or parents, and unreadable or malformed existing JSON so existing
settings are never silently overwritten.

Entry point assumptions: imported by `scrob_agent`, with `src/`, `signed_app`'s ``src/``,
and `atomic_write` on `sys.path`.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Final

import app_bundle
import atomic_write

#: Valid TCP port bounds for store and relay endpoints.
MIN_PORT: Final = 1
MAX_PORT: Final = 65535
#: Maximum size of ``apple-music.json`` read into memory.
MAX_CONFIG_BYTES: Final = 64 * 1024
#: Config file permissions (owner read/write only) and config directory permissions.
CONFIG_MODE: Final = 0o600
CONFIG_DIR_MODE: Final = 0o700
#: macOS read-only root symlinks stopped before during ancestor link walks.
_SYSTEM_ROOT_LINKS: Final = frozenset({"/var", "/tmp", "/etc"})


def validate_port(name: str, value: int) -> int:
    """Return ``value`` when it is a valid TCP port in ``1..65535``, else raise Refused."""
    if not (MIN_PORT <= value <= MAX_PORT):
        raise app_bundle.Refused(
            f"{name} must be between {MIN_PORT} and {MAX_PORT}, got {value}"
        )
    return value


def _has_linked_path(path: Path, *, under: Path | None = None) -> bool:
    """Return True if ``path`` has ``..`` segments or a symlinked non-system ancestor."""
    if ".." in path.parts or (under is not None and ".." in under.parts):
        return True
    norm_path = Path(os.path.normpath(path))
    if norm_path.is_symlink():
        return True
    stop: Path | None = None
    if under is not None:
        norm_under = Path(os.path.normpath(under))
        try:
            norm_path.relative_to(norm_under)
            stop = norm_under
        except ValueError:
            stop = None
    current = norm_path.parent
    while True:
        if stop is not None and current == stop:
            return False
        if current == current.parent or str(current) in _SYSTEM_ROOT_LINKS:
            return False
        if current.is_symlink():
            return True
        current = current.parent


def read_existing_config(
    config_file: Path, *, under: Path | None = None
) -> dict[str, object]:
    """Read and validate an existing JSON object config, or return ``{}`` if absent."""
    if _has_linked_path(config_file, under=under):
        raise app_bundle.Refused(
            f"{config_file} or an ancestor is a symbolic link; refusing to overwrite it"
        )
    if not config_file.exists():
        return {}
    try:
        raw = atomic_write.read_bytes_nofollow(
            config_file, max_bytes=MAX_CONFIG_BYTES
        ).data
        loaded = json.loads(raw.decode("utf-8"))
    except (
        OSError,
        UnicodeDecodeError,
        json.JSONDecodeError,
        RecursionError,
    ) as error:
        raise app_bundle.Refused(
            f"{config_file} could not be read as JSON ({error}); "
            "refusing to overwrite it"
        ) from None
    if not isinstance(loaded, dict):
        raise app_bundle.Refused(
            f"{config_file} must contain a JSON object; refusing to overwrite it"
        )
    return loaded


def write_port_config(
    config_file: Path,
    *,
    store_port: int | None,
    relay_port: int | None,
    under: Path | None = None,
) -> None:
    """Atomically update ``store_port``/``relay_port`` in ``config_file`` (mode 0600)."""
    merged = read_existing_config(config_file, under=under)
    if store_port is not None:
        merged["store_port"] = validate_port("store_port", store_port)
    if relay_port is not None:
        merged["relay_port"] = validate_port("relay_port", relay_port)
    config_file.parent.mkdir(parents=True, exist_ok=True, mode=CONFIG_DIR_MODE)
    if sys.platform != "win32":  # pragma: no branch - macOS-only adapter
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        try:
            dir_fd = os.open(config_file.parent, flags)
        except OSError as error:
            raise app_bundle.Refused(
                f"{config_file.parent} cannot be opened as a private directory ({error})"
            ) from None
        try:
            os.fchmod(dir_fd, CONFIG_DIR_MODE)
        finally:
            os.close(dir_fd)
    payload = json.dumps(merged, indent=2, sort_keys=True)
    atomic_write.replace_text(config_file, f"{payload}\n", mode=CONFIG_MODE)
