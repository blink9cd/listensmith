"""Install, uninstall, and check a standalone Windows desktop PageApp.

On-demand Windows GUI apps backed by ``TrayKit.Shell`` do not register a Task Scheduler
logon job or poll a background tray process. `install_page_app` stages ``dotnet publish``
(renaming the executable to ``layout.exe_name`` via ``AssemblyName``), optionally builds
``app.ico`` with ``--make-ico``, swaps the staged folder into ``paths.install_dir``,
writes ``page-app.json`` atomically into ``paths.data_dir``, and creates the Start-menu
``.lnk`` shortcut targeting ``<exe> --page-app <page-app.json> <web_root>`` (plus
``--icon <icon_small>`` when icons are configured).

Entry point assumptions: imported with ``src/`` and the shared libraries on ``sys.path``
(arranged by ``tray_kit.py``).
"""

from __future__ import annotations

import json
import stat
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Final

import atomic_write
from status_report import (
    CANNOT_JUDGE,
    NEEDS_ATTENTION,
    Reason,
    Row,
    StatusReport,
)
from tk_install import (
    EXIT_OK,
    ICO_NAME,
    ICON_TIMEOUT_S,
    SETTINGS_MODE,
    TrayHost,
    _error,
    _publish_staged,
    _run_staged,
    _validate_dotnet_exe,
)
from tk_layout import LayoutError, TrayLayout, TrayPaths
from tk_shortcut import ShortcutError, has_link_under, shortcut_path
from tk_swap import (
    cleanup_backup,
    restore_backup,
    rmtree_no_junctions,
    swap_in,
    temp_sibling,
)

#: Settings filename stored under ``paths.data_dir`` for a standalone PageApp.
PAGE_APP_FILE: Final = "page-app.json"
#: CLI flags passed by the Start-menu shortcut to ``TrayKit.Shell``.
PAGE_APP_FLAG: Final = "--page-app"
ICON_FLAG: Final = "--icon"


def page_app_arguments(
    page_app_file: Path,
    web_root: Path,
    *,
    icon_small: Path | None = None,
) -> str:
    """Build the Windows command line launching ``--page-app`` for a Start-menu ``.lnk``."""
    argv = [PAGE_APP_FLAG, str(page_app_file), str(web_root)]
    if icon_small is not None:
        argv.extend([ICON_FLAG, str(icon_small)])
    return subprocess.list2cmdline(argv)


def _refuse_linked_paths(
    host: TrayHost, paths: TrayPaths, page_app_file: Path, lnk: Path
) -> None:
    """Refuse symlinks or reparse points on any target path or its ancestors."""
    for label, root, target in (
        ("page-app.json path", host.local_app_data, page_app_file),
        ("data_dir", host.local_app_data, paths.data_dir),
        ("install_dir", host.local_app_data, paths.install_dir),
        ("shortcut path", host.app_data, lnk),
    ):
        if has_link_under(root, target):
            raise LayoutError(
                f"{label} or an ancestor is a symbolic link or reparse point: {target}"
            )


def _preflight_page_app(
    host: TrayHost,
    layout: TrayLayout,
    paths: TrayPaths,
    page_app_settings: Mapping[str, object],
    *,
    web_root: Path,
    icon_small: Path | None,
    icon_large: Path | None,
) -> str:
    """Validate inputs before any write and return serialized ``page-app.json`` text."""
    _validate_dotnet_exe(host.dotnet_exe)
    if not host.shell_project.exists():
        raise LayoutError(f"shell project does not exist: {host.shell_project}")
    if not web_root.is_dir():
        raise LayoutError(f"web_root is not an existing directory: {web_root}")
    if (icon_small is None) != (icon_large is None):
        raise LayoutError("icon_small and icon_large must both be set or both omitted")
    if icon_small is not None and icon_large is not None:
        if not icon_small.is_file():
            raise LayoutError(f"icon_small does not exist: {icon_small}")
        if not icon_large.is_file():
            raise LayoutError(f"icon_large does not exist: {icon_large}")
    page_app_file = paths.data_dir / PAGE_APP_FILE
    lnk = shortcut_path(host.app_data, layout.display_name)
    _refuse_linked_paths(host, paths, page_app_file, lnk)
    return json.dumps(dict(page_app_settings), indent=2, allow_nan=False) + "\n"


