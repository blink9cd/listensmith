"""The music-roots check (M13): every file the relay opens for a record lies inside a root.

A record's `ls_file_path` is client text. Before the relay reads lyrics or art from it,
`resolve_inside` follows every symlink on both sides and answers the real path only when
it names a regular file strictly inside one configured root. So `..` that climbs out, a
symlink that points out, a directory, a device or FIFO, and a missing file all refuse.

The answer is a resolved path, so a caller that opens it opens the file that was checked,
short of the file being swapped between the check and the open; the roots are the
listener's own folders, and the relay trusts them that far.

Entry point assumptions: imported only; no side effects, and it never raises for any text.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Sequence
from pathlib import Path


def _real_regular_file(path_text: str) -> Path | None:
    """The real path of `path_text` when it is absolute and names a regular file."""
    if not path_text or "\x00" in path_text or not os.path.isabs(path_text):
        return None
    real = Path(os.path.realpath(path_text))
    try:
        mode = real.lstat().st_mode
    except OSError:
        return None
    return real if stat.S_ISREG(mode) else None


def resolve_inside(path_text: str, roots: Sequence[Path]) -> Path | None:
    """The real path of `path_text` when it is a regular file strictly inside a root.

    `os.path.realpath` runs on both sides, so a root given through a symlink confines
    just as its target does. The comparison is by whole path components, so a sibling
    folder sharing a root's prefix is outside it.
    """
    real = _real_regular_file(path_text)
    if real is None:
        return None
    for root in roots:
        real_root = Path(os.path.realpath(root))
        if real != real_root and real.is_relative_to(real_root):
            return real
    return None
