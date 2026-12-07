"""Prepare the store's export destination folder during install.

`prepare_export_destination` makes a missing leaf folder owner-only without following a
symlink planted meanwhile, keeps an existing folder's mode untouched, and refuses
anything else holding the name (including a dangling link), a missing parent folder, or
a path that cannot be created.

Entry point assumptions: imported by `store_cli`, with `src/` on `sys.path`.
"""

from __future__ import annotations

import errno
import os
import stat
import sys
from pathlib import Path

import store_config


def prepare_export_destination(destination: Path, source: str) -> None:
    """Make the export folder owner-only when missing; ConfigError when it cannot be one.

    A folder already there keeps its mode, since the user chose it (a cloud drive's
    folder, say). Anything else holding the name, a dangling link included, is refused
    and never replaced, and so is a folder that cannot be made, or whose parent is missing
    (an unmounted drive, a typo), so the export never goes quietly to a local tree. The
    export refuses a missing destination at run time, so `install` settles it here.
    """
    if destination.is_dir():
        return
    if destination.exists() or destination.is_symlink():
        raise _not_a_folder(destination, source)
    try:
        _make_leaf_folder(destination, source)
    except OSError as error:
        raise store_config.ConfigError(
            f"{source}: export_destination cannot be made "
            f"({type(error).__name__}): {destination}"
        ) from None


def _not_a_folder(destination: Path, source: str) -> store_config.ConfigError:
    """The refusal of a destination name held by something that is not a folder."""
    return store_config.ConfigError(
        f"{source}: export_destination is not a folder: {destination}"
    )


def _make_leaf_folder(destination: Path, source: str) -> None:
    """Make `destination` owner-only, never following a link planted meanwhile."""
    try:
        os.mkdir(destination, store_config.FOLDER_MODE)
    except FileNotFoundError:
        if (
            sys.platform == "win32" and destination.parent.exists()
        ):  # pragma: only-on win32
            raise
        raise store_config.ConfigError(
            f"{source}: export_destination has no parent folder "
            f"{destination.parent}; mount or make it first: {destination}"
        ) from None
    except FileExistsError:
        if stat.S_ISDIR(os.lstat(destination).st_mode):
            return
        raise _not_a_folder(destination, source) from None
    if sys.platform == "win32":  # pragma: only-on win32
        if destination.is_symlink():
            raise OSError(errno.ELOOP, "symbolic link not followed", str(destination))
        return
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY  # pragma: only-on posix
    descriptor = os.open(destination, flags)  # pragma: only-on posix
    try:  # pragma: only-on posix - mkdir's mode passes through the umask
        os.fchmod(descriptor, store_config.FOLDER_MODE)
    finally:  # pragma: only-on posix
        os.close(descriptor)
