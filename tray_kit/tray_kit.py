"""tray_kit: the shared Python half behind a Windows tray's layout, install, status, switch.

The Windows counterpart of ``menubar_kit`` on macOS. Importing this module puts ``src/``
and the sibling shared libraries on ``sys.path`` and re-exports the public API each
tool's own ``tray.py`` calls: `BASE_KEYS`, `LIBRARIES`, `SRC_DIR`, `LayoutError`,
`StatusReport`, `TrayHost`, `TrayLayout`, `TrayPaths`, `check_page_app`, `check_tray`,
`install_page_app`, `install_tray`, `load_layout`, `page_app_arguments`, `real_host`,
`shortcut_path`, `switch_login`, `uninstall_page_app`, `uninstall_tray`, and
`validate_settings`. It has no command line of its own.

Entry point assumptions: imported only, with this folder on ``sys.path``.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Final

#: The kit's modules' folder, beside this file.
SRC_DIR: Final = Path(__file__).resolve().parent / "src"
sys.path.insert(0, str(SRC_DIR))

#: Sibling libraries the kit's modules import directly.
LIBRARIES: Final = (
    "agent_scheduler",
    "atomic_write",
    "bounded_run",
    "os_schedule_gen",
    "schtasks_agent",
    "status_report",
)
#: Bounded upward search depth: this folder and its parent (utilities/ or export root).
_ANCESTORS_SEARCHED: Final = 2


def _nearest_library(name: str, start: Path) -> Path | None:
    """The nearest folder above *start* holding ``<name>.py``, if any."""
    for ancestor in list(start.parents)[:_ANCESTORS_SEARCHED]:
        folder = ancestor / name
        if (folder / f"{name}.py").is_file():
            return folder
    return None


sys.path += [
    str(folder)
    for name in LIBRARIES
    for folder in [_nearest_library(name, Path(__file__).resolve())]
    if folder is not None
]

from status_report import StatusReport as StatusReport  # noqa: E402 - after bootstrap
from tk_install import (  # noqa: E402 - after bootstrap
    TrayHost as TrayHost,
    install_tray as install_tray,
    real_host as real_host,
    uninstall_tray as uninstall_tray,
)
from tk_layout import (  # noqa: E402 - after bootstrap
    BASE_KEYS as BASE_KEYS,
    LayoutError as LayoutError,
    TrayLayout as TrayLayout,
    TrayPaths as TrayPaths,
    load_layout as load_layout,
    validate_settings as validate_settings,
)
from tk_page_app import (  # noqa: E402 - after bootstrap
    check_page_app as check_page_app,
    install_page_app as install_page_app,
    page_app_arguments as page_app_arguments,
    uninstall_page_app as uninstall_page_app,
)
from tk_shortcut import shortcut_path as shortcut_path  # noqa: E402 - after bootstrap
from tk_status import check_tray as check_tray  # noqa: E402 - after bootstrap
from tk_switch import switch_login as switch_login  # noqa: E402 - after bootstrap

__all__ = [
    "BASE_KEYS",
    "LIBRARIES",
    "SRC_DIR",
    "LayoutError",
    "StatusReport",
    "TrayHost",
    "TrayLayout",
    "TrayPaths",
    "check_page_app",
    "check_tray",
    "install_page_app",
    "install_tray",
    "load_layout",
    "page_app_arguments",
    "real_host",
    "shortcut_path",
    "switch_login",
    "uninstall_page_app",
    "uninstall_tray",
    "validate_settings",
]
