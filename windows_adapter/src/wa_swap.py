"""Filesystem symlink-guard and atomic-swap helpers for ``wa_win_agent``.

Refuses symbolic links and Windows reparse points before modifying install folders,
removes trees without descending into junctions, and swaps a staged publish folder
into place with a sibling ``.prev`` backup and bounded retry for Windows handle locks.

Entry point assumptions: imported by ``wa_win_agent`` after ``atomic_write`` is on
``sys.path``.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path
from typing import Final, TextIO

import atomic_write

#: Retry window for Windows file-handle release right after ``schtasks /End``.
HELD_DEADLINE_S: Final = 10.0
_HELD_WAIT_S: Final = 0.25
#: macOS read-only root symlinks (``/var`` -> ``private/var``, etc.) stopped before.
_SYSTEM_ROOT_LINKS: Final = frozenset({"/var", "/tmp", "/etc"})


def is_link_if_present(path: Path) -> bool:
    """Return True if ``path`` exists and is a symlink or Windows reparse point."""
    try:
        info = path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    return atomic_write.is_link_like(
        info.st_mode, getattr(info, "st_file_attributes", 0)
    )


def has_linked_path(path: Path, *, under: Path | None = None) -> bool:
    """Return True if ``path`` has ``..`` segments or a linked/reparse ancestor.

    Refuses raw ``..`` segments in ``path`` (or ``under``) before normalizing with
    ``os.path.normpath`` so ``<symlink>/..`` cannot bypass symlink detection. Walks
    upward from ``path.parent`` through missing and existing ancestors, stopping
    before inspecting ``under`` when ``path`` lies beneath it, or at the OS root /
    macOS system-link boundary otherwise.
    """
    if ".." in path.parts or (under is not None and ".." in under.parts):
        return True
    norm_path = Path(os.path.normpath(path))
    if is_link_if_present(norm_path):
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
        if is_link_if_present(current):
            return True
        current = current.parent


def refuse_linked_paths(paths: Sequence[Path]) -> str | None:
    """Return an error message if any path in ``paths`` is a link or reparse point."""
    for candidate in paths:
        if is_link_if_present(candidate):
            return (
                f"{candidate} is a symbolic link or reparse point; refusing to use it"
            )
    return None


def rmtree_no_junctions(path: Path) -> None:
    """Remove ``path`` recursively without descending into symlinks or junctions."""
    info = path.lstat()
    if atomic_write.is_link_like(
        info.st_mode, getattr(info, "st_file_attributes", 0)
    ) or not stat.S_ISDIR(info.st_mode):
        path.unlink()
        return
    with os.scandir(path) as entries:
        for entry in entries:
            rmtree_no_junctions(Path(entry.path))
    path.rmdir()


def when_free(
    step: Callable[[], object],
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> None:
    """Run ``step``, retrying ``PermissionError`` until ``HELD_DEADLINE_S``."""
    deadline = clock() + HELD_DEADLINE_S
    while True:
        try:
            step()
            return
        except PermissionError:
            if clock() >= deadline:
                raise
        sleep(_HELD_WAIT_S)


def restore_backup(backup: Path, install_dir: Path, err: TextIO) -> None:
    """Restore ``backup`` to ``install_dir`` after a failed cutover."""
    try:
        if os.path.lexists(install_dir) and not is_link_if_present(install_dir):
            rmtree_no_junctions(install_dir)
        backup.rename(install_dir)
    except OSError as error:
        print(
            f"WARNING: could not restore previous install backup {backup}: {error}",
            file=err,
        )


def cleanup_backup(
    backup: Path,
    err: TextIO,
    *,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> None:
    """Remove ``backup`` after a successful cutover, warning if locked."""
    try:
        when_free(partial(rmtree_no_junctions, backup), clock, sleep)
    except OSError as error:
        print(
            f"WARNING: could not remove previous install backup {backup}: {error}",
            file=err,
        )


def swap_in(
    staging_dir: Path,
    install_dir: Path,
    backup_dir: Path,
    err: TextIO,
    *,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> bool:
    """Move ``install_dir`` to ``backup_dir`` (if present) and move ``staging_dir`` in.

    Returns True when a previous install was saved in ``backup_dir``.
    """
    if os.path.lexists(backup_dir):
        rmtree_no_junctions(backup_dir)
    has_backup = False
    if os.path.lexists(install_dir):
        when_free(partial(install_dir.rename, backup_dir), clock, sleep)
        has_backup = True
    try:
        when_free(partial(staging_dir.rename, install_dir), clock, sleep)
    except BaseException:
        if has_backup:
            restore_backup(backup_dir, install_dir, err)
        raise
    return has_backup
