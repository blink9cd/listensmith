"""The scratch volume's paths, and whether this machine routes temporary files to it.

Why this exists
---------------
The scratch volume is mounted at ``$HOME/workspace_files/scratch`` and holds two zones:
``tmp``, where routed processes put their temporary files, and ``work``, where a task keeps
a working folder until it marks it done. The cleaner, the machine wiring and every launchd
installer ask the same two questions (where are the zones, and is the volume configured
here), so the answers are written once, in this module.

"Configured" means the machine's ``/etc/fstab`` names the scratch root as a mount point. It
never means "mounted right now": an installer run while the volume is briefly unmounted
still bakes the right ``TMPDIR``, and a process handed a ``tmp`` that is not mounted fails
loudly, which is the intended guard. The fstab parsing is built in (standard library only),
following BSD ``fstab(5)`` field splitting and octal unescaping. When ``/etc/fstab`` is
absent, unreadable, or has no matching entry, every query reads as "not configured", so
callers degrade cleanly on machines without a scratch volume.

Entry point assumptions
-----------------------
Import-only: no CLI and no output. The home folder and the fstab path are parameters, so a
caller (and the suite) decides which ones are read. Only :func:`read_fstab`,
:func:`launchd_environment` and :func:`adopt_routed_tmpdir` touch the filesystem: the first
two read only the fstab file they are handed, and the third also asks whether the scratch
root is a mount point and whether its ``tmp`` zone is a directory. Only
:func:`adopt_routed_tmpdir` changes anything, and only the environment mapping it is handed
(plus :mod:`tempfile`'s cached directory, when that mapping is ``os.environ``).
"""

from __future__ import annotations

import os
import re
import stat
import sys
import tempfile
from collections.abc import Callable, MutableMapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Final

#: The scratch root, relative to the home folder.
SCRATCH_REL: Final = PurePosixPath("workspace_files/scratch")
#: The zone routed processes use as TMPDIR, and the zone of task working folders.
TMP_NAME: Final = "tmp"
WORK_NAME: Final = "work"
#: The marker at a work/<area> root saying its keepers are saved, so the area may go.
DONE_MARKER: Final = ".scratch-done"
#: The file at a work/<area> root listing the cache subfolders reclaim may free early.
CACHES_FILE: Final = ".scratch-caches"
#: The one place a Unix-like machine declares a volume mounted at boot. On Windows the
#: path names no file, which reads as "not configured".
DEFAULT_FSTAB: Final = Path("/etc/fstab")
#: The environment key a routed launchd agent receives.
TMPDIR_KEY: Final = "TMPDIR"

#: fstab(5) writes whitespace or special bytes inside a field as backslash + 3 octal digits.
_OCTAL_ESCAPE_BYTES: Final = re.compile(rb"\\([0-3][0-7]{2})")
#: Group/other write bits that a user-owned scratch tmp directory must not carry.
_WRITABLE_BY_OTHERS: Final = stat.S_IWGRP | stat.S_IWOTH
#: ASCII space/tab field separator matching BSD fstab(5).
_FIELD_SEP: Final = re.compile(r"[ \t]+")
#: The fs_spec prefix naming a volume by UUID; diskutil wants the bare UUID.
_UUID_PREFIX: Final = "uuid="
#: A valid mount line has at least an fs_spec and a mount point.
_MIN_FIELDS: Final = 2


@dataclass(frozen=True)
class Layout:
    """The scratch volume's root and its two zones, for one home folder."""

    root: Path
    tmp: Path
    work: Path


def layout_for(home: Path) -> Layout:
    """The scratch layout under *home*; nothing is read or resolved."""
    root = home / SCRATCH_REL
    return Layout(root=root, tmp=root / TMP_NAME, work=root / WORK_NAME)


def _decode_fstab_field(field: str) -> str | None:
    r"""*field* with ``fstab(5)`` octal byte escapes (``\040``, UTF-8 ``\303\251``) decoded."""
    raw = _OCTAL_ESCAPE_BYTES.sub(
        lambda match: bytes([int(match.group(1), 8)]), field.encode("utf-8")
    )
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _volume_id(fs_spec: str) -> str:
    """The identifier ``diskutil mount`` takes for *fs_spec*: a ``UUID=`` prefix dropped."""
    if fs_spec.lower().startswith(_UUID_PREFIX):
        return fs_spec[len(_UUID_PREFIX) :]
    return fs_spec


def _parse_fstab_line(line: str) -> tuple[str, str] | None:
    """``(fs_spec, mount_point)`` decoded from *line*, or None for blank/comment/short lines."""
    stripped = line.strip(" \t\r\n")
    if not stripped or stripped.startswith("#"):
        return None
    fields = _FIELD_SEP.split(stripped)
    if len(fields) < _MIN_FIELDS:
        return None
    fs_spec = _decode_fstab_field(fields[0])
    mount_point = _decode_fstab_field(fields[1])
    if fs_spec is None or mount_point is None:
        return None
    return fs_spec, mount_point


def _same_path(first: str, second: Path) -> bool:
    """Whether *first* and *second* name one place once symlinks and trailing slashes resolve."""
    if "\x00" in first or "\x00" in str(second):
        return False
    return os.path.realpath(first) == os.path.realpath(second)