def _stage_page_app_icon(
    host: TrayHost,
    layout: TrayLayout,
    staging: Path,
    icon_small: Path | None,
    icon_large: Path | None,
) -> None:
    """Build staged ``app.ico`` via ``--make-ico`` when icon paths are provided."""
    if icon_small is None or icon_large is None:
        return
    argv = [
        str(staging / layout.exe_name),
        "--make-ico",
        str(icon_small),
        str(icon_large),
        str(staging / ICO_NAME),
    ]
    _run_staged(host, argv, ICON_TIMEOUT_S, "--make-ico")


def _commit_page_app(
    host: TrayHost,
    layout: TrayLayout,
    paths: TrayPaths,
    payload: str,
    *,
    web_root: Path,
    icon_small: Path | None,
) -> str | None:
    """Write ``page-app.json`` and the Start-menu shortcut; return error text or None."""
    page_app_file = paths.data_dir / PAGE_APP_FILE
    lnk = shortcut_path(host.app_data, layout.display_name)
    prev_bytes: bytes | None = None
    try:
        _refuse_linked_paths(host, paths, page_app_file, lnk)
        paths.data_dir.mkdir(parents=True, exist_ok=True)
        try:
            prev_bytes = atomic_write.read_bytes_nofollow(
                page_app_file, max_bytes=1 << 20
            ).data
        except FileNotFoundError:
            prev_bytes = None
        atomic_write.replace_text(page_app_file, payload, mode=SETTINGS_MODE)
    except (LayoutError, OSError) as error:
        return f"could not write {PAGE_APP_FILE}: {error}"

    icon_path = paths.install_dir / ICO_NAME if icon_small is not None else None
    try:
        _refuse_linked_paths(host, paths, page_app_file, lnk)
        host.write_shortcut(
            lnk_path=lnk,
            target=paths.executable,
            working_dir=paths.data_dir,
            app_id=layout.job_name,
            description=layout.display_name,
            arguments=page_app_arguments(
                page_app_file, web_root, icon_small=icon_small
            ),
            icon_path=icon_path,
        )
    except (LayoutError, ShortcutError, OSError) as error:
        try:
            if prev_bytes is not None:
                atomic_write.replace_bytes(
                    page_app_file, prev_bytes, mode=SETTINGS_MODE
                )
            else:
                page_app_file.unlink(missing_ok=True)
        except OSError:  # pragma: no cover - best-effort rollback
            pass
        return f"could not write Start-menu shortcut: {error}"
    return None


