"""Put the shared libraries, store, linernotes, and contract modules on `sys.path`.

Entry point assumptions: imported only; no output and no side effect beyond `sys.path`.
"""

from __future__ import annotations

import sys
from pathlib import Path, PurePosixPath
from typing import Final

LIBRARIES: Final = ("stdio_utf8", "help_formatter", "atomic_write")
STORE_SRC: Final = PurePosixPath("store/src")
LINERNOTES_SRC: Final = PurePosixPath("linernotes/src")
RELAY_SRC: Final = PurePosixPath("relay/src")


def _sibling_src(start: Path, relative: PurePosixPath) -> Path:
    """Resolve `relative` two levels above `start` (the repository root)."""
    folder = start.parents[2].joinpath(*relative.parts)
    if not folder.is_dir():  # pragma: no cover - broken checkout layout
        raise ImportError(f"listensmith recap: {relative} not found above {start}")
    return folder


_HERE = Path(__file__).resolve()
sys.path.append(str(_sibling_src(_HERE, STORE_SRC)))
sys.path.append(str(_sibling_src(_HERE, LINERNOTES_SRC)))
sys.path.append(str(_sibling_src(_HERE, RELAY_SRC)))

import store_libs  # noqa: E402 - follows sibling src bootstrap above

sys.path += [str(folder) for folder in store_libs.library_folders(LIBRARIES, _HERE)]
