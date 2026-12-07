"""Put the shared libraries the icons tool imports on `sys.path`.

Importing this module is its whole job. For each library in `LIBRARIES` it searches
upward from this file and appends the NEAREST folder holding it, in either of two shapes:
`utilities/<name>/` in this tree, or `<name>/` directly under the root of an export that
vendors it. Each library is marked by its own module file, so a folder of the same name
that is not the library is passed over.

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

#: Each library's folder, relative to `utilities/` here or to an export's root, and the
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
#: Where a shared library lives below an ancestor in this tree.
UTILITIES: Final = "utilities"


def library_folder(relative: PurePosixPath, marker: str, start: Path) -> Path:
    """The nearest folder above `start` holding `relative/marker`, in either shape.

    Raises `ImportError` naming the library and where the search started.
    """
    for ancestor in start.parents:
        for base in (ancestor / UTILITIES, ancestor):
            folder = base.joinpath(*relative.parts)
            if (folder / marker).is_file():
                return folder
    raise ImportError(
        f"listensmith icons: shared library {relative} not found above {start}"
    )


def library_folders(start: Path) -> list[Path]:
    """Every library in `LIBRARIES`, found from `start`."""
    return [library_folder(relative, marker, start) for relative, marker in LIBRARIES]


sys.path += [str(folder) for folder in library_folders(Path(__file__).resolve())]
