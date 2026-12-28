"""Privacy-safe taste cards, public profile fetchers, and compatibility matcher.

Builds shareable taste cards (counts only; no timestamps, file paths, or device
IDs) from `listens.sqlite3`, parses/validates taste-card JSON files, fetches
public top-artist profiles from Last.fm and ListenBrainz, and scores overlap
between two taste cards.

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

import http.client
import json
import math
import re
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import IO, Final, TypeVar

import cmp_libs  # noqa: F401 - bootstraps store, insights, and shared utilities
import atomic_write
import cmp_types
import contract
import ins_read
import store_layout

LASTFM_ENDPOINT: Final = "https://ws.audioscrobbler.com/2.0/"
LISTENBRAINZ_STATS_BASE: Final = "https://api.listenbrainz.org/1/stats/user/"
DEFAULT_TOP: Final = 50
DEFAULT_TIMEOUT_S: Final = 15.0
MAX_RESPONSE_BYTES: Final = 16 * 1024 * 1024

_MAX_CARD_BYTES: Final = 8 * 1024 * 1024
_XML_ILLEGAL_RE: Final = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_COSINE_WEIGHT: Final = 0.7
_JACCARD_WEIGHT: Final = 0.3
_TIER_THRESHOLDS: Final = (
    (75.0, "Super"),
    (50.0, "High"),
    (25.0, "Medium"),
    (10.0, "Low"),
)

_L = TypeVar("_L", str, tuple[str, str])
_Pair = tuple[str, str]
Fetcher = Callable[[str, float], bytes]


def _pick_canonical(counts: dict[_L, int]) -> _L:
    """Return the most frequent display label, breaking ties alphabetically."""
    return min(counts.items(), key=lambda item: (-item[1], item[0]))[0]


def _require_non_empty_str(value: object, field: str) -> str:
    """Validate that `value` is a non-empty, XML-safe UTF-8 string and return it trimmed."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    if _XML_ILLEGAL_RE.search(value):
        raise ValueError(f"{field} contains illegal control characters")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError(f"{field} contains invalid Unicode surrogates") from exc
    return value.strip()


