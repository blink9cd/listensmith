"""Swap a staged tray folder into place, keeping the old one until the update is safe.

`tk_install` renames the previous install aside with `swap_in`, then either removes it with
`cleanup_backup` or puts it back with `restore_backup` when a later step fails.
`clear_closed_record`, shared with `tk_switch`, deletes the record a Quit left.

Entry point assumptions: imported with ``src/`` and ``atomic_write`` on ``sys.path``
(arranged by ``tray_kit.py``).
"""

from __future__ import annotations

import os
import secrets
import stat
import sys
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Final, TextIO

import atomic_write
from tk_layout import LayoutError, TrayPaths
from tk_shortcut import has_link_under, is_link_if_present

#: Random hex byte count for staging and backup folder names (64-bit suffix).
_TEMP_TOKEN_BYTES: Final = 8
#: How long a step that Windows refuses is tried again, and the wait between tries. Task
#: Scheduler reports a tray ended about a second before its folder can be renamed, and its
#: program file can stay undeletable a moment longer.
HELD_DEADLINE_S: Final = 10.0
_HELD_WAIT_S: Final = 0.25


def temp_sibling(install_dir: Path, label: str) -> Path:
    """A fresh hidden folder path beside *install_dir*, named for its *label*."""
    token = secrets.token_hex(_TEMP_TOKEN_BYTES)
    return install_dir.parent / f".{install_dir.name}.{label}-{token}"


def rmtree_no_junctions(path: Path) -> None:
    """Remove *path* recursively without ever descending into symlinks or junctions."""
    info = path.lstat()
    attrs: int = getattr(info, "st_file_attributes", 0)
    if atomic_write.is_link_like(info.st_mode, attrs):
        is_dir_link = sys.platform == "win32" and (
            stat.S_ISDIR(info.st_mode)
            or bool(attrs & getattr(stat, "FILE_ATTRIBUTE_DIRECTORY", 0))
        )
        if is_dir_link:
            path.rmdir()
        else:
            path.unlink()
        return
    if not stat.S_ISDIR(info.st_mode):
        path.unlink()
        return
    with os.scandir(path) as entries:
        for entry in entries:
            rmtree_no_junctions(Path(entry.path))
    path.rmdir()


def restore_backup(backup: Path, install_dir: Path, err: TextIO) -> None:
    """Restore *backup* to *install_dir* after a failed cutover, logging any error."""
    try:
        if install_dir.exists() and not is_link_if_present(install_dir):
            rmtree_no_junctions(install_dir)
        backup.rename(install_dir)
    except OSError as rollback_error:
        print(
            f"WARNING: could not restore previous install backup {backup}: "
            f"{rollback_error}",
            file=err,
        )


def _when_free(
    step: Callable[[], object],
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> None:
    """Do *step*, trying again while Windows refuses, up to ``HELD_DEADLINE_S``."""
    deadline = clock() + HELD_DEADLINE_S
    while True:
        try:
            step()
            return
        except PermissionError:
            if clock() >= deadline:
                raise
        sleep(_HELD_WAIT_S)


def swap_in(
    staging: Path,
    install_dir: Path,
    err: TextIO,
    *,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> Path | None:
    """Rename an existing *install_dir* aside and move *staging* in; return backup path."""
    backup: Path | None = None
    if install_dir.exists():
        backup = temp_sibling(install_dir, "old")
        _when_free(partial(install_dir.rename, backup), clock, sleep)
    try:
        _when_free(partial(staging.rename, install_dir), clock, sleep)
    except BaseException:  # Ctrl-C during the wait must not strand the old copy either.
        if backup is not None:
            restore_backup(backup, install_dir, err)
        raise
    return backup


def cleanup_backup(
    backup: Path | None,
    err: TextIO,
    *,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> None:
    """Remove *backup* after cutover succeeds, logging a warning if locked."""
    if backup is None:
        return
    try:
        _when_free(partial(rmtree_no_junctions, backup), clock, sleep)
    except OSError as error:
        print(
            f"WARNING: could not remove previous install backup {backup}: {error}",
            file=err,
        )


def clear_closed_record(local_app_data: Path, paths: TrayPaths) -> None:
    """Delete the record that keeps a closed tray closed, so the next start shows it.

    A missing record is fine. The path itself is removed, never a link's target.

    :raises LayoutError: The data folder or an ancestor is a link.
    :raises OSError: The record is there and cannot be deleted.
    """
    if has_link_under(local_app_data, paths.data_dir):
        raise LayoutError(
            f"data_dir or an ancestor is a symbolic link or reparse point: "
            f"{paths.data_dir}"
        )
    paths.closed_file.unlink(missing_ok=True)


def snapshot_file(path: Path, *, max_bytes: int = 1 << 20) -> bytes | None:
    """Read *path* without following links before replacing it, or None if absent."""
    try:
        return atomic_write.read_bytes_nofollow(path, max_bytes=max_bytes).data
    except FileNotFoundError:
        return None


def restore_file(path: Path, previous: bytes | None, *, mode: int) -> None:
    """Best-effort restore of *path* to *previous* bytes (or unlink if it was absent)."""
    try:
        if previous is not None:
            atomic_write.replace_bytes(path, previous, mode=mode)
        else:
            path.unlink(missing_ok=True)
    except OSError:  # pragma: no cover - best-effort rollback
        pass
