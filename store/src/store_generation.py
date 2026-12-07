"""Read an export generation from disk and check it whole, storing nothing.

A generation is the layout `store_layout` names. `checked_generation` reads one and
refuses it, with `GenerationRefused`, unless every file is a regular file inside it, not
reached through a link, and matches its manifest's SHA-256, no unlisted file sits beside
them, the sidecar is well formed, its baseline entries name the baseline files one for
one, and the manifest's counts match what it holds. The import restores what this
returns, and the export checks its own staged generation with it before publishing, so
a generation the export publishes is one the import would take.

`read_regular` is the one bounded read: a regular file's bytes, at most
`MAX_READ_BYTES`, with the type checked on the open descriptor, so a FIFO cannot block a
read and a device cannot fill memory. The import reads a plain file with it as well.

Entry point assumptions: imported only. Nothing here writes a file, logs or writes to a stream,
and a refusal's text names a file or a step, never a listen's values.
"""

from __future__ import annotations

import errno
import hashlib
import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import store_layout
from store_layout import GenerationRefused, Sidecar

NOT_REGULAR: Final = "not a regular file"
TOO_LARGE: Final = "larger than the import reads"
#: The most bytes one read takes, short of filling memory. An export writes every body as
#: its own file, byte for byte, so this cap on the read that took a body in bounds its
#: file in a generation too (`store_layout`).
MAX_READ_BYTES: Final = 64 * 1024 * 1024
#: How a file is opened: read-only; non-blocking, so a FIFO opens at once and its type
#: check refuses it; never as the controlling terminal; and in binary mode where the
#: platform has a text mode. A flag the platform lacks is 0, which leaves it out.
_OPEN_FLAGS: Final[int] = (
    os.O_RDONLY
    | getattr(os, "O_NONBLOCK", 0)
    | getattr(os, "O_NOCTTY", 0)
    | getattr(os, "O_BINARY", 0)
)


class NotReadable(OSError):
    """A path that is not a regular file, or is larger than `MAX_READ_BYTES`."""


@dataclass(frozen=True)
class Checked:
    """A checked generation: its listens files in order, every file's bytes, its sidecar."""

    listens: tuple[str, ...]
    bodies: Mapping[str, bytes]
    sidecar: Sidecar


def read_regular(path: Path, *, follow: bool = True) -> bytes:
    """A regular file's bytes, at most `MAX_READ_BYTES`; `NotReadable` for anything else.

    The type is checked on the open descriptor, so what is read is what was checked.
    With `follow` False the open itself refuses a link at `path` (ELOOP, an `OSError`),
    which closes the window between a caller's `lstat` and this open, where a file could
    be swapped for a link. A platform without `O_NOFOLLOW` leaves the flag out.
    """
    if not follow and path.is_symlink():
        raise OSError(errno.ELOOP, "symbolic link not followed", str(path))
    flags = _OPEN_FLAGS if follow else _OPEN_FLAGS | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags)
    with os.fdopen(descriptor, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise NotReadable(0, NOT_REGULAR)
        data = stream.read(MAX_READ_BYTES + 1)
    if len(data) > MAX_READ_BYTES:
        raise NotReadable(0, TOO_LARGE)
    return data


def is_generation(folder: Path) -> bool:
    """True when `folder` holds a manifest whose `format` is an export generation's."""
    try:
        body = read_member(folder, store_layout.MANIFEST_NAME)
    except GenerationRefused:
        return False  # no readable manifest: a plain folder, whose items report it
    document = store_layout.decode(body)
    return (
        isinstance(document, dict)
        and document.get("format") == store_layout.EXPORT_FORMAT
    )


def read_member(folder: Path, name: str) -> bytes:
    """One file of a generation, or `GenerationRefused` when it cannot be read.

    The file must be a regular file at exactly `folder/name`: a link at the file or at
    `listens/` resolves elsewhere and is refused, so nothing outside the generation is read.
    """
    member = folder / name
    try:
        regular = stat.S_ISREG(member.lstat().st_mode)
        inside = member.resolve() == folder.resolve() / name
        data = read_regular(member, follow=False) if regular and inside else None
    except OSError as error:
        raise GenerationRefused(f"{name} is missing or unreadable") from error
    if data is None:
        raise GenerationRefused(f"{name} is a link or not a regular file")
    return data


def verified(folder: Path, name: str, digest: str) -> bytes:
    """One listed file's bytes, or `GenerationRefused` when its SHA-256 differs."""
    data = read_member(folder, name)
    if hashlib.sha256(data).hexdigest() != digest:
        raise GenerationRefused(f"{name} does not match the manifest")
    return data


def check_listing(folder: Path, files: Mapping[str, str]) -> None:
    """Refuse an entry in the generation, other than a folder, that is not listed."""
    for path in sorted(folder.rglob("*")):
        name = path.relative_to(folder).as_posix()
        try:
            is_folder = stat.S_ISDIR(path.lstat().st_mode)
        except OSError as error:  # the entry vanished between the walk and this look
            raise GenerationRefused(f"{name} is missing or unreadable") from error
        if is_folder or name == store_layout.MANIFEST_NAME:
            continue
        if name not in files:
            raise GenerationRefused(f"{name} is not in the manifest")


def check_baselines(files: Mapping[str, str], sidecar: Sidecar) -> None:
    """Refuse unless the sidecar's baseline entries name the baseline files one for one.

    A baseline file is named by its body's SHA-256, so its manifest digest must equal its
    name: with the bytes already checked against the manifest, the body is the entry's.
    """
    named = sorted(store_layout.baseline_name(e.sha256) for e in sidecar.baselines)
    listed = sorted(filter(store_layout.is_baseline_file, files))
    if named != listed:
        raise GenerationRefused(
            f"{store_layout.SIDECAR_NAME} baselines do not match"
            f" the {store_layout.BASELINES_DIR} files"
        )
    for entry in sidecar.baselines:
        name = store_layout.baseline_name(entry.sha256)
        if files[name] != entry.sha256:
            raise GenerationRefused(f"{name} does not match its name")


def checked_generation(folder: Path) -> Checked:
    """Check a whole generation before anything is stored; `GenerationRefused` if not."""
    body = read_member(folder, store_layout.MANIFEST_NAME)
    manifest = store_layout.parse_manifest(body)
    check_listing(folder, manifest.files)
    bodies = {
        name: verified(folder, name, digest)
        for name, digest in sorted(manifest.files.items())
    }
    sidecar = store_layout.parse_sidecar(bodies[store_layout.SIDECAR_NAME])
    check_baselines(manifest.files, sidecar)
    listed = filter(store_layout.is_listens_file, bodies)
    listens = tuple(sorted(listed, key=store_layout.submission_order))
    held = (len(listens), len(sidecar.corrections), len(sidecar.baselines))
    if manifest.counts != held:
        raise GenerationRefused(
            f"{store_layout.MANIFEST_NAME} counts do not match its files"
        )
    return Checked(listens, bodies, sidecar)