def _require_non_neg_int(value: object, field: str) -> int:
    """Validate that `value` is a non-negative integer (rejecting booleans)."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field} must be a non-negative integer")
    return value


def _parse_playcount(value: object, field: str) -> int:
    """Parse a non-negative integer playcount from an int or ASCII decimal string."""
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.isascii() and stripped.isdigit():
            try:
                return int(stripped)
            except ValueError:
                raise ValueError(f"{field} must be a non-negative integer") from None
    raise ValueError(f"{field} must be a non-negative integer")


def _redact_secret(text: str, secret: str) -> str:
    """Replace raw and URL-encoded occurrences of `secret` with `[REDACTED]`."""
    redacted = text.replace(secret, "[REDACTED]")
    redacted = redacted.replace(urllib.parse.quote_plus(secret), "[REDACTED]")
    return redacted.replace(urllib.parse.quote(secret, safe=""), "[REDACTED]")


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse HTTP redirects so fetches never follow untrusted hops."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes] | None,
        code: int,
        msg: str,
        headers: http.client.HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        if fp is not None:
            fp.close()
        raise urllib.error.HTTPError(
            req.full_url, code, "Redirect refused", headers, None
        )


def _clean_card_text(value: str) -> str:
    """Strip XML-illegal control characters and surrounding whitespace."""
    return _XML_ILLEGAL_RE.sub("", value).strip()


def _default_fetch(
    url: str, timeout_s: float
) -> bytes:  # pragma: no cover - live network seam replaced by fetcher in tests
    """Fetch `url` with a polite User-Agent, explicit timeout, and 16 MiB cap."""
    ua = f"Listensmith/{contract.project_version()} (local taste compare)"
    req = urllib.request.Request(url, headers={"User-Agent": ua})
    opener = urllib.request.build_opener(_NoRedirectHandler)
    with opener.open(req, timeout=timeout_s) as resp:
        return bytes(resp.read(MAX_RESPONSE_BYTES + 1))


def _fetch_bounded(
    fetch: Fetcher, url: str, timeout_s: float, *, source: str, secret: str = ""
) -> bytes:
    """Fetch `url`, close any `HTTPError` stream, redact errors, and cap size."""
    try:
        body = fetch(url, timeout_s)
    except (OSError, http.client.HTTPException) as exc:
        if isinstance(exc, urllib.error.HTTPError):
            exc.close()
        detail = _redact_secret(str(exc), secret) if secret else str(exc)
        raise ValueError(f"{source} fetch failed: {detail}") from (
            None if secret else exc
        )
    if len(body) > MAX_RESPONSE_BYTES:
        raise ValueError(f"{source} response exceeds {MAX_RESPONSE_BYTES} bytes")
    return body


def _decode_json_object(raw: bytes, *, context: str) -> dict[str, object]:
    """Decode UTF-8 bytes as a JSON object, raising `ValueError` on any error."""
    try:
        parsed = json.loads(
            raw.decode("utf-8-sig"), parse_constant=store_layout.reject_constant
        )
    except (UnicodeDecodeError, RecursionError, ValueError) as exc:
        raise ValueError(f"{context}: invalid UTF-8 JSON ({exc})") from exc
    if not isinstance(parsed, dict):
        raise ValueError(f"{context}: top-level JSON value must be an object")
    return parsed


def build_taste_card_from_store(
    db_path: Path,
    *,
    label: str = "My Library",
    top: int = DEFAULT_TOP,
) -> cmp_types.TasteCard:
    """Build a privacy-safe `TasteCard` from counted plays in `db_path`."""
    if not isinstance(label, str) or not label.strip():
        raise ValueError("label must be a non-empty string")
    clean_label = _clean_card_text(label) or "Listener"
    try:
        clean_label.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError("label contains invalid Unicode surrogates") from exc
    if top < 1:
        raise ValueError("top must be at least 1")
    artist_labels: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    album_labels: dict[_Pair, dict[_Pair, int]] = defaultdict(lambda: defaultdict(int))
    track_labels: dict[_Pair, dict[_Pair, int]] = defaultdict(lambda: defaultdict(int))
    counted = [play for play in ins_read.load_plays(db_path) if play.counted]
    included_plays = 0
    for play in counted:
        artist = _clean_card_text(play.artist)
        track = _clean_card_text(play.track)
        if not artist:
            continue
        included_plays += 1
        artist_key = ins_read.norm_text(artist)
        artist_labels[artist_key][artist] += 1
        if track:
            track_labels[(artist_key, ins_read.norm_text(track))][(artist, track)] += 1
        if play.album is not None:
            album = _clean_card_text(play.album)
            if album:
                album_labels[(artist_key, ins_read.norm_text(album))][
                    (artist, album)
                ] += 1

    artists = [
        cmp_types.CardArtist(_pick_canonical(labels), sum(labels.values()))
        for labels in artist_labels.values()
    ]
    artists.sort(key=lambda item: (-item.plays, item.artist))
    albums = [
        cmp_types.CardAlbum(*_pick_canonical(labels), sum(labels.values()))
        for labels in album_labels.values()
    ]
    albums.sort(key=lambda item: (-item.plays, item.artist, item.album))
    tracks = [
        cmp_types.CardTrack(*_pick_canonical(labels), sum(labels.values()))
        for labels in track_labels.values()
    ]
    tracks.sort(key=lambda item: (-item.plays, item.artist, item.track))
    return cmp_types.TasteCard(
        clean_label,
        included_plays,
        tuple(artists[:top]),
        tuple(albums[:top]),
        tuple(tracks[:top]),
    )


def _parse_artists(raw: object) -> tuple[cmp_types.CardArtist, ...]:
    """Validate and parse the `artists` list from a taste-card payload."""
    if not isinstance(raw, list):
        raise ValueError("artists must be a list")
    items: list[cmp_types.CardArtist] = []
    for entry in raw:
        if not isinstance(entry, dict):
            raise ValueError("each artist entry must be an object")
        artist = _require_non_empty_str(entry.get("artist"), "artist")
        plays = _require_non_neg_int(entry.get("plays"), "plays")
        items.append(cmp_types.CardArtist(artist=artist, plays=plays))
    return tuple(items)


def _parse_albums(raw: object) -> tuple[cmp_types.CardAlbum, ...]:
    """Validate and parse the `albums` list from a taste-card payload."""
    if not isinstance(raw, list):
        raise ValueError("albums must be a list")
    items: list[cmp_types.CardAlbum] = []
    for entry in raw:
        if not isinstance(entry, dict):
            raise ValueError("each album entry must be an object")
        artist = _require_non_empty_str(entry.get("artist"), "artist")
        album = _require_non_empty_str(entry.get("album"), "album")
        plays = _require_non_neg_int(entry.get("plays"), "plays")
        items.append(cmp_types.CardAlbum(artist=artist, album=album, plays=plays))
    return tuple(items)


def _parse_tracks(raw: object) -> tuple[cmp_types.CardTrack, ...]:
    """Validate and parse the `tracks` list from a taste-card payload."""
    if not isinstance(raw, list):
        raise ValueError("tracks must be a list")
    items: list[cmp_types.CardTrack] = []
    for entry in raw:
        if not isinstance(entry, dict):
            raise ValueError("each track entry must be an object")
        artist = _require_non_empty_str(entry.get("artist"), "artist")
        track = _require_non_empty_str(entry.get("track"), "track")
        plays = _require_non_neg_int(entry.get("plays"), "plays")
        items.append(cmp_types.CardTrack(artist=artist, track=track, plays=plays))
    return tuple(items)


# fuzz-target
def parse_taste_card_bytes(raw: bytes) -> cmp_types.TasteCard:
    """Parse and strictly validate UTF-8 taste-card JSON bytes."""
    if len(raw) > _MAX_CARD_BYTES:
        raise ValueError(f"taste card exceeds {_MAX_CARD_BYTES} bytes")
    payload = _decode_json_object(raw, context="taste card")
    if payload.get("format") != cmp_types.TASTE_CARD_FORMAT:
        raise ValueError(f"unsupported taste-card format: {payload.get('format')!r}")
    label = _require_non_empty_str(payload.get("label"), "label")
    total_plays = _require_non_neg_int(payload.get("total_plays"), "total_plays")
    artists = _parse_artists(payload.get("artists"))
    albums = _parse_albums(payload.get("albums"))
    tracks = _parse_tracks(payload.get("tracks"))
    return cmp_types.TasteCard(
        label=label,
        total_plays=total_plays,
        artists=artists,
        albums=albums,
        tracks=tracks,
    )


def load_taste_card_file(path: Path) -> cmp_types.TasteCard:
    """Read a regular taste-card file safely without following symlinks and parse it."""
    try:
        loaded = atomic_write.read_bytes_nofollow(path, max_bytes=_MAX_CARD_BYTES)
    except OSError as exc:
        raise ValueError(f"could not read taste card {path}: {exc}") from exc
    return parse_taste_card_bytes(loaded.data)


def fetch_lastfm_taste_card(
    username: str,
    *,
    api_key: str,
    top: int = DEFAULT_TOP,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    fetcher: Fetcher | None = None,
) -> cmp_types.TasteCard:
    """Fetch a public Last.fm user's top artists into a `TasteCard`."""
    clean_user = _require_non_empty_str(username, "username")
    clean_key = _require_non_empty_str(api_key, "api_key")
    if top < 1:
        raise ValueError("top must be at least 1")
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError("timeout_s must be positive and finite")

    query = urllib.parse.urlencode(
        {
            "method": "user.gettopartists",
            "user": clean_user,
            "api_key": clean_key,
            "limit": str(top),
            "format": "json",
        }
    )
    url = f"{LASTFM_ENDPOINT}?{query}"
    fetch = fetcher if fetcher is not None else _default_fetch
    body = _fetch_bounded(fetch, url, timeout_s, source="Last.fm", secret=clean_key)

    payload = _decode_json_object(body, context="Last.fm response")
    if "error" in payload:
        detail = _redact_secret(
            f"Last.fm API error {payload.get('error')}: "
            f"{payload.get('message', 'API error')}",
            clean_key,
        )
        raise ValueError(detail)

    top_artists = payload.get("topartists")
    if not isinstance(top_artists, dict):
        raise ValueError("Last.fm response missing 'topartists' object")
    raw_artists = top_artists.get("artist", [])
    if isinstance(raw_artists, dict):
        raw_list: list[object] = [raw_artists]
    elif isinstance(raw_artists, list):
        raw_list = raw_artists
    else:
        raise ValueError("Last.fm 'artist' field must be an object or list")

    artists: list[cmp_types.CardArtist] = []
    for entry in raw_list:
        if not isinstance(entry, dict):
            raise ValueError("Last.fm artist entry must be an object")
        name = _require_non_empty_str(entry.get("name"), "artist name")
        plays = _parse_playcount(entry.get("playcount"), "playcount")
        artists.append(cmp_types.CardArtist(artist=name, plays=plays))

    artists.sort(key=lambda item: (-item.plays, item.artist))
    trimmed = tuple(artists[:top])
    return cmp_types.TasteCard(
        label=f"Last.fm: {clean_user}",
        total_plays=sum(item.plays for item in trimmed),
        artists=trimmed,
        albums=(),
        tracks=(),
    )


