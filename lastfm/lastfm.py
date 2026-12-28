"""The listensmith lastfm role: read-only enrichment cache, obscurity/genre stats, and outbound bridge.

`python listensmith.py lastfm enrich [--store PATH] [--cache PATH] [--api-key KEY] ...`
`python listensmith.py lastfm stats [--store PATH] [--cache PATH] [--top N] [--format text|json]`
`python listensmith.py lastfm bridge [--store PATH] [--state PATH] [--api-key KEY ...] [--lb-token TOKEN] [--dry-run]`

Entry point assumptions: run as a script, or imported for `main` by `listensmith.py`.
"""

from __future__ import annotations

import argparse
import datetime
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

import lfm_libs  # noqa: E402, F401 - bootstraps sibling roles and shared utilities
import atomic_write  # noqa: E402
import help_formatter  # noqa: E402
import lfm_bridge  # noqa: E402
import lfm_cache  # noqa: E402
import stdio_utf8  # noqa: E402
import store_config  # noqa: E402
import store_db  # noqa: E402

EXIT_OK: Final = 0
EXIT_PARTIAL: Final = 1
EXIT_ERROR: Final = 2
CACHE_NAME: Final = "enrichment.sqlite3"
BRIDGE_STATE_NAME: Final = "bridge_state.json"

ENV_API_KEY: Final = "LASTFM_API_KEY"
ENV_API_SECRET: Final = "LASTFM_API_SECRET"
ENV_SESSION_KEY: Final = "LASTFM_SESSION_KEY"
ENV_LB_TOKEN: Final = "LISTENBRAINZ_TOKEN"
#: Contract timestamp bounds matching `contract/schemas/common.schema.json`.
MIN_LISTENED_AT: Final = 1033430400
MAX_LISTENED_AT: Final = 253402300799


def _default_data_dir() -> Path:  # pragma: no cover - real home config lookup
    """Resolve the user's configured Listensmith data folder."""
    return store_config.read_config_file(Path.home()).data_dir


def _resolve_store(raw: Path | None) -> Path:
    """Return `raw` or the configured `listens.sqlite3` path."""
    return raw if raw is not None else _default_data_dir() / store_config.DATABASE_NAME


def _resolve_sibling(raw: Path | None, store_path: Path, filename: str) -> Path:
    """Return `raw` or `filename` beside `store_path`."""
    return raw if raw is not None else store_path.parent / filename


