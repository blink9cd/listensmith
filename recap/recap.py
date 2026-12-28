"""The listensmith recap role: year-in-review and date-range listening analysis.

`python listensmith.py recap [--store PATH] [--year YYYY | --from YYYY-MM-DD --to YYYY-MM-DD]
[--format text|json|html] [--by count|time] [--top N] [--out PATH]`.

Entry point assumptions: run as a script, or imported for `main` by `listensmith.py`.
"""

from __future__ import annotations

import argparse
import datetime
import re
import sqlite3
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

#: This role's private modules.
SRC_DIR: Final = Path(__file__).resolve().parent / "src"
sys.path.insert(0, str(SRC_DIR))

import rc_libs  # noqa: E402, F401 - bootstraps store, linernotes, contract, and shared utilities
import atomic_write  # noqa: E402
import help_formatter  # noqa: E402
import rc_art  # noqa: E402
import rc_html  # noqa: E402
import rc_read  # noqa: E402
import rc_render  # noqa: E402
import rc_stats  # noqa: E402
import stdio_utf8  # noqa: E402
import store_config  # noqa: E402
import store_db  # noqa: E402

EXIT_OK: Final = 0
EXIT_EMPTY: Final = 1
EXIT_ERROR: Final = 2
DEFAULT_TOP: Final = 10
_ISO_DATE_RE: Final = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")


def _default_store_help() -> str:
    """Home-relative store path for `--help` output (never expands machine paths)."""
    return str(
        store_config.database_path(store_config.defaults(store_config.HELP_HOME))
    )


def _default_store_path() -> Path:  # pragma: no cover - real home config lookup
    """Resolve the store database path from the user's config or default data dir."""
    return store_config.database_path(store_config.read_config_file(Path.home()))


def _parser(prog: str | None) -> argparse.ArgumentParser:
    """Build the named-options CLI parser for `listensmith recap`."""
    parser = stdio_utf8.EscapingArgumentParser(
        prog=prog,
        description="Year-in-review and date-range listening analysis from the local store.",
        epilog=(
            "Prerequisites: Python >= 3.12 and a listensmith store database "
            f"(default {_default_store_help()}). "
            "Exit codes: 0 report written · 1 no listens in the selected period · "
            "2 invalid arguments or unreadable store. See recap.md."
        ),
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    parser.add_argument(
        "--store",
        type=Path,
        default=None,
        help=f"Path to listens.sqlite3 (uses configured store, default {_default_store_help()}).",
    )
    parser.add_argument(
        "--year", type=int, default=None, help="Calendar year to summarize (e.g. 2026)."
    )
    parser.add_argument(
        "--from",
        dest="date_from",
        default=None,
        help="Inclusive start date (YYYY-MM-DD).",
    )
    parser.add_argument(
        "--to", dest="date_to", default=None, help="Inclusive end date (YYYY-MM-DD)."
    )
    parser.add_argument(
        "--format",
        dest="output_format",
        choices=("text", "json", "html"),
        default="text",
        help="Output format.",
    )
    parser.add_argument(
        "--by",
        dest="rank_by",
        choices=("count", "time"),
        default="count",
        help="Rank top artists, albums, and tracks by play count or listening time.",
    )
    parser.add_argument(
        "--top", type=int, default=DEFAULT_TOP, help="Entries per top list (>= 1)."
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Write output atomically to PATH instead of stdout.",
    )
    return parser


def _parse_date(raw: str) -> datetime.date:
    """Parse strict `YYYY-MM-DD` or raise ValueError."""
    if not _ISO_DATE_RE.match(raw):
        raise ValueError(f"date must be YYYY-MM-DD, got {raw!r}")
    return datetime.date.fromisoformat(raw)


def _resolve_range(
    year: int | None, date_from: str | None, date_to: str | None
) -> tuple[datetime.date | None, datetime.date | None, str]:
    """Validate and turn `--year` / `--from` / `--to` into `(start, end, label)`."""
    if year is not None and (date_from is not None or date_to is not None):
        raise ValueError("--year cannot be combined with --from or --to")
    if year is not None:
        return datetime.date(year, 1, 1), datetime.date(year, 12, 31), str(year)
    start = _parse_date(date_from) if date_from is not None else None
    end = _parse_date(date_to) if date_to is not None else None
    if start is not None and end is not None and start > end:
        raise ValueError("--from date must not be after --to date")
    if start is None and end is None:
        return None, None, "All Time"
    return (
        start,
        end,
        f"{start.isoformat() if start else 'start'} to {end.isoformat() if end else 'now'}",
    )


def main(argv: Sequence[str] | None = None, *, prog: str | None = None) -> int:
    """Run `listensmith recap` and return its exit code (0, 1, or 2)."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    args = _parser(prog).parse_args(argv)
    if args.top < 1:
        print("ERROR: --top must be at least 1", file=sys.stderr)
        return EXIT_ERROR
    try:
        start, end, label = _resolve_range(args.year, args.date_from, args.date_to)
    except ValueError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return EXIT_ERROR

    db_path = args.store if args.store is not None else _default_store_path()
    try:
        all_listens = rc_read.read_listens(db_path)
    except (store_db.StoreError, sqlite3.Error, OSError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return EXIT_ERROR

    period = rc_stats.filter_listens(all_listens, start=start, end=end)
    report = rc_stats.build_recap(
        period,
        period_label=label,
        all_listens=all_listens,
        rank_by=args.rank_by,
        top_n=args.top,
    )
    if report is None:
        print(f"No listens found for {label}.", file=sys.stderr)
        return EXIT_EMPTY

    if args.output_format == "json":
        rendered = rc_render.render_json(report)
    elif args.output_format == "html":
        art = rc_art.load_recap_art(
            report, period, paths=rc_art.linernotes_paths_for_store(db_path)
        )
        rendered = rc_html.render_html(report, art=art)
    else:
        rendered = rc_render.render_text(report)

    if args.out is not None:
        try:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            atomic_write.replace_text(args.out, rendered)
        except OSError as error:
            print(f"ERROR: {error}", file=sys.stderr)
            return EXIT_ERROR
    else:
        sys.stdout.write(rendered)
    return EXIT_OK


if __name__ == "__main__":  # pragma: no cover - direct CLI entry point
    raise SystemExit(main())
