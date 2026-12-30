"""The Monitor's layout and settings: its names, its version, its paths, and settings.json.

One JSON file, ``layout.json`` beside this module's folder, holds the names and the
home-relative paths, and both halves read it: this module at runtime, through the kit's
`mk_layout`, and the Swift app through constants its `LayoutTests` holds equal to the
file. The kit refuses a file it cannot trust, as `mk_layout` says; the Monitor declares
one key beyond the kit's base, `token_file`, checked as a home-relative path and read as
`layout.extras["token_file"]`.

`settings_document` is what `monitor install` writes to `settings.json`, the keys the
app's `MonitorSettings` decodes: the interpreter, the dispatcher, the scrobbler when
install was given one (the key is left out when not), and the relay's loopback
address on the port the caller names (`install` reads it from the relay's own config).
The app copies the relay's own page address for a tablet once the relay's status
answers, and until then turns that loopback address into the Mac's `.local` name.
`parse_settings` reads such a file back for `status`, with the app's own checks.

Entry point assumptions: imported with this folder on ``sys.path`` (`mon_libs` arranges
it, the kit's `src/` included); reads no environment and never touches the real home,
which a caller passes to `Layout.paths`.
"""

from __future__ import annotations

import json
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import mk_layout

#: The layout file, beside this module's ``src/`` folder.
LAYOUT_FILE: Final = Path(__file__).resolve().parents[1] / "layout.json"
#: The Monitor's layout keys beyond the kit's base: the store's write token and the
#: optional Apple Music, Spotify, and Podcasts adapters' launchd plists, status files,
#: and bundle paths, all home-relative paths.
APP_PATH_KEYS: Final = frozenset(
    {
        "token_file",
        "apple_music_plist",
        "apple_music_app",
        "spotify_plist",
        "spotify_status_file",
        "podcasts_plist",
        "podcasts_status_file",
        "podcasts_app_bundle",
    }
)
#: The one settings format the app reads. The optional `scrobbler` key needs no new
#: format: a file holding it reads as before, and install writes the settings only once
#: the new app is in place, so no app that requires the key ever reads a file without it.
SETTINGS_FORMAT: Final = 1
#: The address the relay answers on this Mac.
_LOOPBACK: Final = "127.0.0.1"
#: The settings keys that name a file, in the order the app's settings list them. The
#: scrobbler's may be left out: listens can come from any client, so a Mac with no
#: scrobbler has none to name.
SETTINGS_FILE_KEYS: Final = ("python", "listensmith", "scrobbler")
#: The schemes the app accepts for the relay's address.
_RELAY_SCHEMES: Final = frozenset({"http", "https"})


class SettingsError(ValueError):
    """settings.json is not a settings file the app would read; the text says why."""


@dataclass(frozen=True)
class Settings:
    """A settings file's values, checked as the app checks them."""

    python: Path
    listensmith: Path
    scrobbler: Path | None
    relay_url: str


def layout_keys() -> frozenset[str]:
    """Every key the Monitor's layout file holds: the kit's base, optional, and its own."""
    return mk_layout.BASE_KEYS | mk_layout.OPTIONAL_KEYS | APP_PATH_KEYS


def load_layout(path: Path = LAYOUT_FILE) -> mk_layout.Layout:
    """The Monitor's layout, read and checked by the kit; extras include token and Spotify."""
    return mk_layout.load_layout(path, path_keys=APP_PATH_KEYS)


def apple_music_plist_path(home: Path, layout: mk_layout.Layout) -> Path:
    """Return the optional Apple Music adapter's launchd plist path under ``home``."""
    return home / layout.extras["apple_music_plist"]


def apple_music_app_path(home: Path, layout: mk_layout.Layout) -> Path:
    """Return the optional Apple Music adapter's ``.app`` bundle path under ``home``."""
    return home / layout.extras["apple_music_app"]


def apple_music_installed(home: Path, layout: mk_layout.Layout) -> bool:
    """Return True when the optional Apple Music adapter's launchd plist is present."""
    plist = apple_music_plist_path(home, layout)
    return plist.exists() or plist.is_symlink()


def spotify_plist_path(home: Path, layout: mk_layout.Layout) -> Path:
    """Return the optional Spotify adapter's launchd plist path under ``home``."""
    return home / layout.extras["spotify_plist"]


