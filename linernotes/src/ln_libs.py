"""Put the shared libraries, the store's modules and `cover_art` that linernotes imports on `sys.path`.

Importing this module is its whole job. It appends the store's `src/` folder, two levels
up, and imports `store_libs` (the one deliberate import of it), which puts the contract
the store's modules need on the path and holds the project's one library lookup. For each
library named in `LIBRARIES` it then appends the folder `store_libs.library_folders`
finds, the folder of that name at the repository root, and finally the `cover_art`
folder, `COVER_ART` at the root.

`cover_art.py` prepends its own `src/` (modules `artwork_match`, `artwork_redirect` and
`artwork_url_rule`) when it is imported, which is why linernotes' own modules carry the `ln_` prefix.

Entry point assumptions: imported only; no output and no side effect beyond `sys.path`.
A missing library, store or `cover_art` raises `ImportError` naming it and where the
lookup started, so a broken tree fails at once rather than at first use.
"""

from __future__ import annotations

import sys
from pathlib import Path, PurePosixPath
from typing import Final

#: The shared libraries linernotes reaches: UTF-8 streams, the `--help` formatter, atomic
#: file replacement, the run lock, the bounded subprocess runner, the bounded HTTPS fetch,
#: the library walk, the scheduler artifacts, the confirmed LaunchAgent install, and the
#: Windows Task Scheduler backends.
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
    "agent_scheduler",
    "schtasks_agent",
)

#: Where `cover_art` lives, relative to the repository root: the one place
#: this location is named.
COVER_ART: Final = PurePosixPath("cover_art")
#: The module that marks the `cover_art` folder.
COVER_ART_MODULE: Final = "cover_art.py"
#: The store's private source folder, relative to the listensmith project folder.
STORE_SRC: Final = PurePosixPath("store/src")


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
sys.path.append(str(store_src_folder(_HERE)))

import store_libs  # noqa: E402 - the one deliberate import: the contract, and the lookup

sys.path += [
    str(folder)
    for folder in [
        *store_libs.library_folders(LIBRARIES, _HERE),
        cover_art_folder(_HERE),
    ]
]
