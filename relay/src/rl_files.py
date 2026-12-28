"""The one safe way the relay opens a file, its capped whole-file reads, and the image sniff.

`open_regular` opens a file once, without blocking and (unless asked) without following a
final symlink, and checks through that descriptor that it is a regular file, raising
`NotRegularFileError` when it is not, so a caller can tell that from an `OSError`. So a FIFO
never hangs the relay, a symlink swapped in after the roots check cannot point a read
elsewhere, and the file checked is the file read. `rl_tags` hands its descriptor to
mutagen; `read_regular_capped` reads at most one byte past its cap, so an over-cap file is
refused without being read whole, and `read_text_capped` decodes those bytes as UTF-8 with
a BOM dropped. `rl_art`'s images and `rl_lrc` and `rl_lyrics`' sidecars all go through them.

`sniff` lives here too, so `rl_tags` and `rl_art` both reach it without importing each
other.

Entry point assumptions: imported only; a leaf that imports no other relay module but
`rl_types`.
"""

from __future__ import annotations

import errno
import os
import stat
from pathlib import Path
from typing import Final

from rl_types import ContentType

#: JPEG's start-of-image marker and the first byte of its next marker.
JPEG_MAGIC: Final = b"\xff\xd8\xff"
#: PNG's eight-byte signature.
PNG_MAGIC: Final = b"\x89PNG\r\n\x1a\n"
#: WebP's RIFF container magic (bytes 0..4), brand (bytes 8..12), and minimum header size.
WEBP_RIFF: Final = b"RIFF"
WEBP_BRAND: Final = b"WEBP"
WEBP_HEADER_LEN: Final = 12
#: Every read is read-only and never waits on a FIFO's writer.
BASE_FLAGS: Final = (
    os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
)
_NOFOLLOW: Final = getattr(os, "O_NOFOLLOW", 0)


def sniff(data: bytes) -> ContentType | None:
    """The content type `data`'s first bytes name: JPEG, PNG, WebP, or None."""
    if data.startswith(JPEG_MAGIC):
        return "image/jpeg"
    if data.startswith(PNG_MAGIC):
        return "image/png"
    if (
        len(data) >= WEBP_HEADER_LEN
        and data[:4] == WEBP_RIFF
        and data[8:12] == WEBP_BRAND
    ):
        return "image/webp"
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


class NotRegularFileError(Exception):
    """The path opened is a directory, FIFO or device, not a regular file.

    Deliberately not an `OSError`, so a caller naming failures by errno tells it apart.
    """


def open_regular(path: Path, *, follow_symlinks: bool = False) -> int:
    """A read-only descriptor on the regular file at `path`, which the caller closes.

    Opened without blocking and, unless `follow_symlinks`, without following a final
    symlink. Raises the `OSError` of the open or the check (missing, unreadable, a
    symlink, an I/O error), or `NotRegularFileError`; on any raise the descriptor is
    already closed.
    """
    if not follow_symlinks and path.is_symlink():
        raise OSError(errno.ELOOP, "symbolic link not followed", str(path))
    flags = BASE_FLAGS | (0 if follow_symlinks else _NOFOLLOW)
    try:
        descriptor = os.open(path, flags)
    except PermissionError:
        # Windows refuses os.open on a folder with EACCES rather than opening it.
        if path.is_dir():
            raise NotRegularFileError from None
        raise
    try:
        regular = stat.S_ISREG(os.fstat(descriptor).st_mode)
    except BaseException:
        os.close(descriptor)  # an I/O error on the open file, or anything else
        raise
    if not regular:
        os.close(descriptor)
        raise NotRegularFileError
    return descriptor


def read_regular_capped(
    path: Path, cap: int, *, follow_symlinks: bool = False
) -> bytes | None:
    """The bytes of the regular file at `path`, when there are at most `cap` of them.

    None when the file is missing, is a symlink (unless `follow_symlinks`), is not a
    regular file, is past `cap`, or fails with any OSError at the open, the check or the
    read. The descriptor is always closed.
    """
    try:
        descriptor = open_regular(path, follow_symlinks=follow_symlinks)
    except (OSError, NotRegularFileError):
        return None  # missing, unreadable, a symlink not followed, or not regular
    try:
        data = _read_at_most(descriptor, cap + 1)
    except OSError:
        return None  # an I/O error on the open file
    finally:
        os.close(descriptor)
    return None if len(data) > cap else data


def read_text_capped(path: Path, cap: int) -> str | None:
    """The UTF-8 text of the regular file at `path`, a BOM dropped, never following a symlink.

    None whenever `read_regular_capped` refuses the file at `cap`, or its bytes are not
    UTF-8.
    """
    data = read_regular_capped(path, cap)
    if data is None:
        return None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None