def install_page_app(
    host: TrayHost,
    layout: TrayLayout,
    page_app_settings: Mapping[str, object],
    *,
    web_root: Path,
    icon_small: Path | None = None,
    icon_large: Path | None = None,
) -> int:
    """Publish, swap in, write ``page-app.json``, and create the Start-menu shortcut.

    Returns 0 on success and 2 on any preflight refusal, publish, icon, swap, settings,
    or shortcut failure.
    """
    paths = layout.paths(host.local_app_data)
    try:
        payload = _preflight_page_app(
            host,
            layout,
            paths,
            page_app_settings,
            web_root=web_root,
            icon_small=icon_small,
            icon_large=icon_large,
        )
    except (LayoutError, OSError, TypeError, ValueError) as error:
        return _error(host, error)

    try:
        paths.install_dir.parent.mkdir(parents=True, exist_ok=True)
        staging = temp_sibling(paths.install_dir, "staging")
        staging.mkdir()
    except OSError as error:
        return _error(host, f"could not create staging folder: {error}")

    page_app_file = paths.data_dir / PAGE_APP_FILE
    lnk = shortcut_path(host.app_data, layout.display_name)
    try:
        try:
            _publish_staged(host, layout, staging)
            _stage_page_app_icon(host, layout, staging, icon_small, icon_large)
        except RuntimeError as error:
            return _error(host, error)
        try:
            _refuse_linked_paths(host, paths, page_app_file, lnk)
            backup = swap_in(
                staging,
                paths.install_dir,
                host.err,
                clock=host.clock,
                sleep=host.sleep,
            )
        except (LayoutError, OSError) as error:
            return _error(host, f"could not swap staged app into place: {error}")
        failure = _commit_page_app(
            host,
            layout,
            paths,
            payload,
            web_root=web_root,
            icon_small=icon_small,
        )
        if failure is None:
            cleanup_backup(backup, host.err, clock=host.clock, sleep=host.sleep)
        else:
            if backup is not None:
                restore_backup(backup, paths.install_dir, host.err)
            return _error(host, failure)
    finally:
        if staging.exists():
            try:
                rmtree_no_junctions(staging)
            except OSError:  # pragma: no cover - best-effort staging cleanup
                pass

    print(f"{layout.display_name}: installed", file=host.out)
    return EXIT_OK


def uninstall_page_app(host: TrayHost, layout: TrayLayout) -> int:
    """Remove the Start-menu shortcut, install folder, and ``page-app.json``.

    Keeps ``paths.data_dir`` and any other user files intact. Returns 0 on success and
    2 on refusal or failure.
    """
    paths = layout.paths(host.local_app_data)
    page_app_file = paths.data_dir / PAGE_APP_FILE
    lnk = shortcut_path(host.app_data, layout.display_name)
    try:
        _refuse_linked_paths(host, paths, page_app_file, lnk)
        host.remove_shortcut(lnk)
        if paths.install_dir.exists():
            rmtree_no_junctions(paths.install_dir)
        page_app_file.unlink(missing_ok=True)
    except (LayoutError, ShortcutError, OSError) as error:
        return _error(host, error)
    print(f"{layout.display_name}: uninstalled", file=host.out)
    return EXIT_OK


def _check_regular_file(
    root: Path, path: Path, label: str, noun: str
) -> tuple[Row, Reason | None]:
    """Verify *path* and its ancestors under *root* are plain, non-link paths."""
    try:
        if has_link_under(root, path):
            return (label, "invalid"), Reason(
                NEEDS_ATTENTION,
                f"{noun} or an ancestor is a symbolic link or reparse point: {path}",
            )
        info = path.lstat()
    except FileNotFoundError:
        return (label, "missing"), Reason(NEEDS_ATTENTION, f"{noun} is missing: {path}")
    except OSError as error:
        return (label, "unreadable"), Reason(
            CANNOT_JUDGE, f"cannot inspect {noun}: {error}"
        )
    if not stat.S_ISREG(info.st_mode):
        return (label, "invalid"), Reason(
            NEEDS_ATTENTION, f"{noun} is not a regular file: {path}"
        )
    return (label, "present"), None


def check_page_app(host: TrayHost, layout: TrayLayout) -> StatusReport:
    """Compose a StatusReport for a standalone PageApp's executable, settings, shortcut."""
    paths = layout.paths(host.local_app_data)
    page_app_file = paths.data_dir / PAGE_APP_FILE
    lnk = shortcut_path(host.app_data, layout.display_name)
    rows: list[Row] = []
    reasons: list[Reason] = []
    for row, reason in (
        _check_regular_file(host.local_app_data, paths.executable, "app", "the app"),
        _check_regular_file(
            host.local_app_data, page_app_file, PAGE_APP_FILE, PAGE_APP_FILE
        ),
        _check_regular_file(host.app_data, lnk, "shortcut", "Start-menu shortcut"),
    ):
        rows.append(row)
        if reason is not None:
            reasons.append(reason)
    return StatusReport(layout.display_name, tuple(rows), tuple(reasons))
