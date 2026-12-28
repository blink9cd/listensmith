"""The listensmith compare role: taste-card export, Blend matching, and shareable SVGs.

`python listensmith.py compare export [--store PATH] [--label NAME] [--top N] [--out FILE]`
`python listensmith.py compare match --right PROFILE [--left PROFILE] [--store PATH] [--api-key KEY] [--top N] [--format text|json|html] [--out FILE]`
`python listensmith.py compare collage [--store PATH | --card FILE] [--grid 3|5] [--title TEXT] [--out FILE]`
`python listensmith.py compare receipt [--store PATH | --card FILE] [--title TEXT] [--top N] [--out FILE]`

Entry point assumptions: run as a script, or imported for `main` by `listensmith.py`.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

#: This role's private modules.
SRC_DIR: Final = Path(__file__).resolve().parent / "src"
sys.path.insert(0, str(SRC_DIR))

import cmp_libs  # noqa: E402, F401 - bootstraps sibling roles and shared utilities
import atomic_write  # noqa: E402
import cmp_card  # noqa: E402
import cmp_types  # noqa: E402
import cmp_visuals  # noqa: E402
import help_formatter  # noqa: E402
import stdio_utf8  # noqa: E402
import store_config  # noqa: E402
import store_db  # noqa: E402

EXIT_OK: Final = 0
EXIT_ERROR: Final = 2
ENV_API_KEY: Final = "LASTFM_API_KEY"
DEFAULT_LABEL: Final = "My Library"


def _default_store_path() -> Path:  # pragma: no cover - real home config lookup
    """Resolve the store database path from the user's config or default data dir."""
    return store_config.database_path(store_config.read_config_file(Path.home()))