def fetch_listenbrainz_taste_card(
    username: str,
    *,
    top: int = DEFAULT_TOP,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    fetcher: Fetcher | None = None,
) -> cmp_types.TasteCard:
    """Fetch a public ListenBrainz user's all-time top artists into a `TasteCard`."""
    clean_user = _require_non_empty_str(username, "username")
    if clean_user in {".", ".."} or "/" in clean_user or "\\" in clean_user:
        raise ValueError("username contains invalid path characters")
    if top < 1:
        raise ValueError("top must be at least 1")
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError("timeout_s must be positive and finite")

    encoded_user = urllib.parse.quote(clean_user, safe="")
    url = f"{LISTENBRAINZ_STATS_BASE}{encoded_user}/artists?range=all_time&count={top}"
    fetch = fetcher if fetcher is not None else _default_fetch
    body = _fetch_bounded(fetch, url, timeout_s, source="ListenBrainz")

    data = _decode_json_object(body, context="ListenBrainz response")
    payload = data.get("payload")
    if not isinstance(payload, dict):
        raise ValueError("ListenBrainz response missing 'payload' object")
    raw_artists = payload.get("artists")
    if not isinstance(raw_artists, list):
        raise ValueError("ListenBrainz response missing 'artists' list")

    artists: list[cmp_types.CardArtist] = []
    for entry in raw_artists:
        if not isinstance(entry, dict):
            raise ValueError("ListenBrainz artist entry must be an object")
        name = _require_non_empty_str(entry.get("artist_name"), "artist_name")
        plays = _require_non_neg_int(entry.get("listen_count"), "listen_count")
        artists.append(cmp_types.CardArtist(artist=name, plays=plays))

    artists.sort(key=lambda item: (-item.plays, item.artist))
    trimmed = tuple(artists[:top])
    return cmp_types.TasteCard(
        label=f"ListenBrainz: {clean_user}",
        total_plays=sum(item.plays for item in trimmed),
        artists=trimmed,
        albums=(),
        tracks=(),
    )


