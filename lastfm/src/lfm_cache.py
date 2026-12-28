"""Read-only Last.fm artist metadata SQLite cache and offline analytics.

Enriches top artists from a Listensmith store into a local SQLite cache using
Last.fm `artist.getInfo`, and computes offline obscurity, genre, underground,
and cult-favorite analytics from cached metadata.

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

import contextlib
import dataclasses
import http.client
import json
import math
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import lfm_libs  # noqa: F401 - bootstraps store, insights, and shared utilities
import contract
import ins_read
import lfm_http
import store_db

API_ENDPOINT: Final = "https://ws.audioscrobbler.com/2.0/"
DEFAULT_TTL_DAYS: Final = 30
DEFAULT_MAX_ARTISTS: Final = 100
DEFAULT_TIMEOUT_S: Final = 15.0
DEFAULT_SLEEP_S: Final = 0.25
DEFAULT_MAX_RETRIES: Final = 3
MIN_CULT_LISTENERS: Final = 100
MAX_RESPONSE_BYTES: Final = lfm_http.MAX_RESPONSE_BYTES

_SECONDS_PER_DAY: Final = 86400
_OBSCURITY_UNDERGROUND: Final = 70.0
_OBSCURITY_INDIE: Final = 45.0
_OBSCURITY_BALANCED: Final = 25.0

_CREATE_ARTISTS_SQL: Final = (
    "CREATE TABLE IF NOT EXISTS artists ("
    "artist_key TEXT PRIMARY KEY, artist_name TEXT NOT NULL, "
    "listeners INTEGER NOT NULL, playcount INTEGER NOT NULL, "
    "tags_json TEXT NOT NULL, similar_json TEXT NOT NULL, "
    "fetched_at INTEGER NOT NULL)"
)

_UPSERT_ARTIST_SQL: Final = (
    "INSERT INTO artists (artist_key, artist_name, listeners, playcount, "
    "tags_json, similar_json, fetched_at) VALUES (?, ?, ?, ?, ?, ?, ?) "
    "ON CONFLICT(artist_key) DO UPDATE SET artist_name = excluded.artist_name, "
    "listeners = excluded.listeners, playcount = excluded.playcount, "
    "tags_json = excluded.tags_json, similar_json = excluded.similar_json, "
    "fetched_at = excluded.fetched_at"
)


@dataclass(frozen=True)
class ArtistMeta:
    """Cached Last.fm metadata for one artist."""

    artist_name: str
    listeners: int
    playcount: int
    tags: tuple[str, ...]
    similar: tuple[str, ...]
    fetched_at: int


@dataclass(frozen=True)
class EnrichResult:
    """Summary counters and redacted errors from one enrichment run."""

    checked: int
    fetched: int
    cached: int
    failed: int
    errors: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        """Serialize this result to a JSON-compatible dictionary."""
        return {**dataclasses.asdict(self), "errors": list(self.errors)}


@dataclass(frozen=True)
class GenreStat:
    """One normalized tag weighted by personal play count."""

    tag: str
    weighted_plays: int
    share: float


@dataclass(frozen=True)
class ObscurityArtist:
    """Personal play count paired with Last.fm global audience statistics."""

    artist: str
    your_plays: int
    global_listeners: int
    global_playcount: int
    plays_per_listener: float


@dataclass(frozen=True)
class EnrichmentStats:
    """Offline obscurity and genre analytics derived from cached artist metadata."""

    covered_artists: int
    total_artists: int
    coverage_ratio: float
    obscurity_score: float
    obscurity_label: str
    top_genres: tuple[GenreStat, ...]
    most_underground: tuple[ObscurityArtist, ...]
    cult_favorites: tuple[ObscurityArtist, ...]

    def to_dict(self) -> dict[str, object]:
        """Serialize this report to a JSON-compatible dictionary."""
        data = dataclasses.asdict(self)
        for key in ("top_genres", "most_underground", "cult_favorites"):
            data[key] = list(data[key])
        return data


def _extract_named_items(section: object, key: str) -> tuple[str, ...]:
    """Extract deduplicated non-empty `name` values from a Last.fm list-or-dict section."""
    if not isinstance(section, dict):
        return ()
    raw_items = section.get(key)
    if isinstance(raw_items, dict):
        items: list[object] = [raw_items]
    elif isinstance(raw_items, list):
        items = raw_items
    else:
        return ()

    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        raw_name = item.get("name")
        if not isinstance(raw_name, str) or not lfm_http.is_valid_utf8_str(raw_name):
            continue
        clean = raw_name.strip()
        norm = ins_read.norm_text(clean)
        if not norm or norm in seen:
            continue
        seen.add(norm)
        result.append(clean)
    return tuple(result)


# fuzz-target
def parse_artist_info_bytes(raw: bytes, *, fetched_at: int = 0) -> ArtistMeta | None:
    """Parse a Last.fm `artist.getInfo` JSON payload into `ArtistMeta`, or `None`."""
    data = lfm_http.decode_json_object(raw)
    if data is None or "error" in data:
        return None
    artist = data.get("artist")
    if not isinstance(artist, dict):
        return None
    raw_name = artist.get("name")
    if (
        not isinstance(raw_name, str)
        or not raw_name.strip()
        or not lfm_http.is_valid_utf8_str(raw_name)
    ):
        return None
    stats = artist.get("stats")
    stats_dict = stats if isinstance(stats, dict) else {}
    cap = store_db.INT64_MAX
    return ArtistMeta(
        artist_name=raw_name.strip(),
        listeners=lfm_http.as_nonneg_int(stats_dict.get("listeners"), cap),
        playcount=lfm_http.as_nonneg_int(stats_dict.get("playcount"), cap),
        tags=_extract_named_items(artist.get("tags"), "tag"),
        similar=_extract_named_items(artist.get("similar"), "artist"),
        fetched_at=fetched_at,
    )


def open_cache(cache_path: Path) -> sqlite3.Connection:
    """Open (and initialize if needed) the local Last.fm metadata SQLite cache."""
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(cache_path, timeout=DEFAULT_TIMEOUT_S)
    try:
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute(_CREATE_ARTISTS_SQL)
        conn.commit()
    except BaseException:
        conn.close()
        raise
    return conn


def upsert_artist(
    conn: sqlite3.Connection,
    meta: ArtistMeta,
    *,
    artist_key: str | None = None,
) -> None:
    """Insert or update one `ArtistMeta` row in the cache connection."""
    key = ins_read.norm_text(meta.artist_name) if artist_key is None else artist_key
    conn.execute(
        _UPSERT_ARTIST_SQL,
        (
            key,
            meta.artist_name,
            meta.listeners,
            meta.playcount,
            json.dumps(list(meta.tags)),
            json.dumps(list(meta.similar)),
            meta.fetched_at,
        ),
    )
    conn.commit()


def _decode_str_tuple(raw_json: str) -> tuple[str, ...]:
    """Decode a JSON string list column into a tuple of strings."""
    try:
        parsed = json.loads(raw_json)
    except (json.JSONDecodeError, ValueError):
        return ()
    if not isinstance(parsed, list):
        return ()
    return tuple(item for item in parsed if isinstance(item, str))


def _load_cached_from_conn(conn: sqlite3.Connection) -> dict[str, ArtistMeta]:
    """Load all cached `ArtistMeta` rows from an open cache connection."""
    rows = conn.execute(
        "SELECT artist_key, artist_name, listeners, playcount, "
        "tags_json, similar_json, fetched_at FROM artists"
    ).fetchall()
    return {
        str(row[0]): ArtistMeta(
            artist_name=str(row[1]),
            listeners=int(row[2]),
            playcount=int(row[3]),
            tags=_decode_str_tuple(str(row[4])),
            similar=_decode_str_tuple(str(row[5])),
            fetched_at=int(row[6]),
        )
        for row in rows
    }


def load_all_cached(cache_path: Path) -> dict[str, ArtistMeta]:
    """Load all cached artists from `cache_path` read-only, or `{}` when missing."""
    conn = store_db.open_readonly(cache_path, timeout=DEFAULT_TIMEOUT_S)
    if conn is None:
        return {}
    with contextlib.closing(conn):
        try:
            return _load_cached_from_conn(conn)
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc).lower():
                return {}
            raise


def _count_artists(
    plays: tuple[ins_read.PlayRecord, ...],
) -> list[tuple[str, str, int]]:
    """Aggregate counted plays per normalized artist key, sorted by plays descending."""
    counts: dict[str, int] = {}
    names: dict[str, str] = {}
    for play in plays:
        if not play.counted:
            continue
        key = ins_read.norm_text(play.artist)
        if not key:  # pragma: no cover - store contract rejects blank artist names
            continue
        counts[key] = counts.get(key, 0) + 1
        names.setdefault(key, play.artist.strip())
    ranked = [(key, names[key], count) for key, count in counts.items()]
    ranked.sort(key=lambda item: (-item[2], item[0]))
    return ranked


def _default_fetch(
    url: str, timeout_s: float
) -> bytes:  # pragma: no cover - live network seam replaced by fetcher in tests
    """Fetch `url` with a polite User-Agent, explicit timeout, and 16 MiB cap."""
    ua = f"Listensmith/{contract.project_version()} (read-only metadata cache)"
    req = urllib.request.Request(url, headers={"User-Agent": ua})
    with lfm_http.build_no_redirect_opener().open(req, timeout=timeout_s) as resp:
        return bytes(resp.read(MAX_RESPONSE_BYTES + 1))


def _fetch_with_retries(
    url: str,
    *,
    api_key: str,
    timeout_s: float,
    sleep_s: float,
    fetcher: Callable[[str, float], bytes],
    sleeper: Callable[[float], None],
) -> tuple[bytes | None, str | None]:
    """Fetch `url` with escalating backoff retries, returning `(body, error)`."""
    last_error = "unknown fetch error"
    for attempt in range(DEFAULT_MAX_RETRIES):
        try:
            body = fetcher(url, timeout_s)
        except (
            urllib.error.URLError,
            http.client.HTTPException,
            TimeoutError,
            OSError,
        ) as exc:
            last_error = lfm_http.redact_secrets(str(exc), (api_key,))
            if isinstance(exc, urllib.error.HTTPError):
                exc.close()
            if lfm_http.is_permanent_http_error(exc):
                break
            if attempt + 1 < DEFAULT_MAX_RETRIES and sleep_s > 0:
                sleeper(sleep_s * (2**attempt))
            continue
        if len(body) > MAX_RESPONSE_BYTES:
            return None, f"response exceeds {MAX_RESPONSE_BYTES} bytes"
        return body, None
    return None, last_error


def enrich_store_artists(
    db_path: Path,
    cache_path: Path,
    *,
    api_key: str,
    max_artists: int = DEFAULT_MAX_ARTISTS,
    ttl_days: int = DEFAULT_TTL_DAYS,
    now: int | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    sleep_s: float = DEFAULT_SLEEP_S,
    fetcher: Callable[[str, float], bytes] | None = None,
    sleeper: Callable[[float], None] | None = None,
) -> EnrichResult:
    """Fetch Last.fm metadata for top store artists and store it in `cache_path`."""
    clean_key = api_key.strip()
    if not clean_key:
        raise ValueError("api_key must not be empty")
    if max_artists < 1 or ttl_days < 1:
        raise ValueError("invalid enrichment limit or ttl value")
    lfm_http.validate_timeouts(timeout_s, sleep_s)

    now_ts = int(time.time()) if now is None else now
    ttl_seconds = ttl_days * _SECONDS_PER_DAY
    targets = _count_artists(ins_read.load_plays(db_path))[:max_artists]
    fetch_fn = _default_fetch if fetcher is None else fetcher
    sleep_fn = time.sleep if sleeper is None else sleeper

    checked = fetched = cached = failed = 0
    errors: list[str] = []

    with contextlib.closing(open_cache(cache_path)) as conn:
        cached_map = _load_cached_from_conn(conn)
        for artist_key, display_name, _plays in targets:
            checked += 1
            existing = cached_map.get(artist_key)
            if existing is not None and now_ts - existing.fetched_at < ttl_seconds:
                cached += 1
                continue
            query = urllib.parse.urlencode(
                {
                    "method": "artist.getInfo",
                    "artist": display_name,
                    "api_key": clean_key,
                    "format": "json",
                    "autocorrect": "1",
                }
            )
            raw, err = _fetch_with_retries(
                f"{API_ENDPOINT}?{query}",
                api_key=clean_key,
                timeout_s=timeout_s,
                sleep_s=sleep_s,
                fetcher=fetch_fn,
                sleeper=sleep_fn,
            )
            if raw is None:
                failed += 1
                errors.append(f"{display_name}: {err}")
                continue
            meta = parse_artist_info_bytes(raw, fetched_at=now_ts)
            if meta is None:
                failed += 1
                api_err = lfm_http.lastfm_api_error(raw)
                detail = (
                    lfm_http.redact_secrets(api_err, (clean_key,))
                    if api_err is not None
                    else "invalid or empty Last.fm response"
                )
                errors.append(f"{display_name}: {detail}")
                continue
            upsert_artist(conn, meta, artist_key=artist_key)
            cached_map[artist_key] = meta
            fetched += 1
            if sleep_s > 0:
                sleep_fn(sleep_s)

    return EnrichResult(checked, fetched, cached, failed, tuple(errors))


def _artist_obscurity(listeners: int) -> float:
    """Compute a 0..100 obscurity score from Last.fm global listener count."""
    raw = (7.0 - math.log10(max(listeners, 1))) / 5.0
    return min(max(raw, 0.0), 1.0) * 100.0


def _obscurity_label(covered_artists: int, score: float) -> str:
    """Map coverage and weighted obscurity score to a human-readable label."""
    if covered_artists == 0:
        return "No Cached Data"
    if score >= _OBSCURITY_UNDERGROUND:
        return "Underground"
    if score >= _OBSCURITY_INDIE:
        return "Indie / Niche"
    if score >= _OBSCURITY_BALANCED:
        return "Balanced"
    return "Mainstream"


def compute_enrichment_stats(
    db_path: Path, cache_path: Path, *, top: int = 10
) -> EnrichmentStats:
    """Compute offline obscurity, genre, underground, and cult-favorite analytics."""
    if top < 1:
        raise ValueError("top must be >= 1")

    ranked = _count_artists(ins_read.load_plays(db_path))
    cached_map = load_all_cached(cache_path)
    total_artists = len(ranked)

    covered_artists = covered_plays = 0
    weighted_obscurity_sum = 0.0
    tag_weights: dict[str, int] = {}
    underground_pool: list[ObscurityArtist] = []
    cult_pool: list[ObscurityArtist] = []

    for artist_key, display_name, your_plays in ranked:
        meta = cached_map.get(artist_key)
        if meta is None:
            continue
        covered_artists += 1
        covered_plays += your_plays
        weighted_obscurity_sum += _artist_obscurity(meta.listeners) * your_plays

        seen_tags: set[str] = set()
        for raw_tag in meta.tags:
            norm_tag = ins_read.norm_text(raw_tag)
            if not norm_tag or norm_tag in seen_tags:
                continue
            seen_tags.add(norm_tag)
            tag_weights[norm_tag] = tag_weights.get(norm_tag, 0) + your_plays

        if meta.listeners > 0:
            entry = ObscurityArtist(
                artist=display_name,
                your_plays=your_plays,
                global_listeners=meta.listeners,
                global_playcount=meta.playcount,
                plays_per_listener=meta.playcount / meta.listeners,
            )
            underground_pool.append(entry)
            if meta.listeners >= MIN_CULT_LISTENERS:
                cult_pool.append(entry)

    coverage_ratio = covered_artists / total_artists if total_artists > 0 else 0.0
    obscurity_score = (
        weighted_obscurity_sum / covered_plays if covered_plays > 0 else 0.0
    )
    total_tag_weight = sum(tag_weights.values())
    sorted_tags = sorted(tag_weights.items(), key=lambda item: (-item[1], item[0]))
    top_genres = tuple(
        GenreStat(tag=tag, weighted_plays=weight, share=weight / total_tag_weight)
        for tag, weight in sorted_tags[:top]
    )
    underground_pool.sort(key=lambda x: (x.global_listeners, -x.your_plays, x.artist))
    cult_pool.sort(key=lambda x: (-x.plays_per_listener, -x.your_plays, x.artist))

    return EnrichmentStats(
        covered_artists=covered_artists,
        total_artists=total_artists,
        coverage_ratio=coverage_ratio,
        obscurity_score=obscurity_score,
        obscurity_label=_obscurity_label(covered_artists, obscurity_score),
        top_genres=top_genres,
        most_underground=tuple(underground_pool[:top]),
        cult_favorites=tuple(cult_pool[:top]),
    )