def spotify_status_path(home: Path, layout: mk_layout.Layout) -> Path:
    """Return the optional Spotify adapter's ``status.json`` path under ``home``."""
    return home / layout.extras["spotify_status_file"]


def spotify_installed(home: Path, layout: mk_layout.Layout) -> bool:
    """Return True when the optional Spotify adapter's launchd plist is present."""
    plist = spotify_plist_path(home, layout)
    return plist.exists() or plist.is_symlink()


def podcasts_plist_path(home: Path, layout: mk_layout.Layout) -> Path:
    """Return the optional Podcasts adapter's launchd plist path under ``home``."""
    return home / layout.extras["podcasts_plist"]


def podcasts_status_path(home: Path, layout: mk_layout.Layout) -> Path:
    """Return the optional Podcasts adapter's ``status.json`` path under ``home``."""
    return home / layout.extras["podcasts_status_file"]


def podcasts_app_bundle_path(home: Path, layout: mk_layout.Layout) -> Path:
    """Return the optional Podcasts adapter's ``.app`` bundle path under ``home``."""
    return home / layout.extras["podcasts_app_bundle"]


def podcasts_installed(home: Path, layout: mk_layout.Layout) -> bool:
    """Return True when the optional Podcasts adapter's launchd plist is present."""
    plist = podcasts_plist_path(home, layout)
    return plist.exists() or plist.is_symlink()


def relay_url(port: int) -> str:
    """The relay's address on this Mac: loopback, on `port`."""
    return f"http://{_LOOPBACK}:{port}/"


def settings_document(
    *, python: Path, listensmith: Path, scrobbler: Path | None, relay_port: int
) -> dict[str, object]:
    """The settings `install` writes: the format, the files, and the relay.

    With no scrobbler the `scrobbler` key is left out, never written as null.
    """
    document: dict[str, object] = {
        "format": SETTINGS_FORMAT,
        "python": str(python),
        "listensmith": str(listensmith),
    }
    if scrobbler is not None:
        document["scrobbler"] = str(scrobbler)
    document["relay_url"] = relay_url(relay_port)
    return document


def _settings_object(data: bytes) -> dict[str, object]:
    """The JSON object in `data`, or a SettingsError saying why there is none."""
    try:
        document = json.loads(data.decode("utf-8"))
    # RecursionError: nesting too deep for the parser is as unreadable as bad JSON.
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        raise SettingsError("the settings are not JSON") from None
    if not isinstance(document, dict):
        raise SettingsError("the settings are not a JSON object")
    return document


def _relay_is_http(text: str) -> bool:
    """Whether `text` is an http or https address with a host, as the app requires."""
    try:
        parts = urllib.parse.urlsplit(text)
    except ValueError:
        return False
    return parts.scheme in _RELAY_SCHEMES and bool(parts.hostname)


def _file_path(document: dict[str, object], key: str) -> Path:
    """The nonempty absolute path under `key`; SettingsError when it is anything else."""
    value = document.get(key)
    if not isinstance(value, str) or not value:
        raise SettingsError(f"{key} is not a path")
    # status checks that each file exists; a relative path would be judged against
    # status's own working folder, not where the app runs it from.
    if not Path(value).is_absolute():
        raise SettingsError(f"{key} is not an absolute path")
    return Path(value)


def _optional_file_path(document: dict[str, object], key: str) -> Path | None:
    """The path under `key` as `_file_path` checks it, or None when absent or null.

    Null reads as absent because the app's decoder reads it so.
    """
    return None if document.get(key) is None else _file_path(document, key)


# fuzz-target
def parse_settings(data: bytes) -> Settings:
    """The settings in `data`, checked as the app checks them; SettingsError when refused.

    The format must be exactly `SETTINGS_FORMAT` (a JSON true is not 1), each file a
    nonempty absolute path, the scrobbler's only when present, and `relay_url` an http or
    https address with a host.
    """
    document = _settings_object(data)
    form = document.get("format")
    if type(form) is not int or form != SETTINGS_FORMAT:
        raise SettingsError(f"format is not {SETTINGS_FORMAT}")
    python = _file_path(document, "python")
    listensmith = _file_path(document, "listensmith")
    scrobbler = _optional_file_path(document, "scrobbler")
    relay = document.get("relay_url")
    if not isinstance(relay, str) or not _relay_is_http(relay):
        raise SettingsError("relay_url is not an http address")
    return Settings(
        python=python, listensmith=listensmith, scrobbler=scrobbler, relay_url=relay
    )
