"""listensmith's icons: write every committed icon output from the one art module, or check them.

`--mode write` regenerates every output whose project is in the tree (each app's two
SVGs, the live page's favicon and its home-screen PNG) and the manifest recording the
PNG's source; `--mode check` says whether each is current, and never renders. The art is
`src/ic_art.py`; where each output goes and how each is judged is `src/ic_outputs.py`;
`icons.md` holds the rule (edit the art, write, commit every changed output with it).

The tool's modules live in the private `src/` folder beside this file, with the `ic_`
prefix. Importing this module puts `src/` on `sys.path`, and `ic_libs` there puts the
shared libraries on it too.

Entry point assumptions: run as a script with Python 3.12 or newer, or imported for `main`
by the suites. A refusal (no root, an unreadable manifest, Inkscape failing) is one
`ERROR:` line on stderr and exit 2; any other exception is a bug and propagates.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

#: This tool's private modules.
SRC_DIR: Final = Path(__file__).resolve().parent / "src"

sys.path.insert(0, str(SRC_DIR))

import ic_libs  # noqa: E402, F401 - after the bootstrap; puts the shared libraries on sys.path
import help_formatter  # noqa: E402 - on sys.path once ic_libs is imported
import ic_outputs  # noqa: E402 - on sys.path above
import stdio_utf8  # noqa: E402 - on sys.path once ic_libs is imported
from bounded_run import run_bounded  # noqa: E402 - on sys.path once ic_libs is imported
from swgate_model import RunFn  # noqa: E402 - on sys.path once ic_libs is imported

EXIT_OK: Final = 0
EXIT_STALE: Final = 1
EXIT_CANNOT: Final = 2
#: The refusals a mode meets: each is one ERROR line and exit 2.
REFUSALS: Final = (
    ic_outputs.RootNotFound,
    ic_outputs.ManifestError,
    ic_outputs.RenderError,
)
_EPILOG: Final = (
    "Prerequisites: Inkscape, for --mode write only (found through $INKSCAPE, then on "
    "PATH, then as the macOS app). Run order: edit src/ic_art.py, run --mode write, and commit every "
    "output it changed with the edit; --mode check, which the suite also runs over the "
    "real tree, then exits 0. Exit codes: 0 current or written; 1 stale (check); 2 "
    "cannot judge or write (no root found, the manifest unreadable, or Inkscape failing). "
    "See icons.md."
)


def real_run(
    argv: Sequence[str], *, cwd: Path, timeout: float
) -> subprocess.CompletedProcess[str]:  # pragma: no cover - the real host seam
    """Run `argv` in `cwd` on this machine, bounded, with its whole tree killed past `timeout`."""
    return run_bounded(argv, timeout=timeout, cwd=cwd)


def default_root() -> Path:
    """The nearest root above this file, a repository's or an export's (`find_root`)."""
    return ic_outputs.find_root(Path(__file__))


def given_root(path: Path) -> Path:
    """`--root`'s value, which must itself be a repository or export root; else RootNotFound."""
    if not ic_outputs.is_tree_root(path):
        raise ic_outputs.RootNotFound(
            f"no {ic_outputs.PROJECT} or export of it in {path}"
        )
    return path


def build_parser(prog: str | None = None) -> argparse.ArgumentParser:
    """The command line, named `prog` (argv[0]'s file name when None)."""
    parser = stdio_utf8.EscapingArgumentParser(
        prog=prog,
        description="Write or check listensmith's committed icon outputs.",
        epilog=_EPILOG,
        formatter_class=help_formatter.UnsetHidingFormatter,
    )
    parser.add_argument(
        "--mode", required=True, choices=("write", "check"),
        help="write: regenerate every present output and the manifest; check: exit 0 "
        "when every present output is current, 1 naming each stale one",
    )  # fmt: skip
    parser.add_argument(
        "--root", type=Path, metavar="PATH",
        help="the repository root, or an export of listensmith's root; found upward "
        "from this file (the folder holding projects/listensmith, or else the one "
        "holding listensmith.py) when left out",
    )  # fmt: skip
    return parser


def _print_skipped(root: Path) -> int:
    """Print one `skipped:` line per target whose project is absent; return the count."""
    names = ic_outputs.skipped(root)
    for path in names:
        print(
            f"skipped: {path} ({ic_outputs.project_of(path)} is absent from this tree)"
        )
    return len(names)


def run_write(root: Path, run: RunFn) -> int:
    """Write every present output and the manifest; return the exit code."""
    manifest = ic_outputs.write_all(root, run=run)
    ic_outputs.write_manifest(root, manifest)
    absent = set(ic_outputs.skipped(root))
    written = [
        p for p in [*ic_outputs.svg_targets(), ic_outputs.PNG_TARGET] if p not in absent
    ]
    for path in written:
        print(f"wrote: {path}")
    count = _print_skipped(root)
    print(f"icons: wrote {len(written)}, skipped {count}")
    return EXIT_OK


def run_check(root: Path) -> int:
    """Name each stale output; return 0 when none is, else 1."""
    found = ic_outputs.stale(root, ic_outputs.read_manifest(root))
    for path in found:
        print(f"stale: {path}")
    count = _print_skipped(root)
    total = len(ic_outputs.svg_targets()) + 1
    current = total - len(found) - count
    print(f"icons: {current} current, {len(found)} stale, {count} skipped")
    if found:
        print("run icons.py --mode write and commit every output it changes")
        return EXIT_STALE
    return EXIT_OK


def main(
    argv: Sequence[str] | None = None,
    *,
    prog: str | None = None,
    run: RunFn | None = None,
) -> int:
    """Run one mode and return its exit code; `run` replaces the real process seam."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    args = build_parser(prog).parse_args(argv)
    try:
        root = default_root() if args.root is None else given_root(args.root)
        if args.mode == "write":
            return run_write(root, real_run if run is None else run)
        return run_check(root)
    except REFUSALS as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return EXIT_CANNOT


if __name__ == "__main__":  # pragma: no cover - the CLI entry point; main() is tested
    sys.exit(main())
