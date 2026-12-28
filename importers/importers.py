"""The listensmith import role: import historical listens from external services.

`python listensmith.py import {spotify,lastfm,apple-music,ytm} ...`.

Parses Spotify Extended Streaming History, Last.fm scrobble archives (live API or offline
JSON), Apple Music Privacy Export CSV/ZIPs, and Google Takeout YouTube Music watch-history
exports into contract-valid ListenBrainz `import` records and either ingests them into the
local SQLite store or writes atomic JSON batch files for `store import`.

Entry point assumptions: run as a script, or imported for `main` by `listensmith.py`.
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

#: This role's private modules.
SRC_DIR: Final = Path(__file__).resolve().parent / "src"
sys.path.insert(0, str(SRC_DIR))

import imp_libs  # noqa: E402, F401 - bootstraps store, contract, and shared utilities
import contract  # noqa: E402
import help_formatter  # noqa: E402
import imp_apple_music  # noqa: E402
import imp_lastfm  # noqa: E402
import imp_pipeline  # noqa: E402
import imp_spotify  # noqa: E402
import imp_ytm  # noqa: E402
import stdio_utf8  # noqa: E402
import store_config  # noqa: E402
import store_db  # noqa: E402

EXIT_OK: Final = 0
EXIT_PARTIAL: Final = 1
EXIT_ERROR: Final = 2
LASTFM_API_KEY_ENV: Final = "LASTFM_API_KEY"


def _default_store_path() -> Path:  # pragma: no cover - real home config lookup
    """Resolve the store database path from the user's config or default data dir."""
    return store_config.database_path(store_config.read_config_file(Path.home()))


def _add_delivery_options(parser: argparse.ArgumentParser) -> None:
    """Add shared `--store`, `--out`, and `--dry-run` options to a source subparser."""
    parser.add_argument(
        "--store",
        type=Path,
        default=None,
        help="Path to listens.sqlite3 to ingest directly; uses the configured store when omitted.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Write validated listen_type=import JSON batches to DIR instead of ingesting.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Parse and validate without writing to any store or output folder.",
    )


