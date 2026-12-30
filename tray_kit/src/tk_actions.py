"""Validation for optional declarative ``actions`` in ``settings.json``.

Supports ``command``, ``open``, ``open_url``, and ``page_app`` action entries per
``tray_contract.md``, plus external URL validation shared with the C# ``UrlGuard``.
Refusals raise ``ValueError``, which ``tk_layout`` wraps as ``LayoutError``.

Entry point assumptions: imported with ``src/`` on ``sys.path`` (arranged by ``tray_kit.py``).
"""

from __future__ import annotations

import re
import urllib.parse
from collections.abc import Callable, Mapping
from typing import Final, TypeGuard

MAX_EXTERNAL_URL_LENGTH: Final = 2048
_LOOPBACK_HTTP_HOSTS: Final[frozenset[str]] = frozenset({"127.0.0.1", "localhost"})
_BIDI_CONTROLS: Final[frozenset[str]] = frozenset(
    {
        "\u061c",
        "\u200e",
        "\u200f",
        "\u202a",
        "\u202b",
        "\u202c",
        "\u202d",
        "\u202e",
        "\u2066",
        "\u2067",
        "\u2068",
        "\u2069",
    }
)


def _has_unsafe_control(value: str) -> bool:
    """True when *value* contains any C0, DEL, C1, or Unicode bidi control char."""
    for ch in value:
        code = ord(ch)
        if code < 0x20 or code == 0x7F or 0x80 <= code <= 0x9F or ch in _BIDI_CONTROLS:
            return True
    return False


def is_allowed_external_url(url: str) -> bool:
    """Return True when *url* is an allowlisted external URL.

    Allows ``https://`` URLs with a non-empty host and ``http://`` URLs targeting
    ``127.0.0.1`` or ``localhost`` (case-insensitive), rejecting userinfo, control
    characters, surrounding whitespace, invalid ports, and URLs longer than 2048 chars.
    """
    if (
        not url
        or len(url) > MAX_EXTERNAL_URL_LENGTH
        or url[0].isspace()
        or url[-1].isspace()
        or _has_unsafe_control(url)
    ):
        return False
    parsed = urllib.parse.urlsplit(url)
    if "@" in parsed.netloc:
        return False
    try:
        _ = parsed.port
    except ValueError:
        return False
    host = parsed.hostname
    if not host:
        return False
    scheme = parsed.scheme.lower()
    if scheme == "https":
        return True
    if scheme == "http":
        return host in _LOOPBACK_HTTP_HOSTS
    return False


_ACTION_GROUPS = frozenset({"primary", "settings"})
_FRAGMENT_RE = re.compile(r"#[A-Za-z0-9_-]{1,63}")


def _is_strict_int(value: object) -> TypeGuard[int]:
    """True only for an exact int (booleans are excluded)."""
    return isinstance(value, int) and not isinstance(value, bool)


def _is_safe_text(
    value: object, has_unsafe_control: Callable[[str], bool]
) -> TypeGuard[str]:
    """True when *value* is a non-empty string free of unsafe control characters."""
    return (
        isinstance(value, str) and bool(value.strip()) and not has_unsafe_control(value)
    )


