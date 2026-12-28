"""Put the shared libraries, the store, the contract and linernotes the relay imports on `sys.path`.

Importing this module is its whole job. It appends linernotes' `src/` folder, two levels
up, and imports `ln_libs` first: that puts the store's `src/` on the path, imports
`store_libs` (which adds the contract), and adds `cover_art` by linernotes' own lookup,
so `cover_art` resolves exactly as it does for linernotes. For each library named in
`LIBRARIES` it then appends the folder `store_libs.library_folders` finds, the folder of
that name at the repository root.

The relay's own modules carry the `rl_` prefix, because linernotes' and `cover_art`'s
modules share `sys.path` with them.

Entry point assumptions: imported only; no output and no side effect beyond `sys.path`.
A missing library or linernotes raises `ImportError` naming it and where it was looked
for, so a broken tree fails at once rather than at first use.

It then finds signed_app, the shared library of the generic bundle, sign, and install
steps that Listensmith Relay.app is built with (`rl_app`), and imports it, which puts
signed_app's own `src/` and the libraries those modules import (swift_gate's signing
reader among them) on the path. It is found as every other library is: the folder of
that name at the repository root.
"""

from __future__ import annotations

import sys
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
    "agent_scheduler",
    "schtasks_agent",
)
#: Where signed_app lives, relative to the repository root.
SIGNED_APP: Final = PurePosixPath("signed_app")
#: The module that marks a signed_app folder.
SIGNED_APP_MODULE: Final = "signed_app.py"
#: linernotes' private source folder, relative to the listensmith project folder.
LINERNOTES_SRC: Final = PurePosixPath("linernotes/src")
#: The module that marks linernotes' source folder.
LINERNOTES_MODULE: Final = "ln_libs.py"


def linernotes_src_folder(start: Path) -> Path:
    """The `src/` folder of linernotes, two levels above `start`'s folder."""
    folder = start.parents[2].joinpath(*LINERNOTES_SRC.parts)
    if not (folder / LINERNOTES_MODULE).is_file():
        raise ImportError(f"listensmith relay: linernotes not found above {start}")
    return folder


def signed_app_folder(start: Path) -> Path:
    """The root's signed_app folder, two above `start`'s folder, holding `signed_app.py`."""
    folder = start.parents[2].joinpath(*SIGNED_APP.parts)
    if not (folder / SIGNED_APP_MODULE).is_file():
        raise ImportError(f"listensmith relay: signed_app not found at {folder}")
    return folder


_HERE = Path(__file__).resolve()
sys.path.append(str(linernotes_src_folder(_HERE)))

import ln_libs  # noqa: E402, F401 - first: it puts store, contract, and cover_art on sys.path
import store_libs  # noqa: E402 - on sys.path once ln_libs is; the one library lookup

sys.path += [str(folder) for folder in store_libs.library_folders(LIBRARIES, _HERE)]
sys.path.append(str(signed_app_folder(_HERE)))

import signed_app  # noqa: E402, F401 - puts signed_app's src/ and its libraries on sys.path
