"""Put the libraries the Monitor's command line imports on `sys.path`.

Importing this module is its main job. It appends the store's `src/` folder, two levels
up, and imports `store_libs` (the one deliberate import of it), which holds the project's
one library lookup and puts the contract on the path; `store_report`, the status frame
every listensmith role shares, is then importable from the store's `src/`. For each
library named in `LIBRARIES` it appends the folder `store_libs.library_folders` finds.

It then finds signed_app, the shared library of the generic build, sign, and install
steps the relay uses too, and imports it, which puts signed_app's own `src/` and the
libraries those modules import (swift_gate's signing reader among them) on the path. It
is found as every other library is: the folder of that name at the repository root.
It never looks for the scrobbler, which does not ship here: `monitor install` names the
one `--scrobbler` gives, or none.

Entry point assumptions: imported only; no output and no side effect beyond `sys.path`.
A missing store or signed_app raises `ImportError` naming it and where the search
started, so a broken tree fails at once rather than at first use.
"""

from __future__ import annotations

import sys
from pathlib import Path, PurePosixPath
from typing import Final

#: The shared libraries the Monitor's own modules import: UTF-8 streams, the `--help`
#: formatter, the atomic settings write, the bounded runner, and the LaunchAgent install.
LIBRARIES: Final = (
    "stdio_utf8",
    "help_formatter",
    "atomic_write",
    "bounded_run",
    "launchd_agent",
)
#: Where signed_app lives, relative to the repository root.
SIGNED_APP: Final = PurePosixPath("signed_app")
#: The module that marks a signed_app folder.
SIGNED_APP_MODULE: Final = "signed_app.py"
#: The store's private source folder, relative to the listensmith project folder.
STORE_SRC: Final = PurePosixPath("store/src")


def store_src_folder(start: Path) -> Path:
    """The store's `src/` folder, two levels above `start`'s folder."""
    folder = start.parents[2].joinpath(*STORE_SRC.parts)
    if not folder.is_dir():
        raise ImportError(
            f"listensmith monitor: the store's src not found above {start}"
        )
    return folder


def signed_app_folder(start: Path) -> Path:
    """The root's signed_app folder, two above `start`'s folder, holding `signed_app.py`."""
    folder = start.parents[2].joinpath(*SIGNED_APP.parts)
    if not (folder / SIGNED_APP_MODULE).is_file():
        raise ImportError(f"listensmith monitor: signed_app not found at {folder}")
    return folder


_HERE = Path(__file__).resolve()
sys.path.append(str(store_src_folder(_HERE)))

import store_libs  # noqa: E402 - the one deliberate import: the contract, and the lookup

sys.path += [
    str(folder)
    for folder in [
        *store_libs.library_folders(LIBRARIES, _HERE),
        signed_app_folder(_HERE),
    ]
]

import signed_app  # noqa: E402, F401 - puts signed_app's src/ and its libraries on sys.path
