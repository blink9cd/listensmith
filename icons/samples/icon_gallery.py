"""Write every SVG the icons art makes into one folder, with a page showing them side by side.

The hand check of the icons tool: each app's icon at full and small detail, the favicon,
the home-screen icon's source and each unbadged app's menu icon, written fresh from `ic_art` and
`ic_menu` into `--out`, plus an `index.html` laying them out at a few sizes. Nothing in
the tree is touched and nothing is rendered, so it needs no Inkscape; any browser draws
the SVGs.

Entry point assumptions: run as a script, as `icon_gallery.md`
shows; importing it puts the tool's `src/` on `sys.path`.
"""

from __future__ import annotations

import argparse
import html
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

_SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(_SRC))

import ic_libs  # noqa: E402, F401 - puts help_formatter on sys.path
import help_formatter  # noqa: E402 - on sys.path once ic_libs is imported
import ic_art  # noqa: E402 - on sys.path above
import ic_menu  # noqa: E402 - on sys.path above

#: The page that shows every drawing.
INDEX: Final = "index.html"
#: The sides, in CSS pixels, each drawing is shown at: a large icon, a Dock-sized one, a
#: browser tab's favicon, and the size below which the small art takes over.
SIZES: Final = (256, 64, 32, 16)


def drawings() -> dict[str, str]:
    """Each drawing's file name and its SVG text."""
    found = {
        "favicon.svg": ic_art.favicon_svg(),
        "home-icon.svg": ic_art.home_icon_svg(),
    }
    for app in ic_art.APPS:
        found[f"{app}.svg"] = ic_art.app_icon_svg(app, small=False)
        found[f"{app}-small.svg"] = ic_art.app_icon_svg(app, small=True)
    for app in ic_art.UNBADGED_APPS:
        found[f"{app}-menu-icon.svg"] = ic_menu.menu_icon_svg(app)
    return found


def index_page(names: Sequence[str]) -> str:
    """The page showing each named drawing at every size in `SIZES`."""
    rows = "".join(
        f"<tr><th>{html.escape(name)}</th>"
        + "".join(
            f'<td><img src="{html.escape(name)}" width="{side}" height="{side}" alt=""></td>'
            for side in SIZES
        )
        + "</tr>\n"
        for name in names
    )
    return (
        '<!doctype html>\n<html lang="en"><meta charset="utf-8">'
        "<title>listensmith icons</title>\n<table>\n"
        f"{rows}</table>\n</html>\n"
    )


def build_parser() -> argparse.ArgumentParser:
    """The command line: one required output folder."""
    parser = argparse.ArgumentParser(
        description="Write every icon SVG and a page showing them into a folder.",
        epilog="Prerequisites: Python 3.12 or newer. Open the folder's "
        "index.html in a browser to look. Exit 0 once written, 2 on a usage error.",
        formatter_class=help_formatter.UnsetHidingFormatter,
    )
    parser.add_argument(
        "--out", type=Path, required=True, metavar="DIR",
        help="the folder to write into; made when absent",
    )  # fmt: skip
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Write the drawings and the page into `--out`; return 0."""
    out: Path = build_parser().parse_args(argv).out
    out.mkdir(parents=True, exist_ok=True)
    found = drawings()
    for name, text in found.items():
        (out / name).write_text(text, encoding="utf-8", newline="\n")
    (out / INDEX).write_text(index_page(list(found)), encoding="utf-8", newline="\n")
    print(f"open {out / INDEX}")
    return 0


if __name__ == "__main__":  # pragma: no cover - the CLI entry point; main() is tested
    sys.exit(main())
