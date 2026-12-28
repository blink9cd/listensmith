"""Put the shared libraries and the contract the store's modules import on `sys.path`.

Importing this module is its whole job: for each library named in `LIBRARIES` it appends
the folder of that name at the repository root, two levels above this file's folder,
when it holds `<name>.py`. That is one fixed candidate, never a search up the ancestors,
so a same-named folder above the checkout is never imported. It also appends the
project's own `contract/` folder, two levels up, so the store validates with the
contract's code rather than a copy of it.

That lookup, `root_library`, and `library_folders` over a list of names are the project's
one copy: another bootstrap puts this folder on `sys.path`, imports this module, and calls
`library_folders` with its own list, so every library is found the same way.

Entry point assumptions: imported only; no output and no side effect beyond `sys.path`.
A library that cannot be found raises `ImportError` at import, naming the library and
where it was looked for, so a broken tree fails at once rather than at first use.
"""

from __future__ import annotations

import sys
from collections.abc import Iterable
from pathlib import Path

#: The shared libraries the store reaches: UTF-8 standard streams, the `--help`
#: formatter, the atomic file replacement, the kernel-released run lock, the
#: tree-killing subprocess runner, the scheduler artifacts, the confirmed LaunchAgent
#: install, and the status report types every tray shares.
LIBRARIES = (
    "stdio_utf8",
    "help_formatter",
    "atomic_write",
    "run_lock",
    "bounded_run",
    "os_schedule_gen",
    "schtasks_agent",
    "agent_scheduler",
    "launchd_agent",
    "status_report",
)

#: The contract's module, which marks the folder `contract_folder` returns.
CONTRACT_MODULE = "contract.py"


def root_library(name: str, start: Path) -> Path:
    """The root's `<name>` folder, two above `start`'s folder, holding `<name>.py`.

    Raises `ImportError` naming the library and the one place it was looked for.
    """
    folder = start.parents[2] / name
    if (folder / f"{name}.py").is_file():
        return folder
    raise ImportError(f"listensmith: shared library {name} not found at {folder}")


def library_folders(names: Iterable[str], start: Path) -> list[Path]:
    """The root folder of each library in `names`; ImportError for the first missing."""
    # Looked up as a module global on each call, so one patch of root_library reaches
    # every bootstrap that calls this function.
    return [root_library(name, start) for name in names]


def contract_folder(start: Path) -> Path:
    """The project's `contract/` folder, two levels above `start`'s folder."""
    folder = start.parents[2] / "contract"
    if not (folder / CONTRACT_MODULE).is_file():
        raise ImportError(
            f"listensmith store: shared library contract not found above {start}"
        )
    return folder


_HERE = Path(__file__).resolve()
sys.path += [
    str(folder)
    for folder in [*library_folders(LIBRARIES, _HERE), contract_folder(_HERE)]
]
