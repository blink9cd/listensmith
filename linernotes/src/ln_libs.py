"""Put the shared libraries, the store's modules and `cover_art` that linernotes imports on `sys.path`.

Importing this module is its whole job. For each library named in `LIBRARIES` it appends
the folder of that name at the repository root, two levels above this file's folder,
when it holds `<name>.py` (the shape of the store's own lookup, copied rather than
imported because the store's list names the store's libraries). It then appends the
store's `src/` folder, two levels up, and imports `store_libs` (the one deliberate import
of it: `store_config` needs the contract folder it puts on the path) so the contract the
store's modules need is on the path too, and finally the `cover_art` folder, `COVER_ART`
at the root.

`cover_art.py` prepends its own `src/` (modules `artwork_match`, `artwork_redirect`) when it
is imported, which is why linernotes' own modules carry the `ln_` prefix.

Entry point assumptions: imported only; no output and no side effect beyond `sys.path`.
A missing library, store or `cover_art` raises `ImportError` naming it and where the
lookup started, so a broken tree fails at once rather than at first use.
"""

from __future__ import annotations

import sys
from collections.abc import Iterable
from pathlib import Path, PurePosixPath
from typing import Final

#: The shared libraries linernotes reaches: UTF-8 streams, the `--help` formatter, atomic
#: file replacement, the run lock, the bounded subprocess runner, the bounded HTTPS fetch,
#: the library walk, the scheduler artifacts and the confirmed LaunchAgent install.
LIBRARIES = (
    "stdio_utf8",
    "help_formatter",
    "atomic_write",
    "run_lock",
    "bounded_run",
    "bounded_fetch",
    "library_walk",
    "os_schedule_gen",
    "launchd_agent",
)

#: Where `cover_art` lives, relative to the repository root (ruling L2): the one place
#: this location is named.
COVER_ART: Final = PurePosixPath("cover_art")
#: The module that marks the `cover_art` folder.
COVER_ART_MODULE: Final = "cover_art.py"
#: The store's private source folder, relative to the listensmith project folder.
STORE_SRC: Final = PurePosixPath("store/src")


def nearest_library(name: str, start: Path) -> Path | None:
    """The root's `<name>` folder, two above `start`'s folder, if it holds `<name>.py`."""
    folder = start.parents[2] / name
    return folder if (folder / f"{name}.py").is_file() else None


def library_folders(names: Iterable[str], start: Path) -> list[Path]:
    """The root's folder of each library in `names`; ImportError for the first missing."""
    folders = []
    for name in names:
        folder = nearest_library(name, start)
        if folder is None:
            raise ImportError(
                f"listensmith linernotes: shared library {name} not found above {start}"
            )
        folders.append(folder)
    return folders


def cover_art_folder(start: Path) -> Path:
    """`COVER_ART` at the root, two levels above `start`'s folder, holding `cover_art.py`."""
    folder = start.parents[2].joinpath(*COVER_ART.parts)
    if (folder / COVER_ART_MODULE).is_file():
        return folder
    raise ImportError(f"listensmith linernotes: cover_art not found above {start}")


def store_src_folder(start: Path) -> Path:
    """The store's `src/` folder, two levels above `start`'s folder."""
    folder = start.parents[2].joinpath(*STORE_SRC.parts)
    if not folder.is_dir():
        raise ImportError(
            f"listensmith linernotes: the store's src not found above {start}"
        )
    return folder


_HERE = Path(__file__).resolve()
_STORE_SRC = store_src_folder(_HERE)
sys.path += [
    str(folder)
    for folder in [
        *library_folders(LIBRARIES, _HERE),
        _STORE_SRC,
        cover_art_folder(_HERE),
    ]
]

import store_libs  # noqa: E402, F401 - the one deliberate import: puts the contract on sys.path
