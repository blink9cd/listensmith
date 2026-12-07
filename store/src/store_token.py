"""The write token's file: made once by the store, read by the store and the scrobbler.

The token lives in one file, `~/.config/listensmith/token`, holding 64 lowercase hex
characters and at most one trailing newline. `ensure_token` makes it on first run and
never rewrites it; `read_token` reads it only when the open file is safe to trust. The
file is opened without following a
symlink and without blocking on a FIFO, then the open descriptor itself is checked with
`fstat`, so the file checked is the file read.

The file and its folder take `store_config`'s `FILE_MODE` and `FOLDER_MODE`, and the
folder is made by its `make_private_folder`, which leaves one already there as it is.

Entry point assumptions: imported only, with `store_libs` already imported so
`atomic_write` is on `sys.path`. The caller names the file and the uid; nothing here reads
a default location. A refusal names the path and the rule broken, never the content.
"""

from __future__ import annotations

import os
import re
import secrets
import stat
import sys
from pathlib import Path
from typing import Final

import store_libs  # noqa: F401 - puts atomic_write on sys.path
import store_config
from atomic_write import create_bytes

TOKEN_BYTES: Final = 32
#: The largest file read. A token file is 65 bytes; a bigger file is not one.
MAX_TOKEN_FILE_BYTES: Final = 4096

#: The token's one accepted form: `TOKEN_BYTES` bytes as lowercase hex.
_TOKEN_PATTERN: Final = re.compile(rf"[0-9a-f]{{{TOKEN_BYTES * 2}}}")
#: The permission bits a group or other user would read or write the file through.
_GROUP_OR_OTHER: Final = 0o077
#: Read only, never through a symlink, and never blocking on a FIFO planted at the path
#: (the regular-file check comes after the open).
_OPEN_FLAGS: Final = (
    os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
)


class TokenError(Exception):
    """The token file is missing, unsafe, or does not hold a token."""


def token_path(home: Path) -> Path:
    """The token file under `home`."""
    return store_config.config_dir(home) / "token"


def token_text(data: bytes, path: Path) -> str:
    """The token `data` holds: exactly 64 lowercase hex characters and one optional newline."""
    text = data.removesuffix(b"\n")
    if _TOKEN_PATTERN.fullmatch(text.decode("ascii", errors="replace")) is None:
        raise TokenError(
            f"token file {path}: must hold exactly {TOKEN_BYTES * 2} lowercase hex "
            "characters and at most one trailing newline"
        )
    return text.decode("ascii")


def mode_refusal(st_mode: int, st_uid: int, uid: int) -> str | None:
    """The rule an open file with these properties breaks, or None when it may be read."""
    if not stat.S_ISREG(st_mode):
        return "must be a regular file"
    if st_uid != uid:
        return "must be owned by the current user"
    if st_mode & _GROUP_OR_OTHER:
        mode = stat.S_IMODE(st_mode)
        return f"must be readable by its owner only (mode 600); its mode is {mode:03o}"
    return None


def open_refusal(error: OSError) -> str:
    """The rule an `os.open` failure means: a symlink, a folder, or a file that cannot be opened."""
    if os.path.islink(error.filename or ""):
        return "must not be a symlink"
    if os.path.isdir(error.filename or ""):
        return "must be a regular file"
    return f"cannot be opened ({type(error).__name__})"


def read_token(path: Path, *, uid: int) -> str:
    """The token in the file at `path`, refused unless it is regular, owned by `uid`, and private."""
    try:
        descriptor = os.open(path, _OPEN_FLAGS)
    except OSError as error:
        raise TokenError(f"token file {path}: {open_refusal(error)}") from None
    try:
        info = os.fstat(descriptor)
        if sys.platform == "win32":  # pragma: only-on win32
            if not stat.S_ISREG(info.st_mode):
                raise TokenError(f"token file {path}: must be a regular file")
        else:  # pragma: only-on posix
            rule = mode_refusal(info.st_mode, info.st_uid, uid)
            if rule is not None:
                raise TokenError(f"token file {path}: {rule}")
        # One byte past the cap tells a file over it from one exactly at it.
        data = os.read(descriptor, MAX_TOKEN_FILE_BYTES + 1)
    finally:
        os.close(descriptor)
    if len(data) > MAX_TOKEN_FILE_BYTES:
        raise TokenError(
            f"token file {path}: must be at most {MAX_TOKEN_FILE_BYTES} bytes"
        )
    return token_text(data, path)


def ensure_token(path: Path, *, uid: int) -> tuple[str, bool]:
    """The token at `path`, made first when no file is there; also whether it was made.

    Act, then confirm: a new token is created atomically and read back through
    `read_token`. Anything already at the path, a dangling symlink included, is never
    rewritten, and of two first runs at once exactly one makes the file: the other reads
    that one's token, so both return the token the file holds.
    """
    created = not os.path.lexists(path) and create_token_file(path)
    return read_token(path, uid=uid), created


def create_token_file(path: Path) -> bool:
    """Make the token file at `path` with a fresh token; False when another got there first."""
    store_config.make_private_folder(path.parent, keep_existing=True)
    data = (secrets.token_hex(TOKEN_BYTES) + "\n").encode("ascii")
    try:
        create_bytes(path, data, mode=store_config.FILE_MODE)
    except FileExistsError:
        # Another process made the file since the check: its token is the one kept.
        return False
    return True