def _validate_command_action(
    index: int,
    entry: Mapping[str, object],
    *,
    is_absolute_local_path: Callable[[str], bool],
    has_unsafe_control: Callable[[str], bool],
) -> None:
    """Validate one ``kind == 'command'`` action object."""
    cmd = entry.get("command")
    if not isinstance(cmd, str) or not is_absolute_local_path(cmd):
        raise ValueError(
            f"settings actions[{index}].command must be an absolute local path"
        )
    if "args" in entry:
        args = entry["args"]
        if not isinstance(args, list) or any(
            not isinstance(a, str) or has_unsafe_control(a) for a in args
        ):
            raise ValueError(
                f"settings actions[{index}].args must be a list of safe strings"
            )
    if "timeout_seconds" in entry:
        timeout = entry["timeout_seconds"]
        if not _is_strict_int(timeout) or timeout <= 0:
            raise ValueError(
                f"settings actions[{index}].timeout_seconds must be a positive int"
            )
    if "busy_label" in entry and not _is_safe_text(
        entry["busy_label"], has_unsafe_control
    ):
        raise ValueError(
            f"settings actions[{index}].busy_label must be non-empty safe text"
        )
    has_check_file = "check_file" in entry
    has_check_key = "check_key" in entry
    if has_check_file != has_check_key:
        raise ValueError(
            f"settings actions[{index}].check_file and check_key "
            "must both be set or both be omitted"
        )
    if has_check_file:
        check_file = entry["check_file"]
        if not isinstance(check_file, str) or not is_absolute_local_path(check_file):
            raise ValueError(
                f"settings actions[{index}].check_file must be an absolute local path"
            )
        if not _is_safe_text(entry["check_key"], has_unsafe_control):
            raise ValueError(
                f"settings actions[{index}].check_key must be non-empty safe text"
            )


def _validate_page_app_action(
    index: int,
    entry: Mapping[str, object],
    *,
    is_absolute_local_path: Callable[[str], bool],
) -> None:
    """Validate one ``kind == 'page_app'`` action object."""
    for key in ("settings_path", "web_root"):
        target = entry.get(key)
        if not isinstance(target, str) or not is_absolute_local_path(target):
            raise ValueError(
                f"settings actions[{index}].{key} must be an absolute local path"
            )
    if "fragment" in entry:
        fragment = entry["fragment"]
        if not isinstance(fragment, str) or _FRAGMENT_RE.fullmatch(fragment) is None:
            raise ValueError(
                f"settings actions[{index}].fragment must match "
                "^#[A-Za-z0-9_-]{1,63}$"
            )


def validate_actions(
    settings: Mapping[str, object],
    *,
    is_absolute_local_path: Callable[[str], bool],
    has_unsafe_control: Callable[[str], bool],
) -> frozenset[str]:
    """Validate optional ``actions`` list and return the set of validated action names.

    Supports ``command``, ``open``, ``open_url``, and ``page_app`` items.

    :raises ValueError: Any action entry violates the ``tray_contract.md`` schema.
    """
    if "actions" not in settings:
        return frozenset()
    actions = settings["actions"]
    if not isinstance(actions, list):
        raise ValueError("settings actions must be a list")
    names: set[str] = set()
    for index, entry in enumerate(actions):
        if not isinstance(entry, Mapping):
            raise ValueError(f"settings actions[{index}] must be an object")
        name = entry.get("name")
        if not _is_safe_text(name, has_unsafe_control):
            raise ValueError(
                f"settings actions[{index}].name must be non-empty safe text"
            )
        if name in names:
            raise ValueError(f"duplicate settings actions[{index}].name: {name!r}")
        if "group" in entry:
            group = entry["group"]
            if not isinstance(group, str) or group not in _ACTION_GROUPS:
                raise ValueError(
                    f"settings actions[{index}].group must be 'primary' or 'settings'"
                )
        kind = entry.get("kind")
        if kind == "command":
            _validate_command_action(
                index,
                entry,
                is_absolute_local_path=is_absolute_local_path,
                has_unsafe_control=has_unsafe_control,
            )
        elif kind == "open":
            target = entry.get("path")
            if not isinstance(target, str) or not is_absolute_local_path(target):
                raise ValueError(
                    f"settings actions[{index}].path must be an absolute local path"
                )
        elif kind == "open_url":
            url = entry.get("url")
            if not isinstance(url, str) or not is_allowed_external_url(url):
                raise ValueError(
                    f"settings actions[{index}].url must be an allowed external URL"
                )
        elif kind == "page_app":
            _validate_page_app_action(
                index,
                entry,
                is_absolute_local_path=is_absolute_local_path,
            )
        else:
            raise ValueError(
                f"settings actions[{index}].kind must be "
                "'command', 'open', 'open_url', or 'page_app'"
            )
        names.add(name)
    return frozenset(names)