def _parser(prog: str | None) -> argparse.ArgumentParser:
    """Build the named-options CLI parser for `listensmith compare`."""
    parser = stdio_utf8.EscapingArgumentParser(
        prog=prog,
        description="Privacy-safe taste-card export, multi-source Blend matching, and offline SVG share cards.",
        epilog=(
            "Prerequisites: Python >= 3.12 and a listensmith store database (or taste-card JSON). "
            "Profiles accept `store`, `lastfm:<user>`, `listenbrainz:<user>`, or a taste-card file path. "
            "Exit codes: 0 ok · 2 invalid arguments, unreadable input, or network error. See compare.md."
        ),
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    exp = sub.add_parser(
        "export",
        help="Export a privacy-safe taste-card.json (counts only; no timestamps or paths).",
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    exp.add_argument(
        "--store",
        type=Path,
        default=None,
        help="Path to listens.sqlite3; uses configured store when omitted.",
    )
    exp.add_argument(
        "--label",
        default=DEFAULT_LABEL,
        help="Display label stamped onto the taste card.",
    )
    exp.add_argument(
        "--top",
        type=int,
        default=cmp_card.DEFAULT_TOP,
        help="Top artists, albums, and tracks to include (>= 1).",
    )
    exp.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Write taste-card JSON atomically to FILE instead of stdout.",
    )

    mtc = sub.add_parser(
        "match",
        help="Compare two profiles (store, taste-card.json, lastfm:USER, or listenbrainz:USER).",
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    mtc.add_argument(
        "--left",
        default="store",
        metavar="PROFILE",
        help="Left profile (`store`, `lastfm:USER`, `listenbrainz:USER`, or file path).",
    )
    mtc.add_argument(
        "--right",
        required=True,
        metavar="PROFILE",
        help="Right profile (`store`, `lastfm:USER`, `listenbrainz:USER`, or file path).",
    )
    mtc.add_argument(
        "--store",
        type=Path,
        default=None,
        help="Path to listens.sqlite3 used when a profile is `store`.",
    )
    mtc.add_argument(
        "--api-key",
        default=None,
        help=f"Last.fm API key when comparing against `lastfm:USER` (falls back to ${ENV_API_KEY}).",
    )
    mtc.add_argument(
        "--top",
        type=int,
        default=10,
        help="Maximum shared artists and recommendations to include (>= 1).",
    )
    mtc.add_argument(
        "--format",
        dest="output_format",
        choices=("text", "json", "html"),
        default="text",
        help="Output format.",
    )
    mtc.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Write output atomically to FILE instead of stdout.",
    )

    col = sub.add_parser(
        "collage",
        help="Render an offline 3x3 or 5x5 SVG album cover collage.",
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    col.add_argument(
        "--store",
        type=Path,
        default=None,
        help="Path to listens.sqlite3; ignored when --card is provided.",
    )
    col.add_argument(
        "--card",
        type=Path,
        default=None,
        help="Taste-card JSON file to render instead of reading the store.",
    )
    col.add_argument(
        "--grid",
        type=int,
        choices=(3, 5),
        default=3,
        help="Grid size (3 for 3x3, 5 for 5x5).",
    )
    col.add_argument(
        "--title",
        default=None,
        help="Optional header title for the collage SVG.",
    )
    col.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Write SVG atomically to FILE instead of stdout.",
    )

    rcp = sub.add_parser(
        "receipt",
        help="Render an offline 9:16 Listening Receipt SVG.",
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    rcp.add_argument(
        "--store",
        type=Path,
        default=None,
        help="Path to listens.sqlite3; ignored when --card is provided.",
    )
    rcp.add_argument(
        "--card",
        type=Path,
        default=None,
        help="Taste-card JSON file to render instead of reading the store.",
    )
    rcp.add_argument(
        "--title",
        default="LISTENSMITH RECEIPT",
        help="Header title for the receipt SVG.",
    )
    rcp.add_argument(
        "--top",
        type=int,
        default=10,
        help="Number of receipt lines (1-20).",
    )
    rcp.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Write SVG atomically to FILE instead of stdout.",
    )
    return parser


def _resolve_profile(
    profile: str, *, store_path: Path | None, api_key: str
) -> cmp_types.TasteCard:
    """Resolve `store`, `lastfm:<user>`, `listenbrainz:<user>`, or a taste-card file path."""
    if profile == "store":
        db = store_path if store_path is not None else _default_store_path()
        return cmp_card.build_taste_card_from_store(db)
    if profile.startswith("lastfm:"):
        user = profile.removeprefix("lastfm:").strip()
        if not api_key:
            raise ValueError(
                f"comparing against lastfm:{user} requires --api-key or ${ENV_API_KEY}"
            )
        return cmp_card.fetch_lastfm_taste_card(user, api_key=api_key)
    if profile.startswith("listenbrainz:"):
        user = profile.removeprefix("listenbrainz:").strip()
        return cmp_card.fetch_listenbrainz_taste_card(user)
    return cmp_card.load_taste_card_file(Path(profile))


def _card_from_args(args: argparse.Namespace) -> cmp_types.TasteCard:
    """Load a `TasteCard` from `--card` or `--store`."""
    if args.card is not None:
        return cmp_card.load_taste_card_file(args.card)
    db = args.store if args.store is not None else _default_store_path()
    return cmp_card.build_taste_card_from_store(db)


def _write_or_print(text: str, out_path: Path | None) -> None:
    """Write `text` atomically to `out_path` or emit to stdout."""
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write.replace_text(out_path, text)
    else:
        sys.stdout.write(text)


def main(argv: Sequence[str] | None = None, *, prog: str | None = None) -> int:
    """Run `listensmith compare` and return its exit code (0 or 2)."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    args = _parser(prog).parse_args(argv)
    try:
        if args.command == "export":
            db = args.store if args.store is not None else _default_store_path()
            card = cmp_card.build_taste_card_from_store(
                db, label=args.label, top=args.top
            )
            rendered = json.dumps(card.to_dict(), ensure_ascii=False, indent=2) + "\n"
        elif args.command == "match":
            api_key = (args.api_key or "").strip() or os.environ.get(
                ENV_API_KEY, ""
            ).strip()
            left = _resolve_profile(args.left, store_path=args.store, api_key=api_key)
            right = _resolve_profile(args.right, store_path=args.store, api_key=api_key)
            report = cmp_card.compare_cards(left, right, top=args.top)
            if args.output_format == "json":
                rendered = (
                    json.dumps(report.to_dict(), ensure_ascii=False, indent=2) + "\n"
                )
            elif args.output_format == "html":
                rendered = cmp_visuals.render_compare_html(report)
            else:
                rendered = cmp_visuals.render_compare_markdown(report)
        elif args.command == "collage":
            card = _card_from_args(args)
            rendered = cmp_visuals.render_album_collage_svg(
                card, grid=args.grid, title=args.title
            )
        else:
            card = _card_from_args(args)
            rendered = cmp_visuals.render_listening_receipt_svg(
                card, title=args.title, top=args.top
            )
        _write_or_print(rendered, args.out)
    except (
        ValueError,
        store_config.ConfigError,
        sqlite3.Error,
        store_db.StoreError,
        OSError,
    ) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return EXIT_ERROR
    return EXIT_OK


if __name__ == "__main__":  # pragma: no cover - CLI entry point; main() is tested
    sys.exit(main())