def _index_artists(card: cmp_types.TasteCard) -> tuple[dict[str, int], dict[str, str]]:
    """Aggregate play counts and canonical display names by normalized artist key."""
    plays: dict[str, int] = {}
    names: dict[str, str] = {}
    for item in card.artists:
        key = ins_read.norm_text(item.artist)
        plays[key] = plays.get(key, 0) + item.plays
        names.setdefault(key, item.artist)
    return plays, names


def _tier_for_score(pct: float) -> str:
    """Map a 0..100 compatibility score to its human-readable tier label."""
    for threshold, label in _TIER_THRESHOLDS:
        if pct >= threshold:
            return label
    return "Very Low"


def compare_cards(
    left: cmp_types.TasteCard,
    right: cmp_types.TasteCard,
    *,
    top: int = 10,
) -> cmp_types.CompareReport:
    """Compare two taste cards and compute compatibility, shared artists, and recs."""
    if top < 1:
        raise ValueError("top must be at least 1")
    left_plays, left_names = _index_artists(left)
    right_plays, right_names = _index_artists(right)
    shared_keys = set(left_plays) & set(right_plays)
    union_keys = set(left_plays) | set(right_plays)
    max_left = max(left_plays.values(), default=0)
    max_right = max(right_plays.values(), default=0)
    if max_left > 0 and max_right > 0:
        l_scaled = {k: v / max_left for k, v in left_plays.items()}
        r_scaled = {k: v / max_right for k, v in right_plays.items()}
        dot = sum(l_scaled[key] * r_scaled[key] for key in shared_keys)
        mag_left = math.sqrt(sum(val * val for val in l_scaled.values()))
        mag_right = math.sqrt(sum(val * val for val in r_scaled.values()))
        cosine = dot / (mag_left * mag_right)
    else:
        cosine = 0.0
    jaccard = (len(shared_keys) / len(union_keys)) if union_keys else 0.0
    compatibility_pct = round(
        (_COSINE_WEIGHT * cosine + _JACCARD_WEIGHT * jaccard) * 100.0, 1
    )

    shared = [
        cmp_types.SharedArtist(left_names[k], left_plays[k], right_plays[k])
        for k in shared_keys
    ]
    shared.sort(
        key=lambda i: (
            -min(i.left_plays, i.right_plays),
            -(i.left_plays + i.right_plays),
            i.artist,
        )
    )
    rec_for_left = [
        cmp_types.CardArtist(right_names[k], right_plays[k])
        for k in set(right_plays) - set(left_plays)
    ]
    rec_for_left.sort(key=lambda item: (-item.plays, item.artist))
    rec_for_right = [
        cmp_types.CardArtist(left_names[k], left_plays[k])
        for k in set(left_plays) - set(right_plays)
    ]
    rec_for_right.sort(key=lambda item: (-item.plays, item.artist))

    return cmp_types.CompareReport(
        left_label=left.label,
        right_label=right.label,
        compatibility_pct=compatibility_pct,
        tier=_tier_for_score(compatibility_pct),
        shared_count=len(shared_keys),
        shared_artists=tuple(shared[:top]),
        recommended_for_left=tuple(rec_for_left[:top]),
        recommended_for_right=tuple(rec_for_right[:top]),
    )
