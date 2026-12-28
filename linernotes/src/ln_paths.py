"""Where linernotes keeps its files, and its one setting: the folder of owned albums.

The data folder is the store's (`store.toml`'s `data_dir`, else the store's default), with
linernotes' own subfolder inside it. The store's config is read by
`store_config.read_config_file`, from the file alone, never through `load_config`, which
runs git, so a read needs no subprocess. The config sits in `store_config.config_dir`.

Entry point assumptions: imported only; every function takes the home folder explicitly
so a test never touches the real one.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

import ln_libs  # noqa: F401 - puts the store and the shared libraries on sys.path
import atomic_write
import store_config
from ln_types import Paths

CONFIG_NAME: Final = "linernotes.toml"
#: The subfolder of the store's data folder that holds everything linernotes writes.
ROOT_NAME: Final = "linernotes"
ALBUMS_KEY: Final = "albums"
USER_AGENT_CONTACT_KEY: Final = "user_agent_contact"


def config_path(home: Path) -> Path:
    """The role's config file under `home`."""
    return store_config.config_dir(home) / CONFIG_NAME


def store_data_dir(home: Path) -> Path:
    """The store's data folder: `store.toml`'s `data_dir`, else the store's default."""
    return store_config.read_config_file(home).data_dir


def paths_for(home: Path) -> Paths:
    """Every path linernotes uses, derived from `home`."""
    data = store_data_dir(home)
    root = data / ROOT_NAME
    return Paths(
        root=root,
        cache_db=root / "linernotes.sqlite3",
        photos=root / "photos",
        covers=root / "covers",
        overrides_file=root / "overrides.toml",
        overrides_dir=root / "overrides",
        lock=root / "run.lock",
        pace=root / "musicbrainz.last",
        store_db=data / store_config.DATABASE_NAME,
    )


def read_albums_dir(home: Path) -> Path | None:
    """The `albums` setting, `~` expanded against `home`, or None when unset."""
    document = store_config.read_document(config_path(home))
    if document is None or ALBUMS_KEY not in document:
        return None
    value = document[ALBUMS_KEY]
    if not isinstance(value, str):
        raise store_config.ConfigError(f"{CONFIG_NAME}: {ALBUMS_KEY} must be a string")
    if value == "~" or value.startswith("~/"):
        return home / value[2:]
    return Path(value)


def read_user_agent_contact(home: Path) -> str | None:
    """The optional `user_agent_contact` string in `linernotes.toml`, or None when unset."""
    document = store_config.read_document(config_path(home))
    if document is None or USER_AGENT_CONTACT_KEY not in document:
        return None
    value = document[USER_AGENT_CONTACT_KEY]
    if not isinstance(value, str):
        raise store_config.ConfigError(
            f"{CONFIG_NAME}: {USER_AGENT_CONTACT_KEY} must be a string"
        )
    return value


def write_albums_dir(home: Path, albums: Path) -> None:
    """Write the `albums` setting atomically, preserving any configured contact."""
    path = config_path(home)
    contact = read_user_agent_contact(home)
    store_config.make_private_folder(path.parent)
    lines = [f"{ALBUMS_KEY} = {store_config.toml_string(str(albums))}"]
    if contact is not None:
        lines.append(f"{USER_AGENT_CONTACT_KEY} = {store_config.toml_string(contact)}")
    text = "\n".join(lines) + "\n"
    atomic_write.replace_bytes(path, text.encode("utf-8"), mode=store_config.FILE_MODE)
