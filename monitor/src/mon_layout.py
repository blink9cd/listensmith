"""The Monitor's layout and settings: its names, its version, its paths, and settings.json.

One JSON file, ``layout.json`` beside this module's folder, holds the names and the
home-relative paths, and both halves read it: this module at runtime, and the Swift app
through constants its `LayoutTests` holds equal to the file. Every other module reads a
path only through `load_layout` and `Layout.paths`, so a name or a folder changes in one
place.

A layout file the loader cannot trust (unreadable, not a JSON object, a missing, unknown,
empty, or non-string key, a path value that is not home-relative or holds a ".." part,
or a name that is not one path part) is a `LayoutError` naming the problem, never a
partial layout. Those last two refusals keep every derived path under the home a caller
names.

`settings_document` is what `monitor install` writes to `settings.json`, the keys the
app's `MonitorSettings` decodes: the interpreter, the dispatcher, the scrobbler when
install was given one (the key is left out when not), and the relay's loopback
address on the port the caller names (`install` reads it from the relay's own config).
The app copies the relay's own page address for a tablet once the relay's status
answers, and until then turns that loopback address into the Mac's `.local` name.
`parse_settings` reads such a file back for `status`, with the app's own checks.

Entry point assumptions: imported with this folder on ``sys.path`` (`mon_libs` arranges
it); reads no environment and never touches the real home, which a caller passes to
`Layout.paths`.
"""

from __future__ import annotations

import dataclasses
import json
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Final


#: The layout file, beside this module's ``src/`` folder.
LAYOUT_FILE: Final = Path(__file__).resolve().parents[1] / "layout.json"
#: The keys whose values are paths under the home a caller names.
_PATH_KEYS: Final = frozenset(
    {"data_dir", "settings_file", "signing_config", "launch_agents_dir"}
)
#: The keys whose values each name one file or folder inside a derived folder.
_NAME_KEYS: Final = frozenset({"app_name", "launchd_label", "executable"})
#: The path parts that would step out of, or stay at, the folder they are joined to.
_DOT_PARTS: Final = frozenset({".", ".."})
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


class LayoutError(ValueError):
    """The layout file cannot be read or does not hold exactly the expected keys."""


class SettingsError(ValueError):
    """settings.json is not a settings file the app would read; the text says why."""


@dataclass(frozen=True)
class MonPaths:
    """Every file and folder the Monitor's command line reads or writes, under one home."""

    data_dir: Path
    settings_file: Path
    app_bundle: Path
    logs_dir: Path
    out_log: Path
    err_log: Path
    signing_config: Path
    launch_agents_dir: Path
    launch_agent_plist: Path


@dataclass(frozen=True)
class Layout:
    """The layout file's values, one field per key, each spelled as its key."""

    version: str
    bundle_id: str
    launchd_label: str
    display_name: str
    app_name: str
    executable: str
    data_dir: str
    settings_file: str
    signing_config: str
    launch_agents_dir: str

    def paths(self, home: Path) -> MonPaths:
        """Every path the Monitor uses, derived under *home*."""
        data = home / self.data_dir
        logs = data / "logs"
        agent_dir = home / self.launch_agents_dir
        return MonPaths(
            data_dir=data,
            settings_file=home / self.settings_file,
            app_bundle=data / self.app_name,
            logs_dir=logs,
            out_log=logs / "out.log",
            err_log=logs / "err.log",
            signing_config=home / self.signing_config,
            launch_agents_dir=agent_dir,
            launch_agent_plist=agent_dir / f"{self.launchd_label}.plist",
        )


@dataclass(frozen=True)
class Settings:
    """A settings file's values, checked as the app checks them."""

    python: Path
    listensmith: Path
    scrobbler: Path | None
    relay_url: str


def layout_keys() -> frozenset[str]:
    """The keys a layout file must hold: `Layout`'s field names, exactly."""
    return frozenset(field.name for field in dataclasses.fields(Layout))


def _read_object(path: Path) -> dict[str, object]:
    """The JSON object in *path*, or a LayoutError saying why there is none."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as error:
        raise LayoutError(f"cannot read the layout file: {error}") from error
    except json.JSONDecodeError as error:
        raise LayoutError(f"the layout file is not JSON: {error}") from error
    if not isinstance(document, dict):
        raise LayoutError("the layout file must hold one JSON object")
    return document


def _check_keys(document: dict[str, object]) -> None:
    """Refuse a missing or an unknown key, naming every one."""
    expected = layout_keys()
    missing = sorted(expected - document.keys())
    if missing:
        raise LayoutError(f"the layout file is missing key(s): {', '.join(missing)}")
    unknown = sorted(document.keys() - expected)
    if unknown:
        raise LayoutError(f"the layout file has unknown key(s): {', '.join(unknown)}")


def _check_value(key: str, value: object) -> str:
    """*value*, once it is a nonempty string that stays where it is joined.

    A path key must be home-relative with no ".." part; a name key must be one path part.
    """
    if not isinstance(value, str):
        raise LayoutError(f"layout key {key} must be a string")
    if not value:
        raise LayoutError(f"layout key {key} is empty")
    # "~" would be expanded by nothing here and read as a folder literally named "~".
    if key in _PATH_KEYS and (Path(value).is_absolute() or value.startswith("~")):
        raise LayoutError(f"layout key {key} must be relative to the home folder")
    if key in _PATH_KEYS and ".." in Path(value).parts:
        raise LayoutError(f"layout key {key} must not hold a .. part")
    if key in _NAME_KEYS and ("/" in value or value in _DOT_PARTS):
        raise LayoutError(f"layout key {key} must be one path part, not . or ..")
    return value


def load_layout(path: Path = LAYOUT_FILE) -> Layout:
    """Read and check the layout file at *path*; raise LayoutError when it is untrusted."""
    document = _read_object(path)
    _check_keys(document)
    values = {key: _check_value(key, document[key]) for key in sorted(document)}
    return Layout(**values)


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
