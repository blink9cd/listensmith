"""Pure JSON API handlers for Listensmith Studio (imports, cleanup, discovery, Last.fm, and corrections).

Each handler returns an `ApiResponse(status, body)` without touching sockets directly,
calling the same underlying `importers` and `insights` engines as the CLI.

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

import contextlib
import datetime
import os
import re
import sqlite3
import tempfile
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import st_libs  # noqa: F401 - bootstraps sibling roles and shared libraries
import atomic_write
import contract
import imp_apple_music
import imp_lastfm
import imp_pipeline
import imp_spotify
import imp_ytm
import ins_cleanup
import ins_discover
import ins_read
import ins_render
import lfm_bridge
import lfm_cache
import store_correct
import store_db

VALID_IMPORT_SOURCES: Final = frozenset({"spotify", "lastfm", "apple-music", "ytm"})
MAX_UPLOAD_BYTES: Final = 64 * 1024 * 1024
_STORE_ERRORS: Final = (store_db.StoreError, sqlite3.Error, OSError)
_ISO_DATE_RE: Final = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass(frozen=True)
class ApiResponse:
    """One HTTP status code and JSON-serializable response payload."""

    status: int
    body: dict[str, object]


def _err(status: int, message: str) -> ApiResponse:
    """Build a uniform error response."""
    return ApiResponse(status, {"error": message})


def _summary_to_dict(summary: imp_pipeline.ImportSummary) -> dict[str, object]:
    """Serialize an `ImportSummary` into a JSON-ready dictionary."""
    return {
        "source": summary.source,
        "parsed": summary.parsed,
        "accepted": summary.accepted,
        "repeats": summary.repeats,
        "conflicts": summary.conflicts,
        "refused": summary.refused,
        "skipped": dict(summary.skipped),
        "errors": list(summary.errors),
        "dry_run": summary.dry_run,
    }


def handle_health(db_path: Path) -> ApiResponse:
    """Return Studio version, store existence, and non-ignored play count."""
    version = contract.project_version()
    if not db_path.is_file():
        return ApiResponse(
            200,
            {"ok": True, "version": version, "store_exists": False, "play_count": 0},
        )
    try:
        plays = ins_read.load_plays(db_path)
    except (ValueError, *_STORE_ERRORS) as error:
        return _err(500, str(error))
    return ApiResponse(
        200,
        {
            "ok": True,
            "version": version,
            "store_exists": True,
            "play_count": len(plays),
        },
    )


def _parse_uploaded_bytes(
    *,
    source: str,
    filename: str,
    raw_bytes: bytes,
    min_seconds: int,
    include_podcasts: bool,
    version: str,
) -> imp_pipeline.ParseOutcome:
    """Parse uploaded export bytes using the matching history importer."""
    is_zip = filename.lower().endswith(".zip")
    if is_zip:
        with tempfile.TemporaryDirectory() as tmp:
            staged = Path(tmp) / "upload.zip"
            atomic_write.replace_bytes(staged, raw_bytes)
            if source == "spotify":
                return imp_spotify.load_spotify_export(
                    staged,
                    min_seconds=min_seconds,
                    include_podcasts=include_podcasts,
                    client_version=version,
                )
            if source == "apple-music":
                return imp_apple_music.load_apple_music_export(
                    staged, client_version=version
                )
            if source == "ytm":
                return imp_ytm.load_ytm_export(staged, client_version=version)
            raise imp_pipeline.InputError("lastfm offline upload expects a .json file")

    if source == "spotify":
        return imp_spotify.parse_spotify_json_bytes(
            raw_bytes,
            min_seconds=min_seconds,
            include_podcasts=include_podcasts,
            client_version=version,
        )
    if source == "apple-music":
        return imp_apple_music.parse_apple_music_csv_bytes(
            raw_bytes, client_version=version
        )
    if source == "ytm":
        return imp_ytm.parse_ytm_json_bytes(raw_bytes, client_version=version)
    outcome, _, _ = imp_lastfm.parse_lastfm_page_bytes(
        raw_bytes, client_version=version
    )
    return outcome


def handle_import_upload(
    db_path: Path,
    *,
    source: str,
    filename: str,
    raw_bytes: bytes,
    dry_run: bool = False,
    min_seconds: int = imp_spotify.DEFAULT_MIN_SECONDS,
    include_podcasts: bool = False,
    max_bytes: int = MAX_UPLOAD_BYTES,
) -> ApiResponse:
    """Parse uploaded history bytes and ingest into `db_path` (or dry-run)."""
    if source not in VALID_IMPORT_SOURCES:
        return _err(400, f"unsupported import source: {source}")
    if min_seconds < 0:
        return _err(400, "min_seconds must be >= 0")
    if len(raw_bytes) > max_bytes:
        return _err(413, "request body too large")
    version = contract.project_version()
    try:
        outcome = _parse_uploaded_bytes(
            source=source,
            filename=filename,
            raw_bytes=raw_bytes,
            min_seconds=min_seconds,
            include_podcasts=include_podcasts,
            version=version,
        )
        summary = (
            imp_pipeline.dry_run_summary(outcome)
            if dry_run
            else imp_pipeline.deliver_to_store(outcome, db_path)
        )
    except (ValueError, imp_pipeline.InputError, *_STORE_ERRORS) as error:
        return _err(400, str(error))
    return ApiResponse(200, _summary_to_dict(summary))


def _str_field(payload: Mapping[str, object], key: str) -> str:
    """Return trimmed string field or empty string."""
    val = payload.get(key)
    return val.strip() if isinstance(val, str) else ""


def _str_or_env(payload: Mapping[str, object], key: str, env_var: str) -> str:
    """Return trimmed string field, falling back to `os.environ[env_var]`."""
    return _str_field(payload, key) or os.environ.get(env_var, "").strip()


def _bool_field(
    payload: Mapping[str, object], key: str, *, default: bool = False
) -> bool:
    """Return a strict boolean field or raise ValueError."""
    if key not in payload:
        return default
    val = payload[key]
    if not isinstance(val, bool):
        raise ValueError(f"{key} must be a boolean")
    return val


def _parse_opt_iso(raw: str, label: str) -> int | None:
    """Parse optional ISO-8601 timestamp or raise ValueError."""
    if not raw:
        return None
    parsed = imp_pipeline.parse_iso_timestamp(raw)
    if parsed is None:
        raise ValueError(f"{label} must be a timezone-aware ISO-8601 timestamp")
    return parsed


def handle_import_lastfm(db_path: Path, payload: Mapping[str, object]) -> ApiResponse:
    """Fetch public Last.fm scrobble history and deliver to `db_path` (or dry-run)."""
    username = _str_field(payload, "username")
    api_key = _str_or_env(payload, "api_key", "LASTFM_API_KEY")
    if not username or not api_key:
        return _err(400, "username and api_key are required")
    try:
        dry_run = _bool_field(payload, "dry_run", default=False)
        date_from = _parse_opt_iso(_str_field(payload, "date_from"), "date_from")
        date_to = _parse_opt_iso(_str_field(payload, "date_to"), "date_to")
        if date_from is not None and date_to is not None and date_from > date_to:
            raise ValueError("date_from must not be after date_to")
        outcome = imp_lastfm.fetch_lastfm_history(
            username=username,
            api_key=api_key,
            date_from=date_from,
            date_to=date_to,
            client_version=contract.project_version(),
        )
        summary = (
            imp_pipeline.dry_run_summary(outcome)
            if dry_run
            else imp_pipeline.deliver_to_store(outcome, db_path)
        )
    except (ValueError, imp_pipeline.InputError, *_STORE_ERRORS) as error:
        return _err(400, str(error))
    return ApiResponse(200, _summary_to_dict(summary))


def handle_cleanup_preview(
    db_path: Path, *, window_seconds: int = ins_cleanup.DEFAULT_DUPLICATE_WINDOW_S
) -> ApiResponse:
    """Scan `db_path` for cleanup suggestions without modifying the store."""
    try:
        plays = ins_read.load_plays(db_path)
        report = ins_cleanup.suggest_cleanups(plays, window_seconds=window_seconds)
    except (ValueError, *_STORE_ERRORS) as error:
        return _err(400, str(error))
    return ApiResponse(200, ins_render.cleanup_to_dict(report))


def _selected_keys(raw: object) -> set[tuple[str, str]] | None:
    """Parse optional `selected: [[client, play_id], ...]` filter."""
    if raw is None:
        return None
    if not isinstance(raw, list):
        raise ValueError(
            "selected must be a list of [submission_client, play_id] pairs"
        )
    chosen: set[tuple[str, str]] = set()
    for item in raw:
        if (
            not isinstance(item, list)
            or len(item) != 2
            or not isinstance(item[0], str)
            or not isinstance(item[1], str)
        ):
            raise ValueError("each selected entry must be [submission_client, play_id]")
        chosen.add((item[0], item[1]))
    return chosen


def handle_cleanup_apply(db_path: Path, payload: Mapping[str, object]) -> ApiResponse:
    """Apply all or selected cleanup suggestions to `db_path` via `store_correct`."""
    raw_window = payload.get("window_seconds", ins_cleanup.DEFAULT_DUPLICATE_WINDOW_S)
    if isinstance(raw_window, bool) or not isinstance(raw_window, int):
        return _err(400, "window_seconds must be an integer")
    try:
        chosen = _selected_keys(payload.get("selected"))
        plays = ins_read.load_plays(db_path)
        report = ins_cleanup.suggest_cleanups(plays, window_seconds=raw_window)
        targets = (
            tuple(
                item
                for item in report.suggestions
                if (item.submission_client, item.play_id) in chosen
            )
            if chosen is not None
            else report.suggestions
        )
        applied = ins_cleanup.apply_suggestions(db_path, targets)
    except (ValueError, *_STORE_ERRORS) as error:
        return _err(400, str(error))
    return ApiResponse(200, ins_render.cleanup_to_dict(report, applied))


def _int_param(params: Mapping[str, str], key: str, default: int) -> int:
    """Parse an integer query parameter or raise ValueError."""
    raw = params.get(key)
    if raw is None or not raw.strip():
        return default
    return int(raw)


def _date_param(params: Mapping[str, str], key: str) -> datetime.date:
    """Parse an optional `YYYY-MM-DD` query parameter, defaulting to today UTC."""
    raw = params.get(key)
    if raw is None or not raw.strip():
        return datetime.datetime.now(datetime.timezone.utc).date()
    cleaned = raw.strip()
    if not _ISO_DATE_RE.match(cleaned):
        raise ValueError(f"{key} must be YYYY-MM-DD, got {raw!r}")
    return datetime.date.fromisoformat(cleaned)


def handle_discover(db_path: Path, kind: str, params: Mapping[str, str]) -> ApiResponse:
    """Dispatch `on-this-day`, `forgotten`, `albums`, or `skips` analytics."""
    if kind not in {"on-this-day", "forgotten", "albums", "skips"}:
        return _err(404, f"unknown insights view: {kind}")
    try:
        plays = ins_read.load_plays(db_path)
        if kind == "on-this-day":
            otd = ins_discover.on_this_day(
                plays,
                target_date=_date_param(params, "date"),
                top=_int_param(params, "top", 5),
                include_target_year=params.get("include_target_year", "").lower()
                in {"1", "true", "yes"},
            )
            return ApiResponse(200, otd.to_dict())
        if kind == "forgotten":
            fgt = ins_discover.forgotten_favorites(
                plays,
                reference_date=_date_param(params, "date"),
                quiet_days=_int_param(params, "quiet_days", 365),
                min_plays=_int_param(params, "min_plays", 10),
                top=_int_param(params, "top", 10),
            )
            return ApiResponse(200, fgt.to_dict())
        if kind == "albums":
            alb = ins_discover.album_sessions(
                plays,
                min_tracks=_int_param(params, "min_tracks", 4),
                max_gap_minutes=_int_param(params, "max_gap_minutes", 15),
                top=_int_param(params, "top", 10),
            )
            return ApiResponse(200, alb.to_dict())
        skp = ins_discover.skip_analytics(
            plays,
            min_attempts=_int_param(params, "min_attempts", 3),
            top=_int_param(params, "top", 10),
        )
        return ApiResponse(200, skp.to_dict())
    except (ValueError, *_STORE_ERRORS) as error:
        return _err(400, str(error))


def handle_lastfm_stats(db_path: Path, params: Mapping[str, str]) -> ApiResponse:
    """Compute offline obscurity/genre stats from the local enrichment cache."""
    try:
        top = _int_param(params, "top", 10)
        cache_path = db_path.parent / "enrichment.sqlite3"
        stats = lfm_cache.compute_enrichment_stats(db_path, cache_path, top=top)
    except (ValueError, *_STORE_ERRORS) as error:
        return _err(400, str(error))
    return ApiResponse(200, stats.to_dict())


def handle_lastfm_enrich(db_path: Path, payload: Mapping[str, object]) -> ApiResponse:
    """Refresh local Last.fm artist metadata cache for top artists in `db_path`."""
    api_key = _str_or_env(payload, "api_key", "LASTFM_API_KEY")
    if not api_key:
        return _err(400, "api_key is required")
    raw_max = payload.get("max_artists", lfm_cache.DEFAULT_MAX_ARTISTS)
    raw_ttl = payload.get("ttl_days", lfm_cache.DEFAULT_TTL_DAYS)
    if (
        isinstance(raw_max, bool)
        or not isinstance(raw_max, int)
        or isinstance(raw_ttl, bool)
        or not isinstance(raw_ttl, int)
    ):
        return _err(400, "max_artists and ttl_days must be integers")
    try:
        cache_path = db_path.parent / "enrichment.sqlite3"
        res = lfm_cache.enrich_store_artists(
            db_path,
            cache_path,
            api_key=api_key,
            max_artists=raw_max,
            ttl_days=raw_ttl,
        )
    except (ValueError, *_STORE_ERRORS) as error:
        return _err(400, str(error))
    return ApiResponse(200, res.to_dict())


def handle_lastfm_bridge(db_path: Path, payload: Mapping[str, object]) -> ApiResponse:
    """Mirror new counted listens to Last.fm and/or ListenBrainz (or dry-run)."""
    raw_lfm = tuple(
        _str_field(payload, k) for k in ("api_key", "api_secret", "session_key")
    )
    env_lfm = tuple(
        os.environ.get(v, "").strip()
        for v in ("LASTFM_API_KEY", "LASTFM_API_SECRET", "LASTFM_SESSION_KEY")
    )
    lb_token = _str_or_env(payload, "lb_token", "LISTENBRAINZ_TOKEN")
    use_env = any(raw_lfm) or all(env_lfm) or not lb_token
    api_key, api_secret, session_key = (
        raw or (env if use_env else "")
        for raw, env in zip(raw_lfm, env_lfm, strict=True)
    )
    lfm_creds: lfm_bridge.LastfmCredentials | None = None
    if api_key or api_secret or session_key:
        if not (api_key and api_secret and session_key):
            return _err(
                400, "Last.fm bridge requires api_key, api_secret, and session_key"
            )
        lfm_creds = lfm_bridge.LastfmCredentials(
            api_key=api_key, api_secret=api_secret, session_key=session_key
        )
    lb_creds = lfm_bridge.ListenBrainzCredentials(token=lb_token) if lb_token else None
    try:
        dry_run = _bool_field(payload, "dry_run", default=False)
        since = _parse_opt_iso(_str_field(payload, "since"), "since")
        state_path = db_path.parent / "bridge_state.json"
        res = lfm_bridge.sync_bridge(
            db_path,
            state_path,
            lastfm_creds=lfm_creds,
            lb_creds=lb_creds,
            dry_run=dry_run,
            since=since,
        )
    except (ValueError, *_STORE_ERRORS) as error:
        return _err(400, str(error))
    return ApiResponse(200, res.to_dict())


def handle_corrections_list(db_path: Path) -> ApiResponse:
    """List all recorded corrections (active and undone) in `db_path`."""
    try:
        conn = store_db.open_readonly(db_path, timeout=ins_read.STORE_TIMEOUT_S)
        if conn is None:
            return ApiResponse(200, {"corrections": []})
        with contextlib.closing(conn):
            version = int(conn.execute("PRAGMA user_version").fetchone()[0])
            if version != store_db.SCHEMA_VERSION:
                raise store_db.StoreError(
                    f"store schema {version} does not match expected {store_db.SCHEMA_VERSION}"
                )
            items = store_correct.list_corrections(conn)
    except (ValueError, *_STORE_ERRORS) as error:
        return _err(400, str(error))
    rows = [
        {
            "id": c.id,
            "submission_client": c.submission_client,
            "play_id": c.play_id,
            "kind": c.kind,
            "amend": dict(c.amend) if c.amend is not None else None,
            "made_at": c.made_at,
            "undone_at": c.undone_at,
        }
        for c in items
    ]
    return ApiResponse(200, {"corrections": rows})


def handle_corrections_undo(
    db_path: Path, payload: Mapping[str, object]
) -> ApiResponse:
    """Undo one active correction by `id` in `db_path`."""
    correction_id = _str_field(payload, "id")
    if not correction_id:
        return _err(400, "id is required")
    if not db_path.is_file():
        return _err(400, f"store not found: {db_path}")
    try:
        with contextlib.closing(store_db.open_store(db_path)) as conn:
            undone = store_correct.undo_correction(
                conn, correction_id, now=int(time.time())
            )
    except (store_correct.CorrectionError, ValueError, *_STORE_ERRORS) as error:
        return _err(400, str(error))
    undone_row = {
        "id": undone.id,
        "submission_client": undone.submission_client,
        "play_id": undone.play_id,
        "kind": undone.kind,
        "undone_at": undone.undone_at,
    }
    return ApiResponse(200, {"undone": undone_row})
