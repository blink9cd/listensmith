"""The listensmith insights role: metadata cleanup and deep-cut listening analytics.

`python listensmith.py insights {cleanup,on-this-day,forgotten,albums,skips} ...`.

All commands read the local SQLite store without external network calls. `cleanup`
previews suggested `store_correct` amend/ignore rules by default and applies them only
when `--apply` is passed.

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

import ins_libs  # noqa: E402, F401 - bootstraps store, contract, and shared utilities
import atomic_write  # noqa: E402
import help_formatter  # noqa: E402
import ins_cleanup  # noqa: E402
import ins_discover  # noqa: E402
import ins_read  # noqa: E402
import ins_render  # noqa: E402
import stdio_utf8  # noqa: E402
import store_config  # noqa: E402
import store_db  # noqa: E402

EXIT_OK: Final = 0
EXIT_EMPTY: Final = 1
EXIT_ERROR: Final = 2
DEFAULT_TOP: Final = 10
DEFAULT_OTD_TOP: Final = 5
DEFAULT_QUIET_DAYS: Final = 365
DEFAULT_MIN_PLAYS: Final = 10
DEFAULT_MIN_TRACKS: Final = 4
DEFAULT_MAX_GAP_MINUTES: Final = 15
DEFAULT_MIN_ATTEMPTS: Final = 3
_ISO_DATE_RE: Final = re.compile(r"\d{4}-\d{2}-\d{2}")


def _default_store_path() -> Path:  # pragma: no cover - real home config lookup
    """Resolve the store database path from the user's config or default data dir."""
    return store_config.database_path(store_config.read_config_file(Path.home()))


def _today_utc() -> datetime.date:  # pragma: no cover - wall-clock default date
    """Current UTC date for `--date` defaults."""
    return datetime.datetime.now(datetime.timezone.utc).date()


def _add_common_options(parser: argparse.ArgumentParser) -> None:
    """Add shared `--store`, `--format`, and `--out` options to a subcommand."""
    parser.add_argument(
        "--store",
        type=Path,
        default=None,
        help="Path to listens.sqlite3; uses the configured store when omitted.",
    )
    parser.add_argument(
        "--format",
        dest="output_format",
        choices=("text", "json"),
        default="text",
        help="Output format.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Write output atomically to PATH instead of stdout.",
    )