def _parser(prog: str | None) -> argparse.ArgumentParser:
    """Build the named-options CLI parser for `listensmith lastfm`."""
    parser = stdio_utf8.EscapingArgumentParser(
        prog=prog,
        description="Read-only Last.fm enrichment cache, obscurity/genre stats, and optional scrobbler bridge.",
        epilog=(
            "Prerequisites: Python >= 3.12 and a listensmith store database. "
            "Credentials may be supplied via environment variables "
            f"({ENV_API_KEY}, {ENV_API_SECRET}, {ENV_SESSION_KEY}, {ENV_LB_TOKEN}). "
            "Exit codes: 0 ok · 1 partial errors or empty stats · 2 invalid arguments or store error. "
            "See lastfm.md."
        ),
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    enr = sub.add_parser(
        "enrich",
        help="Fetch global listener counts, playcounts, and crowd tags into the local cache.",
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    enr.add_argument(
        "--store",
        type=Path,
        default=None,
        help="Path to listens.sqlite3; uses configured store when omitted.",
    )
    enr.add_argument(
        "--cache",
        type=Path,
        default=None,
        help="Path to enrichment.sqlite3; placed beside the store when omitted.",
    )
    enr.add_argument(
        "--api-key",
        default=None,
        help=f"Last.fm API key (falls back to ${ENV_API_KEY}).",
    )
    enr.add_argument(
        "--max-artists",
        type=int,
        default=lfm_cache.DEFAULT_MAX_ARTISTS,
        help="Maximum top artists to check (>= 1).",
    )
    enr.add_argument(
        "--ttl-days",
        type=int,
        default=lfm_cache.DEFAULT_TTL_DAYS,
        help="Skip artists cached within this many days (>= 1).",
    )
    enr.add_argument(
        "--format",
        dest="output_format",
        choices=("text", "json"),
        default="text",
        help="Output format.",
    )

    sts = sub.add_parser(
        "stats",
        help="Compute offline obscurity score, genre breakdown, and cult favorites from the local cache.",
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    sts.add_argument(
        "--store",
        type=Path,
        default=None,
        help="Path to listens.sqlite3; uses configured store when omitted.",
    )
    sts.add_argument(
        "--cache",
        type=Path,
        default=None,
        help="Path to enrichment.sqlite3; placed beside the store when omitted.",
    )
    sts.add_argument(
        "--top",
        type=int,
        default=10,
        help="Entries per ranked list (>= 1).",
    )
    sts.add_argument(
        "--format",
        dest="output_format",
        choices=("text", "json"),
        default="text",
        help="Output format.",
    )
    sts.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Write output atomically to PATH instead of stdout.",
    )

    brg = sub.add_parser(
        "bridge",
        help="Mirror new counted listens to Last.fm and/or ListenBrainz with a local retry queue.",
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    brg.add_argument(
        "--store",
        type=Path,
        default=None,
        help="Path to listens.sqlite3; uses configured store when omitted.",
    )
    brg.add_argument(
        "--state",
        type=Path,
        default=None,
        help="Path to bridge_state.json; placed beside the store when omitted.",
    )
    brg.add_argument(
        "--api-key",
        default=None,
        help=f"Last.fm API key (falls back to ${ENV_API_KEY}).",
    )
    brg.add_argument(
        "--api-secret",
        default=None,
        help=f"Last.fm shared secret (falls back to ${ENV_API_SECRET}).",
    )
    brg.add_argument(
        "--session-key",
        default=None,
        help=f"Last.fm session key (falls back to ${ENV_SESSION_KEY}).",
    )
    brg.add_argument(
        "--lb-token",
        default=None,
        help=f"ListenBrainz user token (falls back to ${ENV_LB_TOKEN}).",
    )
    brg.add_argument(
        "--since",
        default=None,
        help="Only bridge plays at or after this ISO-8601 UTC timestamp.",
    )
    brg.add_argument(
        "--dry-run",
        action="store_true",
        help="Report pending plays without sending requests or updating state.",
    )
    brg.add_argument(
        "--format",
        dest="output_format",
        choices=("text", "json"),
        default="text",
        help="Output format.",
    )
    return parser


def _parse_iso(raw: str) -> int:
    """Parse timezone-aware ISO-8601 timestamp into contract-bounded Unix seconds."""
    text = raw.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    parsed = datetime.datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        raise ValueError("--since must be a timezone-aware ISO-8601 timestamp")
    seconds = (
        parsed - datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)
    ) // datetime.timedelta(seconds=1)
    if seconds < MIN_LISTENED_AT or seconds > MAX_LISTENED_AT:
        raise ValueError("--since timestamp is outside the valid contract range")
    return seconds


def _render_enrich(res: lfm_cache.EnrichResult, fmt: str) -> str:
    if fmt == "json":
        return json.dumps(res.to_dict(), ensure_ascii=False, indent=2) + "\n"
    lines = [
        f"lastfm enrich: {res.checked} checked, {res.fetched} fetched, "
        f"{res.cached} cached, {res.failed} failed"
    ]
    for err in res.errors:
        lines.append(f"  error: {err}")
    return "\n".join(lines) + "\n"


def _render_stats(stats: lfm_cache.EnrichmentStats, fmt: str) -> str:
    if fmt == "json":
        return json.dumps(stats.to_dict(), ensure_ascii=False, indent=2) + "\n"
    cov = round(stats.coverage_ratio * 100.0, 1)
    lines = [
        "# Listensmith Obscurity & Genre Stats",
        "",
        f"- **Cache coverage:** {stats.covered_artists}/{stats.total_artists} artists ({cov}%)",
        f"- **Obscurity score:** {stats.obscurity_score:.1f}/100 ({stats.obscurity_label})",
    ]
    if stats.top_genres:
        lines += ["", "## Top Genres"]
        for idx, g in enumerate(stats.top_genres, start=1):
            lines.append(
                f"{idx}. **{g.tag}** — {g.weighted_plays} weighted plays ({round(g.share * 100.0, 1)}%)"
            )
    if stats.most_underground:
        lines += ["", "## Most Underground Artists"]
        for idx, a in enumerate(stats.most_underground, start=1):
            lines.append(
                f"{idx}. **{a.artist}** — {a.global_listeners:,} global listeners ({a.your_plays} your plays)"
            )
    if stats.cult_favorites:
        lines += ["", "## Cult Favorites (Plays per Listener)"]
        for idx, a in enumerate(stats.cult_favorites, start=1):
            lines.append(
                f"{idx}. **{a.artist}** — {a.plays_per_listener:.1f} plays/listener ({a.global_listeners:,} listeners)"
            )
    return "\n".join(lines) + "\n"


def _render_bridge(res: lfm_bridge.BridgeResult, fmt: str) -> str:
    if fmt == "json":
        return json.dumps(res.to_dict(), ensure_ascii=False, indent=2) + "\n"
    mode = " (dry-run)" if res.dry_run else ""
    lines = [f"lastfm bridge{mode}:"]
    for t in res.targets:
        lines.append(
            f"  {t.target}: {t.pending} pending, {t.sent} sent, {t.queued_retry} queued_retry"
        )
        for err in t.errors:
            lines.append(f"    error: {err}")
    return "\n".join(lines) + "\n"


def _run_enrich(args: argparse.Namespace, db_path: Path) -> tuple[str, int]:
    api_key = (args.api_key or "").strip() or os.environ.get(ENV_API_KEY, "").strip()
    if not api_key:
        raise ValueError(f"enrich requires --api-key or ${ENV_API_KEY}")
    cache_path = _resolve_sibling(args.cache, db_path, CACHE_NAME)
    res = lfm_cache.enrich_store_artists(
        db_path,
        cache_path,
        api_key=api_key,
        max_artists=args.max_artists,
        ttl_days=args.ttl_days,
    )
    return _render_enrich(res, args.output_format), (
        EXIT_PARTIAL if res.failed > 0 else EXIT_OK
    )


def _run_stats(args: argparse.Namespace, db_path: Path) -> tuple[str, int]:
    cache_path = _resolve_sibling(args.cache, db_path, CACHE_NAME)
    stats = lfm_cache.compute_enrichment_stats(db_path, cache_path, top=args.top)
    rendered = _render_stats(stats, args.output_format)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        atomic_write.replace_text(args.out, rendered)
        return "", EXIT_OK if stats.covered_artists > 0 else EXIT_PARTIAL
    return rendered, EXIT_OK if stats.covered_artists > 0 else EXIT_PARTIAL


def _run_bridge(args: argparse.Namespace, db_path: Path) -> tuple[str, int]:
    raw_lb = (args.lb_token or "").strip()
    lb_token = raw_lb or os.environ.get(ENV_LB_TOKEN, "").strip()
    raw_lfm = (
        (args.api_key or "").strip(),
        (args.api_secret or "").strip(),
        (args.session_key or "").strip(),
    )
    explicit_lfm = any(raw_lfm)
    env_lfm_all = all(
        os.environ.get(var, "").strip()
        for var in (ENV_API_KEY, ENV_API_SECRET, ENV_SESSION_KEY)
    )
    if explicit_lfm or env_lfm_all or not lb_token:
        api_key = raw_lfm[0] or os.environ.get(ENV_API_KEY, "").strip()
        api_secret = raw_lfm[1] or os.environ.get(ENV_API_SECRET, "").strip()
        session_key = raw_lfm[2] or os.environ.get(ENV_SESSION_KEY, "").strip()
    else:
        api_key = api_secret = session_key = ""

    lfm_creds: lfm_bridge.LastfmCredentials | None = None
    if api_key or api_secret or session_key:
        if not (api_key and api_secret and session_key):
            raise ValueError(
                "Last.fm bridge requires all three: --api-key, --api-secret, and --session-key"
            )
        lfm_creds = lfm_bridge.LastfmCredentials(
            api_key=api_key, api_secret=api_secret, session_key=session_key
        )
    lb_creds = lfm_bridge.ListenBrainzCredentials(token=lb_token) if lb_token else None
    since = _parse_iso(args.since) if args.since is not None else None
    state_path = _resolve_sibling(args.state, db_path, BRIDGE_STATE_NAME)
    res = lfm_bridge.sync_bridge(
        db_path,
        state_path,
        lastfm_creds=lfm_creds,
        lb_creds=lb_creds,
        dry_run=args.dry_run,
        since=since,
    )
    has_errors = any(t.errors for t in res.targets)
    return _render_bridge(res, args.output_format), (
        EXIT_PARTIAL if has_errors else EXIT_OK
    )


def main(argv: Sequence[str] | None = None, *, prog: str | None = None) -> int:
    """Run `listensmith lastfm` and return its exit code (0, 1, or 2)."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    args = _parser(prog).parse_args(argv)
    try:
        db_path = _resolve_store(args.store)
        if args.command == "enrich":
            rendered, code = _run_enrich(args, db_path)
        elif args.command == "stats":
            rendered, code = _run_stats(args, db_path)
        else:
            rendered, code = _run_bridge(args, db_path)
    except (
        ValueError,
        store_config.ConfigError,
        sqlite3.Error,
        store_db.StoreError,
        OSError,
    ) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return EXIT_ERROR
    if rendered:
        sys.stdout.write(rendered)
    return code


if __name__ == "__main__":  # pragma: no cover - CLI entry point; main() is tested
    sys.exit(main())