def _parser(prog: str | None) -> argparse.ArgumentParser:
    """Build the named-options CLI parser for `listensmith import`."""
    parser = stdio_utf8.EscapingArgumentParser(
        prog=prog,
        description="Import historical listens from Spotify, Last.fm, Apple Music, or YouTube Music.",
        epilog=(
            "Prerequisites: Python >= 3.12 and either an export archive/file or Last.fm "
            "API credentials. Exit codes: 0 imported · 1 partial errors or refused batches · "
            "2 invalid arguments, unreadable input, or store error. See importers.md."
        ),
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    sub = parser.add_subparsers(dest="source", required=True, metavar="SOURCE")

    sp = sub.add_parser(
        "spotify",
        help="Import Spotify Extended Streaming History (.zip, folder, or .json).",
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    sp.add_argument(
        "--input",
        type=Path,
        required=True,
        help="Path to Spotify Extended Streaming History .zip, folder, or .json file.",
    )
    sp.add_argument(
        "--min-seconds",
        type=int,
        default=imp_spotify.DEFAULT_MIN_SECONDS,
        help="Minimum milliseconds/1000 heard to keep a play.",
    )
    sp.add_argument(
        "--include-podcasts",
        action="store_true",
        help="Also import podcast episodes as ls_media_type=podcast.",
    )
    _add_delivery_options(sp)

    lfm = sub.add_parser(
        "lastfm",
        help="Import Last.fm scrobble archive (live API or offline JSON file).",
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    lfm.add_argument(
        "--input",
        type=Path,
        default=None,
        help="Offline Last.fm recent-tracks JSON file (skips API requests).",
    )
    lfm.add_argument(
        "--username",
        default=None,
        help="Public Last.fm username to fetch via user.getRecentTracks.",
    )
    lfm.add_argument(
        "--api-key",
        default=None,
        help=f"Last.fm API key (falls back to ${LASTFM_API_KEY_ENV}).",
    )
    lfm.add_argument(
        "--from",
        dest="date_from",
        default=None,
        help="Inclusive start timestamp (ISO-8601 UTC, e.g. 2024-01-01T00:00:00Z).",
    )
    lfm.add_argument(
        "--to",
        dest="date_to",
        default=None,
        help="Inclusive end timestamp (ISO-8601 UTC, e.g. 2024-12-31T23:59:59Z).",
    )
    lfm.add_argument(
        "--state",
        type=Path,
        default=None,
        help="Path to a JSON resume checkpoint file for interrupted API fetches.",
    )
    _add_delivery_options(lfm)

    am = sub.add_parser(
        "apple-music",
        help="Import Apple Music Privacy Export (Play Activity .csv, folder, or .zip).",
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    am.add_argument(
        "--input",
        type=Path,
        required=True,
        help="Path to Apple Music Play Activity .csv, folder, or .zip archive.",
    )
    _add_delivery_options(am)

    ytm = sub.add_parser(
        "ytm",
        help="Import Google Takeout YouTube Music watch-history (.json, folder, or .zip).",
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    ytm.add_argument(
        "--input",
        type=Path,
        required=True,
        help="Path to Google Takeout watch-history.json, folder, or .zip archive.",
    )
    _add_delivery_options(ytm)

    return parser


def _parse_optional_iso(raw: str | None, flag: str) -> int | None:
    """Parse an optional ISO-8601 CLI bound or raise `imp_pipeline.InputError`."""
    if raw is None:
        return None
    parsed = imp_pipeline.parse_iso_timestamp(raw)
    if parsed is None:
        raise imp_pipeline.InputError(
            f"{flag} must be a timezone-aware ISO-8601 timestamp (e.g. 2025-01-01T00:00:00Z)"
        )
    return parsed


def _load_lastfm(
    args: argparse.Namespace,
    version: str,
    *,
    on_page: Callable[[imp_pipeline.ParseOutcome], None] | None = None,
) -> imp_pipeline.ParseOutcome:
    """Dispatch `import lastfm` to either offline file loading or live API fetch."""
    if args.input is not None:
        live_flags = [
            flag
            for flag, value in (
                ("--username", args.username),
                ("--from", args.date_from),
                ("--to", args.date_to),
                ("--state", args.state),
                ("--api-key", args.api_key),
            )
            if value is not None
        ]
        if live_flags:
            raise imp_pipeline.InputError(
                f"cannot combine --input with {', '.join(live_flags)}"
            )
        return imp_lastfm.load_lastfm_file(args.input, client_version=version)
    if not args.username:
        raise imp_pipeline.InputError(
            "lastfm requires either --input FILE or --username USER"
        )
    api_key = (args.api_key or "").strip() or os.environ.get(
        LASTFM_API_KEY_ENV, ""
    ).strip()
    if not api_key:
        raise imp_pipeline.InputError(
            f"lastfm live fetch requires --api-key or {LASTFM_API_KEY_ENV}"
        )
    date_from = _parse_optional_iso(args.date_from, "--from")
    date_to = _parse_optional_iso(args.date_to, "--to")
    if date_from is not None and date_to is not None and date_from > date_to:
        raise imp_pipeline.InputError("--from must not be after --to")
    state_file = None if args.dry_run else args.state
    return imp_lastfm.fetch_lastfm_history(
        username=args.username,
        api_key=api_key,
        date_from=date_from,
        date_to=date_to,
        state_file=state_file,
        client_version=version,
        on_page=on_page,
    )


def _next_out_index(out_dir: Path, source: str) -> int:
    """Return one past the highest existing `<source>-import-NNNNN.json` index."""
    if not out_dir.is_dir():
        return 1
    prefix = f"{source}-import-"
    highest = 0
    for child in out_dir.iterdir():
        name = child.name
        if name.startswith(prefix) and name.endswith(".json"):
            stem = name[len(prefix) : -len(".json")]
            if stem.isascii() and stem.isdigit():
                highest = max(highest, int(stem))
    return highest + 1


def _merge_summaries(
    summaries: Sequence[imp_pipeline.ImportSummary], source: str
) -> imp_pipeline.ImportSummary:
    """Aggregate per-page `ImportSummary` results into one combined summary."""
    skipped: dict[str, int] = {}
    errors: list[str] = []
    for item in summaries:
        for reason, count in item.skipped.items():
            skipped[reason] = skipped.get(reason, 0) + count
        errors.extend(item.errors)
    return imp_pipeline.ImportSummary(
        source=source,
        parsed=sum(item.parsed for item in summaries),
        accepted=sum(item.accepted for item in summaries),
        repeats=sum(item.repeats for item in summaries),
        conflicts=sum(item.conflicts for item in summaries),
        refused=sum(item.refused for item in summaries),
        written_files=sum(item.written_files for item in summaries),
        skipped=skipped,
        errors=tuple(errors),
        dry_run=False,
    )


def _run_lastfm_incremental(
    args: argparse.Namespace, version: str
) -> imp_pipeline.ImportSummary:
    """Persist each fetched Last.fm page before the checkpoint advances."""
    page_summaries: list[imp_pipeline.ImportSummary] = []
    if args.out is not None:
        next_idx = _next_out_index(args.out, imp_lastfm.SOURCE_NAME)

        def _persist_page(page_outcome: imp_pipeline.ParseOutcome) -> None:
            nonlocal next_idx
            page_summary = imp_pipeline.deliver_to_dir(
                page_outcome, args.out, start_index=next_idx
            )
            next_idx += page_summary.written_files
            page_summaries.append(page_summary)
    else:
        db_path = args.store if args.store is not None else _default_store_path()

        def _persist_page(page_outcome: imp_pipeline.ParseOutcome) -> None:
            page_summaries.append(imp_pipeline.deliver_to_store(page_outcome, db_path))

    _load_lastfm(args, version, on_page=_persist_page)
    return _merge_summaries(page_summaries, imp_lastfm.SOURCE_NAME)


def _load_source(args: argparse.Namespace, version: str) -> imp_pipeline.ParseOutcome:
    """Parse listens from the selected source subcommand."""
    if args.source == "spotify":
        if args.min_seconds < 0:
            raise imp_pipeline.InputError("--min-seconds must be >= 0")
        return imp_spotify.load_spotify_export(
            args.input,
            min_seconds=args.min_seconds,
            include_podcasts=args.include_podcasts,
            client_version=version,
        )
    if args.source == "lastfm":
        return _load_lastfm(args, version)
    if args.source == "apple-music":
        return imp_apple_music.load_apple_music_export(
            args.input, client_version=version
        )
    return imp_ytm.load_ytm_export(args.input, client_version=version)


def _deliver(
    outcome: imp_pipeline.ParseOutcome, args: argparse.Namespace
) -> imp_pipeline.ImportSummary:
    """Deliver `outcome` according to `--dry-run`, `--out`, or `--store`."""
    if args.dry_run:
        return imp_pipeline.dry_run_summary(outcome)
    if args.out is not None:
        return imp_pipeline.deliver_to_dir(outcome, args.out)
    db_path = args.store if args.store is not None else _default_store_path()
    return imp_pipeline.deliver_to_store(outcome, db_path)


def main(argv: Sequence[str] | None = None, *, prog: str | None = None) -> int:
    """Run `listensmith import` and return its exit code (0, 1, or 2)."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    args = _parser(prog).parse_args(argv)
    if args.out is not None and args.store is not None:
        print("ERROR: cannot combine --out with --store", file=sys.stderr)
        return EXIT_ERROR
    version = contract.project_version()
    try:
        if (
            args.source == "lastfm"
            and args.input is None
            and args.state is not None
            and not args.dry_run
        ):
            summary = _run_lastfm_incremental(args, version)
        else:
            outcome = _load_source(args, version)
            summary = _deliver(outcome, args)
    except (
        ValueError,
        store_config.ConfigError,
        sqlite3.Error,
        imp_pipeline.InputError,
        store_db.StoreError,
        OSError,
    ) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return EXIT_ERROR
    print(imp_pipeline.format_summary(summary))
    if summary.refused > 0 or summary.errors:
        return EXIT_PARTIAL
    return EXIT_OK


if __name__ == "__main__":  # pragma: no cover - CLI entry point; main() is tested
    sys.exit(main())
