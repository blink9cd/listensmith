"""Configuration builders and shared path constants for ListenSmith's Windows tray.

Builds format-1 `settings.json` (with `left_click_action`, `page_app`, `open_url`, and
`command` actions), `page-app.json` (pinning all backend actions), and the
5-minute `local.listensmith.tray-check` Task Scheduler `JobSpec`.

Entry point assumptions: imported by `tray.py` and sibling `ls_tray_*` modules after
`tray.py` has put `src/` and shared workspace libraries on `sys.path`.
"""

from __future__ import annotations

import json
import sys
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Final

import agent_scheduler
import atomic_write
import tray_kit
import wa_swap

#: Resolved paths derived from this module's own location.
TRAY_DIR: Final = Path(__file__).resolve().parents[1]
TRAY_SCRIPT: Final = TRAY_DIR / "tray.py"
LISTENS_ROOT: Final = TRAY_DIR.parent
DISPATCHER_SCRIPT: Final = LISTENS_ROOT / "listensmith.py"
CONTRACT_SCRIPT: Final = LISTENS_ROOT / "contract" / "contract.py"
LAYOUT_FILE: Final = TRAY_DIR / "layout.json"
WEB_ROOT: Final = (TRAY_DIR / "web").resolve()
ICON_DIR: Final = (TRAY_DIR / "icon").resolve()

#: SVG icon filenames produced by `projects/listensmith/icons/` ("tray" target).
ICON_SMALL_NAME: Final = "app-icon-small.svg"
ICON_LARGE_NAME: Final = "app-icon.svg"

#: Scheduled check task identity and cadence.
CHECK_JOB_NAME: Final = "local.listensmith.tray-check"
CHECK_JOB_DESCRIPTION: Final = (
    "ListenSmith tray status check and unknown-player notifier"
)
CHECK_INTERVAL_MINUTES: Final = 5

#: Filenames stored inside the tray's data directory.
TRAY_FILE_NAME: Final = "tray.json"
NOTIFIED_FILE_NAME: Final = "notified-players.json"
PAGE_APP_NAME: Final = "page-app.json"

#: Contract constants for `settings.json`, `tray.json`, and `page-app.json`.
SETTINGS_FORMAT: Final = 1
ATTENTION_KEY: Final = "items"
STALE_AFTER_MINUTES: Final = 15
PAGE_APP_SLUG: Final = "listensmith"
PAGE_APP_DISPLAY_NAME: Final = "ListenSmith"
OPEN_FILE_EXTENSIONS: Final[tuple[str, ...]] = (".html",)
CHECK_ACTION_TIMEOUT_S: Final = 60

#: Tray menu action names (kept as constants so `left_click_action` never drifts).
LEFT_CLICK_ACTION: Final = "Open ListenSmith\u2026"
OPEN_LIVE_ACTION: Final = "Open Live Page"
CHECK_NOW_ACTION: Final = "Check status now"

#: Default loopback relay port matching `projects/listensmith/contract/`.
DEFAULT_RELAY_PORT: Final = 47832
MAX_RELAY_TOML_BYTES: Final = 64 * 1024
_MIN_PORT: Final = 1
_MAX_PORT: Final = 65535

#: Pinned `page-app.json` backend action table: name -> (timeout_seconds, cancelable).
ACTION_SPECS: Final[Mapping[str, tuple[int, bool]]] = {
    "now-playing": (10, False),
    "lyrics-offset": (15, False),
    "lyrics-never-search": (15, False),
    "get-state": (75, False),
    "allow-player": (75, False),
    "ignore-player": (75, False),
    "remove-player": (75, False),
    "save-device": (75, False),
    "service-action": (375, True),
    "store-export": (180, True),
    "store-import": (225, True),
    "run-recap": (120, False),
    "store-recent": (60, False),
    "store-amend": (30, False),
    "store-ignore": (30, False),
    "store-undo": (30, False),
    "store-validate": (30, False),
    "ln-review": (30, False),
    "ln-override": (120, False),
    "ln-bulk": (660, True),
    "ln-watch-once": (240, True),
    "ln-fetch": (120, True),
    "ln-list": (30, False),
    "ln-show": (30, False),
}


def is_unc_path(raw: str) -> bool:
    r"""Return True if *raw* starts with a UNC prefix (`\\` or `//`)."""
    return raw.startswith(("\\\\", "//"))


