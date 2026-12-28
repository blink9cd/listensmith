"""Put the shared libraries the icons tool imports on `sys.path`.

Importing this module is its whole job. For each library in `LIBRARIES` it appends the
folder of that name at the repository root, two levels above this file's folder, when it
holds its marker file. That is one fixed candidate, never a search up the ancestors, so a
same-named folder above the checkout is never imported.

The icons tool's own modules carry the `ic_` prefix, because the project gate type-checks
every folder's modules in one batch, where two same-named modules collide.

Entry point assumptions: imported only; no output and no side effect beyond `sys.path`.
A library that cannot be found raises `ImportError` at import, naming it and where the
search started, so a broken tree fails at once rather than at first use.
"""

from __future__ import annotations

import sys
from pathlib import Path, PurePosixPath
from typing import Final

#: Each library's folder, relative to the repository root, and the
#: module file that marks it: atomic file replacement, the bounded subprocess runner, the
#: Inkscape lookup, swift_gate's run seam (`RunFn`), UTF-8 streams and the `--help`
#: formatter.
LIBRARIES: Final[tuple[tuple[PurePosixPath, str], ...]] = (
    (PurePosixPath("atomic_write"), "atomic_write.py"),
    (PurePosixPath("bounded_run"), "bounded_run.py"),
    (PurePosixPath("inkscape_locate"), "inkscape_locate.py"),
    (PurePosixPath("swift_gate/src"), "swgate_model.py"),
    (PurePosixPath("stdio_utf8"), "stdio_utf8.py"),
    (PurePosixPath("help_formatter"), "help_formatter.py"),
)


def library_folder(relative: PurePosixPath, marker: str, start: Path) -> Path:
    """The root's `relative` folder, two above `start`'s folder, holding `marker`.

    Raises `ImportError` naming the library and the one place it was looked for.
    """
    folder = start.parents[2] / relative
    if (folder / marker).is_file():
        return folder
    raise ImportError(
        f"listensmith icons: shared library {relative} not found at {folder}"
    )


def library_folders(start: Path) -> list[Path]:
    """Every library in `LIBRARIES`, found from `start`."""
    return [library_folder(relative, marker, start) for relative, marker in LIBRARIES]


sys.path += [str(folder) for folder in library_folders(Path(__file__).resolve())]
