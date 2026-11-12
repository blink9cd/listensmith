"""The one safe way the relay reads a small file whole, and the image sniff.

`read_regular_capped` opens a file once, without blocking and (unless asked) without
following a final symlink, checks through that descriptor that it is a regular file, and
reads at most one byte past its cap. So a FIFO never hangs the relay, a symlink swapped in
after the roots check cannot point a read elsewhere, an over-cap file is refused without
being read whole, and the file checked is the file read. `rl_art`'s images and `rl_lrc` and
`rl_lyrics`' sidecars all go through it.

`sniff` lives here too, so `rl_tags` and `rl_art` both reach it without importing each
other.

Entry point assumptions: imported only; a leaf that imports no other relay module but
`rl_types`.
"""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path
from typing import Final

from rl_types import ContentType

if sys.platform == "win32":
    # The relay runs on macOS only; this arm also lets a win32 type-check pass treat the
    # POSIX open flags below as unreachable rather than missing.
    raise ImportError("listensmith relay needs POSIX")

#: JPEG's start-of-image marker and the first byte of its next marker.
JPEG_MAGIC: Final = b"\xff\xd8\xff"
#: PNG's eight-byte signature.
PNG_MAGIC: Final = b"\x89PNG\r\n\x1a\n"
#: Every read is read-only and never waits on a FIFO's writer.
BASE_FLAGS: Final = os.O_RDONLY | os.O_NONBLOCK


def sniff(data: bytes) -> ContentType | None:
    """The content type `data`'s first bytes name: JPEG, PNG, or None for anything else."""
    if data.startswith(JPEG_MAGIC):
        return "image/jpeg"
    if data.startswith(PNG_MAGIC):
        return "image/png"
    return None


def _read_at_most(descriptor: int, limit: int) -> bytes:
    """Up to `limit` bytes from `descriptor`, reading until the limit or the end."""
    chunks: list[bytes] = []
    remaining = limit
    while remaining > 0:
        chunk = os.read(descriptor, remaining)
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def read_regular_capped(
    path: Path, cap: int, *, follow_symlinks: bool = False
) -> bytes | None:
    """The bytes of the regular file at `path`, when there are at most `cap` of them.

    None when the file is missing, is a symlink (unless `follow_symlinks`), is not a
    regular file, is past `cap`, or fails with any OSError at the open, the check or the
    read. The descriptor is always closed.
    """
    flags = BASE_FLAGS | (0 if follow_symlinks else os.O_NOFOLLOW)
    try:
        descriptor = os.open(path, flags)
    except OSError:
        return None  # missing, unreadable, or a symlink where none is followed
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            return None  # a directory, FIFO or device
        data = _read_at_most(descriptor, cap + 1)
    except OSError:
        return None  # an I/O error on the open file
    finally:
        os.close(descriptor)
    return None if len(data) > cap else data