def has_link_component(path: Path) -> bool:
    """Return True if *path* or any non-root ancestor is a symlink or reparse point."""
    current = path
    while current.parent != current:
        if wa_swap.is_link_if_present(current):
            return True
        current = current.parent
    return False


def read_relay_port(home: Path) -> int:
    """Return the configured relay port from `~/.config/listensmith/relay.toml`, or default."""
    config_path = home / ".config" / "listensmith" / "relay.toml"
    try:
        raw = atomic_write.read_bytes_nofollow(
            config_path, max_bytes=MAX_RELAY_TOML_BYTES
        ).data
        parsed = tomllib.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return DEFAULT_RELAY_PORT
    port = parsed.get("port")
    if (
        isinstance(port, int)
        and not isinstance(port, bool)
        and _MIN_PORT <= port <= _MAX_PORT
    ):
        return port
    return DEFAULT_RELAY_PORT


def relay_base_url(home: Path) -> str:
    """Return the loopback relay URL (`http://127.0.0.1:<port>`) for *home*."""
    return f"http://127.0.0.1:{read_relay_port(home)}"


def build_settings(
    layout: tray_kit.TrayLayout,
    data_dir: Path,
    *,
    relay_url: str,
    interpreter: str = sys.executable,
) -> dict[str, object]:
    """Build the format-1 `settings.json` document for ListenSmith's Windows tray."""
    return {
        "format": SETTINGS_FORMAT,
        "display_name": layout.display_name,
        "version": layout.version,
        "python": interpreter,
        "command": str(TRAY_SCRIPT),
        "tray_file": str(data_dir / TRAY_FILE_NAME),
        "attention_key": ATTENTION_KEY,
        "stale_after_minutes": STALE_AFTER_MINUTES,
        "pages": [],
        "left_click_action": LEFT_CLICK_ACTION,
        "actions": [
            {
                "name": LEFT_CLICK_ACTION,
                "kind": "page_app",
                "settings_path": str(data_dir / PAGE_APP_NAME),
                "web_root": str(WEB_ROOT),
            },
            {
                "name": OPEN_LIVE_ACTION,
                "kind": "open_url",
                "url": relay_url,
            },
            {
                "name": CHECK_NOW_ACTION,
                "kind": "command",
                "command": str(TRAY_SCRIPT),
                "args": ["--mode", "check"],
                "busy_label": "Checking status\u2026",
                "timeout_seconds": CHECK_ACTION_TIMEOUT_S,
            },
        ],
        "login_job": layout.job_name,
        "icon_small": str(ICON_DIR / ICON_SMALL_NAME),
        "icon_large": str(ICON_DIR / ICON_LARGE_NAME),
    }


def build_page_app_settings(
    *,
    interpreter: str = sys.executable,
) -> dict[str, object]:
    """Build the `page-app.json` payload matching `TrayKit.Core.PageAppSettingsReader`."""
    script_text = str(TRAY_SCRIPT)
    actions: dict[str, dict[str, object]] = {
        name: {
            "command": [
                "{python}",
                script_text,
                "--mode",
                "action",
                "--action",
                name,
                "--request",
                "{request}",
            ],
            "timeout_seconds": timeout_s,
            "cancelable": cancelable,
        }
        for name, (timeout_s, cancelable) in ACTION_SPECS.items()
    }
    return {
        "name": PAGE_APP_SLUG,
        "display_name": PAGE_APP_DISPLAY_NAME,
        "python": interpreter,
        "open_file_extensions": list(OPEN_FILE_EXTENSIONS),
        "actions": actions,
    }


def write_page_app_settings(
    path: Path,
    *,
    interpreter: str = sys.executable,
) -> Path:
    """Atomically write `page-app.json` to *path* and return *path*."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = build_page_app_settings(interpreter=interpreter)
    atomic_write.replace_text(path, json.dumps(payload, indent=2) + "\n")
    return path


def check_job_spec(pythonw: str) -> agent_scheduler.JobSpec:
    """Build the 5-minute `local.listensmith.tray-check` Task Scheduler `JobSpec`."""
    return agent_scheduler.JobSpec(
        name=CHECK_JOB_NAME,
        program=pythonw,
        arguments=(str(TRAY_SCRIPT), "--mode", "check"),
        description=CHECK_JOB_DESCRIPTION,
        schedule=agent_scheduler.os_schedule_gen.IntervalSchedule(
            minutes=CHECK_INTERVAL_MINUTES
        ),
        at_login=True,
        keep_running=False,
        working_directory=str(TRAY_DIR),
    )
