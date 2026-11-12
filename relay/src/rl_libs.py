"""Put the shared libraries, the store, the contract and linernotes the relay imports on `sys.path`.

Importing this module is its whole job. For each library named in `LIBRARIES` it appends
the folder of that name at the repository root, two levels above this file's folder,
when it holds `<name>.py` (the shape of the store's own lookup, copied rather than
imported because the store's list names the store's libraries). It then appends
linernotes' `src/` folder, two levels up, and imports `ln_libs` last: that puts the
store's `src/` on the path, imports `store_libs` (which adds the contract), and adds
`cover_art` by linernotes' own lookup, so `cover_art` resolves exactly as linernotes'
ruling L2 says.

The relay's own modules carry the `rl_` prefix, because linernotes' and `cover_art`'s
modules share `sys.path` with them.

Entry point assumptions: imported only; no output and no side effect beyond `sys.path`.
A missing library or linernotes raises `ImportError` naming it and where it was looked
for, so a broken tree fails at once rather than at first use.
"""

from __future__ import annotations

import sys
from collections.abc import Iterable
from pathlib import Path, PurePosixPath
from typing import Final

#: The shared libraries the relay reaches: UTF-8 streams, the `--help` formatter, atomic
#: file replacement, the bounded subprocess runner, the scheduler artifacts and the
#: confirmed LaunchAgent install.
LIBRARIES: Final = (
    "stdio_utf8",
    "help_formatter",
    "atomic_write",
    "bounded_run",
    "os_schedule_gen",
    "launchd_agent",
)
#: linernotes' private source folder, relative to the listensmith project folder.
LINERNOTES_SRC: Final = PurePosixPath("linernotes/src")
#: The module that marks linernotes' source folder.
LINERNOTES_MODULE: Final = "ln_libs.py"


def nearest_library(name: str, start: Path) -> Path | None:
    """The root's `<name>` folder, two above `start`'s folder, if it holds `<name>.py`."""
    folder = start.parents[2] / name
    return folder if (folder / f"{name}.py").is_file() else None


def library_folders(names: Iterable[str], start: Path) -> list[Path]:
    """The root folder of each library in `names`; ImportError for the first missing."""
    folders = []
    for name in names:
        folder = nearest_library(name, start)
        if folder is None:
            raise ImportError(
                f"listensmith relay: shared library {name} not found above {start}"
            )
        folders.append(folder)
    return folders


def linernotes_src_folder(start: Path) -> Path:
    """The `src/` folder of linernotes, two levels above `start`'s folder."""
    folder = start.parents[2].joinpath(*LINERNOTES_SRC.parts)
    if not (folder / LINERNOTES_MODULE).is_file():
        raise ImportError(f"listensmith relay: linernotes not found above {start}")
    return folder


_HERE = Path(__file__).resolve()
sys.path += [
    str(folder)
    for folder in [*library_folders(LIBRARIES, _HERE), linernotes_src_folder(_HERE)]
]

import ln_libs  # noqa: E402, F401 - last, per linernotes' L2: adds store, contract, cover_art