def _parser(prog: str | None) -> argparse.ArgumentParser:
    """Build the named-options CLI parser for `listensmith insights`."""
    parser = stdio_utf8.EscapingArgumentParser(
        prog=prog,
        description="Local metadata cleanup suggestions and deep-cut listening analytics.",
        epilog=(
            "Prerequisites: Python >= 3.12 and a listensmith store database. "
            "Exit codes: 0 report written · 1 empty result or partial apply failure · "
            "2 invalid arguments or unreadable store. See insights.md."
        ),
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    cln = sub.add_parser(
        "cleanup",
        help="Suggest (or apply) undoable store_correct rules for remasters, feat., and duplicates.",
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    cln.add_argument(
        "--window-seconds",
        type=int,
        default=ins_cleanup.DEFAULT_DUPLICATE_WINDOW_S,
        help="Maximum seconds between cross-player plays to treat as duplicates.",
    )
    cln.add_argument(
        "--apply",
        action="store_true",
        help="Apply suggested corrections to the store as undoable store_correct rows.",
    )
    _add_common_options(cln)

    otd = sub.add_parser(
        "on-this-day",
        help="Show top plays on this calendar month and day across prior years.",
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    otd.add_argument(
        "--date",
        default=None,
        help="Target calendar date (YYYY-MM-DD); defaults to today UTC.",
    )
    otd.add_argument(
        "--top",
        type=int,
        default=DEFAULT_OTD_TOP,
        help="Top artists and tracks per year (>= 1).",
    )
    otd.add_argument(
        "--include-target-year",
        action="store_true",
        help="Include plays from the target year itself alongside prior years.",
    )
    _add_common_options(otd)

    fgt = sub.add_parser(
        "forgotten",
        help="Find high-play artists and albums not played recently.",
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    fgt.add_argument(
        "--date",
        default=None,
        help="Reference date (YYYY-MM-DD); defaults to today UTC.",
    )
    fgt.add_argument(
        "--quiet-days",
        type=int,
        default=DEFAULT_QUIET_DAYS,
        help="Minimum days since last play (>= 1).",
    )
    fgt.add_argument(
        "--min-plays",
        type=int,
        default=DEFAULT_MIN_PLAYS,
        help="Minimum lifetime counted plays (>= 1).",
    )
    fgt.add_argument(
        "--top",
        type=int,
        default=DEFAULT_TOP,
        help="Maximum forgotten artists and albums to return (>= 1).",
    )
    _add_common_options(fgt)

    alb = sub.add_parser(
        "albums",
        help="Measure full-album listening sessions vs. track-hopping.",
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    alb.add_argument(
        "--min-tracks",
        type=int,
        default=DEFAULT_MIN_TRACKS,
        help="Minimum distinct tracks from one album in a qualifying session (>= 2).",
    )
    alb.add_argument(
        "--max-gap-minutes",
        type=int,
        default=DEFAULT_MAX_GAP_MINUTES,
        help="Maximum gap in minutes between consecutive tracks in one session (>= 1).",
    )
    alb.add_argument(
        "--top",
        type=int,
        default=DEFAULT_TOP,
        help="Maximum top full-album listens to show (>= 1).",
    )
    _add_common_options(alb)

    skp = sub.add_parser(
        "skips",
        help="Compute skip rates from locally measured partial plays.",
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    skp.add_argument(
        "--min-attempts",
        type=int,
        default=DEFAULT_MIN_ATTEMPTS,
        help="Minimum measured attempts to include a track or artist (>= 1).",
    )
    skp.add_argument(
        "--top",
        type=int,
        default=DEFAULT_TOP,
        help="Maximum skipped tracks and artists to show (>= 1).",
    )
    _add_common_options(skp)

    return parser


def _resolve_date(raw: str | None) -> datetime.date:
    """Parse strict `YYYY-MM-DD` or return today UTC."""
    if raw is None:
        return _today_utc()
    if not _ISO_DATE_RE.fullmatch(raw):
        raise ValueError(f"--date must be YYYY-MM-DD, got {raw!r}")
    return datetime.date.fromisoformat(raw)


def _run_command(
    args: argparse.Namespace,
    db_path: Path,
    plays: tuple[ins_read.PlayRecord, ...],
) -> tuple[str, int]:
    """Execute the selected subcommand and return `(rendered_output, exit_code)`."""
    if args.command == "cleanup":
        report = ins_cleanup.suggest_cleanups(plays, window_seconds=args.window_seconds)
        applied = (
            ins_cleanup.apply_suggestions(db_path, report.suggestions)
            if args.apply and report.suggestions
            else None
        )
        rendered = ins_render.render_cleanup(
            report, output_format=args.output_format, applied=applied
        )
        code = EXIT_EMPTY if (applied is not None and applied.failed) else EXIT_OK
        return rendered, code

    if args.command == "on-this-day":
        target = _resolve_date(args.date)
        otd = ins_discover.on_this_day(
            plays,
            target_date=target,
            top=args.top,
            include_target_year=args.include_target_year,
        )
        return (
            ins_render.render_on_this_day(otd, output_format=args.output_format),
            EXIT_OK if otd.years else EXIT_EMPTY,
        )

    if args.command == "forgotten":
        ref = _resolve_date(args.date)
        fgt = ins_discover.forgotten_favorites(
            plays,
            reference_date=ref,
            quiet_days=args.quiet_days,
            min_plays=args.min_plays,
            top=args.top,
        )
        return (
            ins_render.render_forgotten(fgt, output_format=args.output_format),
            EXIT_OK if (fgt.artists or fgt.albums) else EXIT_EMPTY,
        )

    if args.command == "albums":
        alb = ins_discover.album_sessions(
            plays,
            min_tracks=args.min_tracks,
            max_gap_minutes=args.max_gap_minutes,
            top=args.top,
        )
        return (
            ins_render.render_albums(alb, output_format=args.output_format),
            EXIT_OK if alb.total_counted_plays > 0 else EXIT_EMPTY,
        )

    skp = ins_discover.skip_analytics(
        plays, min_attempts=args.min_attempts, top=args.top
    )
    return (
        ins_render.render_skips(skp, output_format=args.output_format),
        EXIT_OK if skp.measured_plays > 0 else EXIT_EMPTY,
    )


def main(argv: Sequence[str] | None = None, *, prog: str | None = None) -> int:
    """Run `listensmith insights` and return its exit code (0, 1, or 2)."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    args = _parser(prog).parse_args(argv)
    try:
        db_path = args.store if args.store is not None else _default_store_path()
        plays = ins_read.load_plays(db_path)
        rendered, code = _run_command(args, db_path, plays)
        if args.out is not None:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            atomic_write.replace_text(args.out, rendered)
        else:
            sys.stdout.write(rendered)
    except (
        ValueError,
        store_config.ConfigError,
        sqlite3.Error,
        store_db.StoreError,
        OSError,
    ) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return EXIT_ERROR
    return code


if __name__ == "__main__":  # pragma: no cover - CLI entry point; main() is tested
    sys.exit(main())
