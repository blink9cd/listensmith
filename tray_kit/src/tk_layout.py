"""Windows tray layout file and settings.json contract validation.

A tool's Windows layout JSON holds six base keys (`BASE_KEYS`) plus any keys the tool
declares through `name_keys` and `path_keys`. Every path key is relative to
``%LOCALAPPDATA%`` with no ``..`` segment, and every name key is a single path component.
Refusals raise `LayoutError` before any caller writes to disk.

`validate_settings` enforces the `settings.json` format 1 contract from
``tray_contract.md``, shared by both `tk_install` (before writing) and `tk_status` (when
verifying what is on disk).

Entry point assumptions: imported with ``src/`` and ``os_schedule_gen`` / ``atomic_write``
on ``sys.path`` (arranged by ``tray_kit.py``).
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from types import MappingProxyType
from typing import Final, TypeGuard

import atomic_write
import os_schedule_gen
import tk_actions

#: The six keys every Windows tray layout file holds.
BASE_KEYS: Final = frozenset(
    {
        "version",
        "display_name",
        "job_name",
        "exe_name",
        "data_dir",
        "install_dir",
    }
)
#: Base keys whose values are relative paths under %LOCALAPPDATA%.
_BASE_PATH_KEYS: Final = frozenset({"data_dir", "install_dir"})
#: Base keys whose values each name one path component.
_BASE_NAME_KEYS: Final = frozenset({"exe_name", "job_name"})
#: Quit's record in ``data_dir``; the C# shell writes and reads the same name.
CLOSED_FILE_NAME: Final = "closed-until-sign-in.txt"
#: Path parts that step out of or stay at the joined directory.
_DOT_PARTS: Final = frozenset({".", ".."})
#: Characters Windows forbids in any filename.
_WINDOWS_RESERVED_CHARS: Final = frozenset('/\\:*?"<>|')
#: Windows reserved device basenames (case-insensitive, with or without an extension).
_WINDOWS_RESERVED_DEVICES: Final = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{n}" for n in range(1, 10)),
        *(f"LPT{n}" for n in range(1, 10)),
    }
)
#: Windows environment-variable expansion token (%VAR%).
_ENV_TOKEN_RE: Final = re.compile(r"%[^%]+%")
#: Lowest printable ASCII code point; control chars below this are invalid.
_MIN_PRINTABLE_ORD: Final = 0x20
#: Unicode bidirectional control characters that can spoof filenames or UI labels.
_BIDI_CONTROLS: Final = frozenset(
    {
        "\u061c",
        "\u200e",
        "\u200f",
        *(chr(cp) for cp in range(0x202A, 0x202F)),
        *(chr(cp) for cp in range(0x2066, 0x206A)),
    }
)
#: Maximum layout JSON file size accepted (1 MiB).
MAX_LAYOUT_BYTES: Final = 1024 * 1024
#: Maximum signed 32-bit integer for stale_after_minutes (matching C# Int32).
MAX_STALE_MINUTES: Final = (1 << 31) - 1
#: Drive prefix length for local Windows drive paths ("C:").
_DRIVE_PREFIX_LEN: Final = 2

#: Contract format integer for settings.json.
SETTINGS_FORMAT: Final = 1
#: Required string keys in settings.json per tray_contract.md.
SETTINGS_STRING_KEYS: Final = frozenset(
    {
        "display_name",
        "version",
        "python",
        "command",
        "tray_file",
        "attention_key",
        "login_job",
    }
)
#: All required keys in settings.json per tray_contract.md.
SETTINGS_REQUIRED_KEYS: Final = SETTINGS_STRING_KEYS | frozenset(
    {"format", "stale_after_minutes", "pages"}
)


class LayoutError(ValueError):
    """A layout file or settings document cannot be trusted."""


def has_unsafe_control(text: str) -> bool:
    """True when *text* holds a C0, DEL, C1, or Unicode bidirectional control char."""
    for ch in text:
        code = ord(ch)
        if code < _MIN_PRINTABLE_ORD or 0x7F <= code <= 0x9F or ch in _BIDI_CONTROLS:
            return True
    return False


def is_valid_windows_segment(name: str) -> bool:
    """True when *name* is a safe single Windows path component."""
    if (
        not name
        or not name.strip()
        or name in _DOT_PARTS
        or name.endswith((".", " "))
        or has_unsafe_control(name)
        or any(ch in _WINDOWS_RESERVED_CHARS for ch in name)
        or _ENV_TOKEN_RE.search(name) is not None
    ):
        return False
    stem = name.split(".", 1)[0].rstrip(" ").upper()
    return stem not in _WINDOWS_RESERVED_DEVICES


def is_absolute_local_path(value: str) -> bool:
    """True when *value* is a non-UNC absolute local path free of ``..`` and controls."""
    if (
        not value
        or not value.strip()
        or has_unsafe_control(value)
        or value.startswith(("\\\\", "//"))
    ):
        return False
    win = PureWindowsPath(value)
    is_win_drive = (
        len(win.drive) == _DRIVE_PREFIX_LEN
        and win.drive[0].isascii()
        and win.drive[0].isalpha()
        and win.drive[1] == ":"
        and win.is_absolute()
    )
    is_posix_abs = value.startswith("/")
    if not (is_win_drive or is_posix_abs):
        return False
    return not _has_dotdot(value)


def _reject_json_constant(token: str) -> object:
    """Reject non-standard JSON numeric constants (NaN, Infinity, -Infinity)."""
    raise ValueError(f"non-standard JSON constant {token!r}")


def _normalized_rel_parts(value: str) -> tuple[str, ...]:
    """Case-folded path segments for a relative layout directory."""
    return tuple(part.casefold() for part in PureWindowsPath(value).parts)


def _check_non_overlapping_dirs(data_dir: str, install_dir: str) -> None:
    """Refuse ``data_dir`` equal to or inside ``install_dir`` (swap would wipe data)."""
    data_parts = _normalized_rel_parts(data_dir)
    install_parts = _normalized_rel_parts(install_dir)
    if (
        len(data_parts) >= len(install_parts)
        and data_parts[: len(install_parts)] == install_parts
    ):
        raise LayoutError("layout data_dir must not be equal to or inside install_dir")


@dataclass(frozen=True)
class TrayPaths:
    """Every file and folder a Windows tray uses under one %LOCALAPPDATA% root."""

    data_dir: Path
    install_dir: Path
    settings_file: Path
    #: Written by Quit; while it names the current sign-in, a starting tray exits at once.
    closed_file: Path
    executable: Path


@dataclass(frozen=True)
class TrayLayout:
    """Validated Windows tray layout values; caller-declared keys live in ``extras``."""

    version: str
    display_name: str
    job_name: str
    exe_name: str
    data_dir: str
    install_dir: str
    extras: Mapping[str, str]

    def __post_init__(self) -> None:
        """Validate every base field even when constructed directly."""
        _check_value("version", self.version, frozenset(), frozenset())
        _check_value("display_name", self.display_name, frozenset(), frozenset())
        _check_value("job_name", self.job_name, frozenset(), frozenset())
        _check_value("exe_name", self.exe_name, frozenset(), frozenset())
        _check_value("data_dir", self.data_dir, frozenset(), frozenset())
        _check_value("install_dir", self.install_dir, frozenset(), frozenset())
        _check_non_overlapping_dirs(self.data_dir, self.install_dir)

    def paths(self, local_app_data: Path) -> TrayPaths:
        """Derive all tray paths under *local_app_data*."""
        data = local_app_data / self.data_dir
        install = local_app_data / self.install_dir
        return TrayPaths(
            data_dir=data,
            install_dir=install,
            settings_file=data / "settings.json",
            closed_file=data / CLOSED_FILE_NAME,
            executable=install / self.exe_name,
        )


def _is_strict_int(value: object) -> TypeGuard[int]:
    """True only for an exact int (booleans are excluded)."""
    return isinstance(value, int) and not isinstance(value, bool)


def _read_object(path: Path) -> dict[str, object]:
    """Read one JSON object from *path* without following symlinks, or raise LayoutError."""
    try:
        raw = atomic_write.read_bytes_nofollow(path, max_bytes=MAX_LAYOUT_BYTES).data
        text = raw.decode("utf-8-sig")
    except (OSError, atomic_write.ReadRefused, UnicodeDecodeError) as error:
        raise LayoutError(f"cannot read the layout file: {error}") from error
    try:
        document = json.loads(text, parse_constant=_reject_json_constant)
    except (json.JSONDecodeError, ValueError, RecursionError) as error:
        raise LayoutError(f"the layout file is not JSON: {error}") from error
    if not isinstance(document, dict):
        raise LayoutError("the layout file must hold one JSON object")
    return document


def _check_keys(document: Mapping[str, object], expected: frozenset[str]) -> None:
    """Refuse missing or undeclared keys, naming every one."""
    missing = sorted(expected - document.keys())
    if missing:
        raise LayoutError(f"the layout file is missing key(s): {', '.join(missing)}")
    unknown = sorted(document.keys() - expected)
    if unknown:
        raise LayoutError(f"the layout file has unknown key(s): {', '.join(unknown)}")


def _is_non_relative_path(value: str) -> bool:
    """True when *value* is absolute, drive-prefixed, rooted, or tilde-prefixed."""
    win = PureWindowsPath(value)
    posix = PurePosixPath(value)
    return (
        win.is_absolute()
        or posix.is_absolute()
        or bool(win.drive)
        or value.startswith(("/", "\\", "~"))
    )


def _has_dotdot(value: str) -> bool:
    """True when *value* holds a ``..`` segment under POSIX or Windows separators."""
    return ".." in PureWindowsPath(value).parts or ".." in PurePosixPath(value).parts


def _check_path_value(key: str, value: str) -> None:
    """Validate one relative path key under ``%LOCALAPPDATA%``."""
    if _is_non_relative_path(value):
        raise LayoutError(
            f"layout key {key} must be relative to the local app data folder"
        )
    if _has_dotdot(value):
        raise LayoutError(f"layout key {key} must not hold a .. part")
    parts = PureWindowsPath(value).parts
    if not parts or not PurePosixPath(value).parts:
        raise LayoutError(f"layout key {key} must name a subfolder, not .")
    for part in parts:
        if not is_valid_windows_segment(part):
            raise LayoutError(
                f"layout key {key} contains an invalid Windows path segment: {part!r}"
            )


def _check_value(
    key: str,
    value: object,
    name_keys: frozenset[str],
    path_keys: frozenset[str],
) -> str:
    """Validate one layout value as a safe non-empty string."""
    if not isinstance(value, str):
        raise LayoutError(f"layout key {key} must be a string")
    if not value or has_unsafe_control(value):
        raise LayoutError(
            f"layout key {key} must be non-empty and free of control characters"
        )
    if key in _BASE_PATH_KEYS | path_keys:
        _check_path_value(key, value)
    if key in _BASE_NAME_KEYS | name_keys and not is_valid_windows_segment(value):
        raise LayoutError(f"layout key {key} must be one valid Windows path segment")
    if key == "display_name" and not is_valid_windows_segment(value):
        raise LayoutError(f"layout key {key} must be a valid Windows filename")
    if key == "job_name":
        try:
            os_schedule_gen.refuse_bad_name(value, what="job_name")
        except ValueError as error:
            raise LayoutError(str(error)) from error
    return value


def load_layout(
    path: Path,
    *,
    name_keys: frozenset[str] = frozenset(),
    path_keys: frozenset[str] = frozenset(),
) -> TrayLayout:
    """Read and validate the Windows tray layout file at *path*.

    :raises LayoutError: The file cannot be read or violates any key or path rule.
    """
    document = _read_object(path)
    _check_keys(document, BASE_KEYS | name_keys | path_keys)
    values = {
        key: _check_value(key, document[key], name_keys, path_keys)
        for key in sorted(document)
    }
    extras = {key: values.pop(key) for key in sorted(values.keys() - BASE_KEYS)}
    return TrayLayout(
        version=values["version"],
        display_name=values["display_name"],
        job_name=values["job_name"],
        exe_name=values["exe_name"],
        data_dir=values["data_dir"],
        install_dir=values["install_dir"],
        extras=MappingProxyType(extras),
    )


def _validate_pages(pages: object) -> None:
    """Validate the ``pages`` list of ``{name, path}`` string pairs."""
    if not isinstance(pages, Sequence) or isinstance(pages, (str, bytes)):
        raise LayoutError("settings key pages must be a list of page objects")
    for index, entry in enumerate(pages):
        if not isinstance(entry, Mapping):
            raise LayoutError(f"settings pages[{index}] must be an object")
        name = entry.get("name")
        page_path = entry.get("path")
        if not isinstance(name, str) or not isinstance(page_path, str):
            raise LayoutError(
                f"settings pages[{index}] must hold string name and path keys"
            )
        if not name.strip() or has_unsafe_control(name):
            raise LayoutError(
                f"settings pages[{index}].name must be non-empty without control chars"
            )
        if not is_absolute_local_path(page_path):
            raise LayoutError(
                f"settings pages[{index}].path must be an absolute local path"
            )


def _validate_icon_paths(settings: Mapping[str, object]) -> None:
    """Validate optional ``icon_small`` and ``icon_large`` absolute local paths."""
    has_small = "icon_small" in settings
    has_large = "icon_large" in settings
    if not has_small and not has_large:
        return
    if has_small != has_large:
        raise LayoutError(
            "settings icon_small and icon_large must both be set or both be omitted"
        )
    for key in ("icon_small", "icon_large"):
        value = settings[key]
        if not isinstance(value, str) or not is_absolute_local_path(value):
            raise LayoutError(f"settings key {key} must be an absolute local path")


def _validate_actions(settings: Mapping[str, object]) -> frozenset[str]:
    """Validate optional ``actions`` list via ``tk_actions`` and return action names."""
    try:
        return tk_actions.validate_actions(
            settings,
            is_absolute_local_path=is_absolute_local_path,
            has_unsafe_control=has_unsafe_control,
        )
    except ValueError as error:
        raise LayoutError(str(error)) from error


def _validate_left_click_action(
    settings: Mapping[str, object], action_names: frozenset[str]
) -> None:
    """Validate optional ``left_click_action`` matching an entry in ``actions``."""
    if "left_click_action" not in settings:
        return
    target = settings["left_click_action"]
    if not isinstance(target, str) or not target.strip() or has_unsafe_control(target):
        raise LayoutError(
            "settings left_click_action must be a non-empty string "
            "without control chars"
        )
    if target not in action_names:
        raise LayoutError(
            f"settings left_click_action {target!r} does not match any action name"
        )


def validate_settings(
    settings: Mapping[str, object], *, expected_job: str | None = None
) -> None:
    """Validate *settings* against the ``settings.json`` format 1 tray contract.

    Unknown extra keys are ignored per ``tray_contract.md``. When *expected_job* is
    given, ``settings["login_job"]`` must match it.

    :raises LayoutError: Any contract requirement is violated.
    """
    missing = sorted(SETTINGS_REQUIRED_KEYS - settings.keys())
    if missing:
        raise LayoutError(f"settings is missing key(s): {', '.join(missing)}")
    fmt = settings["format"]
    if not _is_strict_int(fmt) or fmt != SETTINGS_FORMAT:
        raise LayoutError(f"settings format must be integer {SETTINGS_FORMAT}")
    stale = settings["stale_after_minutes"]
    if not _is_strict_int(stale) or stale <= 0 or stale > MAX_STALE_MINUTES:
        raise LayoutError(
            "settings stale_after_minutes must be a positive 32-bit integer"
        )
    strings: dict[str, str] = {}
    for key in sorted(SETTINGS_STRING_KEYS):
        raw = settings[key]
        if not isinstance(raw, str) or not raw.strip() or has_unsafe_control(raw):
            raise LayoutError(
                f"settings key {key} must be a non-empty string without control chars"
            )
        strings[key] = raw
    python_exe = strings["python"]
    lower_py = python_exe.lower()
    if not is_absolute_local_path(python_exe) or lower_py.endswith((".bat", ".cmd")):
        raise LayoutError(
            "settings key python must be an absolute local executable path"
        )
    if not python_exe.startswith("/") and not lower_py.endswith(".exe"):
        raise LayoutError("settings key python must be an absolute local .exe path")
    for path_key in ("command", "tray_file"):
        if not is_absolute_local_path(strings[path_key]):
            raise LayoutError(f"settings key {path_key} must be an absolute local path")
    try:
        os_schedule_gen.refuse_bad_name(strings["login_job"], what="login_job")
    except ValueError as error:
        raise LayoutError(str(error)) from error
    _validate_pages(settings["pages"])
    _validate_icon_paths(settings)
    action_names = _validate_actions(settings)
    _validate_left_click_action(settings, action_names)
    if expected_job is not None and strings["login_job"] != expected_job:
        raise LayoutError(
            f"settings login_job {strings['login_job']!r} does not match "
            f"layout job_name {expected_job!r}"
        )