def volume_id_for(layout: Layout, fstab_text: str) -> str | None:
    """The volume id of the line in *fstab_text* mounting *layout*'s root, or None.

    The id is the line's fs_spec as ``diskutil`` takes it (a ``UUID=`` prefix dropped), so a
    fix line can name ``diskutil mount -mountPoint <root> <id>``. Mount points are
    unescaped per ``fstab(5)`` and compared with symlinks and trailing slashes resolved;
    the first matching line wins.
    """
    if not fstab_text:
        return None
    body = fstab_text[:-1] if fstab_text.endswith("\n") else fstab_text
    for line in body.split("\n"):
        entry = _parse_fstab_line(line)
        if entry is not None and _same_path(entry[1], layout.root):
            return _volume_id(entry[0])
    return None


def is_configured(layout: Layout, fstab_text: str) -> bool:
    """Whether *fstab_text* has a line mounting a volume at *layout*'s root."""
    return volume_id_for(layout, fstab_text) is not None


def routed_tmpdir(home: Path, fstab_text: str) -> Path | None:
    """The ``tmp`` zone under *home* when *fstab_text* configures the volume, else None."""
    layout = layout_for(home)
    return layout.tmp if is_configured(layout, fstab_text) else None


def read_fstab(path: Path = DEFAULT_FSTAB) -> str:
    """The text of the fstab at *path*, or "" when it is absent, unreadable or not UTF-8.

    A file that does not decode is a parse failure, which reads as "not configured" like
    every other one, so it never raises out of an installer.
    """
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def launchd_environment(
    home: Path | None = None, fstab: Path | None = DEFAULT_FSTAB
) -> dict[str, str]:
    """The environment a workspace launchd agent gets: TMPDIR when routed, else nothing.

    *home* defaults to the current user's home folder. *fstab* None names no fstab: nothing
    is read and nothing is routed, which is what a test host or an app that routes nothing
    passes. The volume's being mounted right now is deliberately not checked (see the
    module docstring).
    """
    if fstab is None:
        return {}
    tmpdir = routed_tmpdir(Path.home() if home is None else home, read_fstab(fstab))
    return {} if tmpdir is None else {TMPDIR_KEY: str(tmpdir)}


def _is_safe_tmp_dir(path: Path) -> bool:
    """Whether *path* is a real directory owned by this user and not writable by others."""
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode):
        return False
    if sys.platform == "win32":
        return True
    if info.st_uid != os.geteuid():  # pragma: only-on posix
        return False
    return not (info.st_mode & _WRITABLE_BY_OTHERS)  # pragma: only-on posix


def _is_routed_now(layout: Layout, is_mount: Callable[[Path], bool]) -> bool:
    """Whether *layout*'s root is mounted and its ``tmp`` zone is a safe directory right now.

    An OSError from either check reads as "not routed", so a caller is never crashed by
    a filesystem it only wanted to ask about.
    """
    try:
        return is_mount(layout.root) and _is_safe_tmp_dir(layout.tmp)
    except OSError:
        return False


def _already_routed(layout: Layout, value: str | None) -> Path | None:
    """*value* as a Path when it resolves at or under *layout*'s root, else None.

    Rejects NUL bytes, resolves symlinks on both *value* and *layout.root*, and compares
    by path components so a sibling such as ``scratch-other``, a ``..`` climb-out, or a
    symlink pointing off the volume never counts.
    """
    if not value or "\x00" in value or "\x00" in str(layout.root):
        return None
    resolved_value = Path(os.path.realpath(value))
    resolved_root = Path(os.path.realpath(layout.root))
    if not resolved_value.is_relative_to(resolved_root):
        return None
    return Path(os.path.normpath(value))


def adopt_routed_tmpdir(
    environ: MutableMapping[str, str] | None = None,
    home: Path | None = None,
    fstab: Path = DEFAULT_FSTAB,
    is_mount: Callable[[Path], bool] = os.path.ismount,
) -> Path | None:
    """Point *environ*'s TMPDIR at the scratch ``tmp`` zone when this machine routes to it.

    Why it exists: a session's settings can route TMPDIR to the scratch volume, but the
    assistant harness's shell tool overrides TMPDIR for the commands it runs (a limit
    proved on 2026-11-18), so the gate tools and their children would write into the
    system temp folder. A tool calls this at startup to route its own children instead.

    It routes only when *fstab* configures the volume, the scratch root is mounted right
    now (*is_mount*), and the ``tmp`` zone is an existing directory; otherwise it changes
    nothing and returns None. Unlike :func:`launchd_environment`, mounted-now IS checked:
    this runs at the moment children start, and a child handed an unmounted ``tmp`` fails.
    A TMPDIR already at or under the scratch root is left as it is and returned. When
    *environ* is ``os.environ`` itself (the default), :mod:`tempfile`'s cached directory
    is reset as well, so this process's own temp files follow; an injected mapping never
    touches process state.

    Returns the TMPDIR now in effect on the volume, or None when it changed nothing. None
    says nothing about where TMPDIR points: with the volume unmounted, a TMPDIR already on
    it is left as it is and None is returned. Never raises for filesystem or fstab problems.
    """
    target = os.environ if environ is None else environ
    resolved_home = Path.home() if home is None else home
    if routed_tmpdir(resolved_home, read_fstab(fstab)) is None:
        return None
    layout = layout_for(resolved_home)
    if not _is_routed_now(layout, is_mount):
        return None
    existing = _already_routed(layout, target.get(TMPDIR_KEY))
    if existing is not None:
        return existing
    target[TMPDIR_KEY] = str(layout.tmp)
    if target is os.environ:
        # tempfile caches its directory on first use; clearing it makes the next call
        # re-read the TMPDIR just set.
        tempfile.tempdir = None
    return layout.tmp
