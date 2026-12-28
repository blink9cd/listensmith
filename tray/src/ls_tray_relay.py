"""Loopback relay HTTP actions for ListenSmith's PageAppWindow backend.

Implements `now-playing`, `lyrics-offset`, and `lyrics-never-search` against the
loopback relay (`http://127.0.0.1:<port>`). Reads `~/.config/listensmith/token` inside
Python so credentials never cross into WebView2 JavaScript.

Entry point assumptions: imported by `ls_tray_actions.py` after `tray.py` bootstraps
`src/` and shared workspace libraries on `sys.path`.
"""

from __future__ import annotations

import base64
import http.client
import ipaddress
import json
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import atomic_write
import ls_tray_check
import ls_tray_config

#: Envelope schema version required by `TrayKit.Core.PageAppReplyShaper`.
SCHEMA_VERSION: Final = 1
#: Size and timeout bounds for loopback relay HTTP calls.
MAX_REQUEST_BYTES: Final = 64 * 1024
MAX_TOKEN_BYTES: Final = 4 * 1024
MAX_ART_BYTES: Final = 2 * 1024 * 1024
NOW_PLAYING_TIMEOUT_S: Final = 2.0
POST_TIMEOUT_S: Final = 5.0
_SAFE_ART_MIMES: Final = frozenset(
    {"image/png", "image/jpeg", "image/webp", "image/gif"}
)


class RelayActionError(Exception):
    """Raised when a relay action request is invalid or its token is unreadable."""


@dataclass(frozen=True)
class HttpReply:
    """Minimal HTTP response returned by the injectable loopback HTTP seam."""

    status: int
    content_type: str
    body: bytes


#: Loopback HTTP seam: `(method, url, headers, body, timeout_s) -> HttpReply`.
HttpFn = Callable[[str, str, dict[str, str], bytes | None, float], HttpReply]


def default_http(
    method: str,
    url: str,
    headers: dict[str, str],
    body: bytes | None,
    timeout: float,
) -> HttpReply:
    """Perform one bounded loopback-only HTTP request without redirects or proxies."""
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1":
        raise RelayActionError("only loopback 127.0.0.1 HTTP requests are permitted")
    target = parsed.path or "/"
    if parsed.query:
        target = f"{target}?{parsed.query}"
    conn = http.client.HTTPConnection("127.0.0.1", parsed.port or 80, timeout=timeout)
    try:
        conn.request(method, target, body=body, headers=headers)
        resp = conn.getresponse()
        limit = MAX_ART_BYTES + 1 if 200 <= resp.status < 300 else MAX_REQUEST_BYTES
        ctype = resp.getheader("Content-Type") or "application/octet-stream"
        return HttpReply(resp.status, ctype, resp.read(limit))
    finally:
        conn.close()


def _read_token(home: Path) -> str:
    """Read `~/.config/listensmith/token` via no-follow IO."""
    token_path = home / ".config" / "listensmith" / "token"
    try:
        raw = atomic_write.read_bytes_nofollow(
            token_path, max_bytes=MAX_TOKEN_BYTES
        ).data
    except OSError as error:
        raise RelayActionError(f"store/relay token is unreadable: {error}") from error
    token = raw.decode("utf-8", errors="strict").strip()
    if not token:
        raise RelayActionError("store/relay token file is empty")
    return token


def _fetch_lyrics(
    base: str, quoted_key: str, http_fn: HttpFn
) -> dict[str, object] | None:
    """Fetch `/lyrics/<key>` JSON dict, returning None on 404 or transport failure."""
    try:
        resp = http_fn(
            "GET", f"{base}/lyrics/{quoted_key}", {}, None, NOW_PLAYING_TIMEOUT_S
        )
    except (OSError, http.client.HTTPException):
        return None
    if resp.status != 200:
        return None
    try:
        parsed = json.loads(resp.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _fetch_art_data_url(base: str, quoted_key: str, http_fn: HttpFn) -> str | None:
    """Fetch `/art/<key>` and encode as a bounded base64 `data:` URI, or None."""
    try:
        resp = http_fn(
            "GET", f"{base}/art/{quoted_key}", {}, None, NOW_PLAYING_TIMEOUT_S
        )
    except (OSError, http.client.HTTPException):
        return None
    mime = resp.content_type.split(";")[0].strip().lower()
    if (
        resp.status == 200
        and mime in _SAFE_ART_MIMES
        and 0 < len(resp.body) <= MAX_ART_BYTES
    ):
        encoded = base64.b64encode(resp.body).decode("ascii")
        return f"data:{mime};base64,{encoded}"
    return None


def handle_now_playing(home: Path, http_fn: HttpFn) -> dict[str, object]:
    """Fetch `/now`, plus `/lyrics/<key>` and `/art/<key>` when a track is active."""
    base = ls_tray_config.relay_base_url(home)
    try:
        now_resp = http_fn("GET", f"{base}/now", {}, None, NOW_PLAYING_TIMEOUT_S)
    except (OSError, http.client.HTTPException):
        return {
            "schema": SCHEMA_VERSION,
            "relay_running": False,
            "relay_url": base,
            "now": None,
            "lyrics": None,
            "art_data_url": None,
        }

    if now_resp.status != 200:
        return {
            "schema": SCHEMA_VERSION,
            "relay_running": False,
            "relay_url": base,
            "now": None,
            "lyrics": None,
            "art_data_url": None,
        }

    try:
        loaded = json.loads(now_resp.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        loaded = None
    now_data: dict[str, object] | None = loaded if isinstance(loaded, dict) else None

    lyrics_data: dict[str, object] | None = None
    art_data_url: str | None = None
    track_key = now_data.get("key") if now_data is not None else None
    if isinstance(track_key, str) and track_key:
        quoted = urllib.parse.quote(track_key, safe="")
        lyrics_data = _fetch_lyrics(base, quoted, http_fn)
        art_data_url = _fetch_art_data_url(base, quoted, http_fn)

    return {
        "schema": SCHEMA_VERSION,
        "relay_running": True,
        "relay_url": base,
        "now": now_data,
        "lyrics": lyrics_data,
        "art_data_url": art_data_url,
    }


def _post_authenticated(
    home: Path,
    path: str,
    payload: dict[str, object],
    http_fn: HttpFn,
) -> dict[str, object]:
    """Send an authenticated loopback POST to *relay* and return `{schema, ok, detail}`."""
    token = _read_token(home)
    base = ls_tray_config.relay_base_url(home)
    body = json.dumps(payload).encode("utf-8")
    headers = {
        "Authorization": f"Token {token}",
        "Content-Type": "application/json",
    }
    try:
        resp = http_fn("POST", f"{base}{path}", headers, body, POST_TIMEOUT_S)
    except (OSError, http.client.HTTPException) as error:
        return {
            "schema": SCHEMA_VERSION,
            "ok": False,
            "detail": f"relay unreachable: {error}",
        }
    if 200 <= resp.status < 300:
        return {"schema": SCHEMA_VERSION, "ok": True, "detail": "ok"}
    detail = ls_tray_check.sanitize_text(
        resp.body.decode("utf-8", errors="replace"), limit=180
    )
    return {
        "schema": SCHEMA_VERSION,
        "ok": False,
        "detail": detail or f"HTTP {resp.status}",
    }


def handle_lyrics_offset(
    key: str, req: dict[str, object], home: Path, http_fn: HttpFn
) -> dict[str, object]:
    """Translate `{key, delta_ms?, reset?}` into `POST /1/lyrics-offset`."""
    if req.get("reset") is True:
        step = "reset"
    else:
        delta = req.get("delta_ms")
        if not isinstance(delta, int) or isinstance(delta, bool) or delta == 0:
            raise RelayActionError(
                "delta_ms must be a non-zero integer or reset must be true"
            )
        step = "earlier" if delta > 0 else "later"
    return _post_authenticated(
        home, "/1/lyrics-offset", {"key": key, "step": step}, http_fn
    )


def _is_shareable_host(host: str) -> bool:
    """Return True if *host* is a non-loopback, non-unspecified IP or DNS host."""
    if not host:
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        normalized = host.rstrip(".")
        return bool(normalized) and (
            normalized != "localhost" and not normalized.endswith(".localhost")
        )
    mapped = getattr(ip, "ipv4_mapped", None)
    target = ip if mapped is None else mapped
    return not (target.is_loopback or target.is_unspecified)


def live_page_share_url(poll: ls_tray_check.ServicePoll) -> str | None:
    """Return the first non-loopback `('page', url)` row from `relay status --json`."""
    if poll.payload is None:
        return None
    rows = poll.payload.get("rows")
    if not isinstance(rows, list):
        return None
    for row in rows:
        if (
            isinstance(row, list)
            and len(row) >= 2
            and row[0] == "page"
            and isinstance(row[1], str)
        ):
            candidate = row[1].strip()
            parsed = urllib.parse.urlsplit(candidate)
            host = (parsed.hostname or "").lower()
            if parsed.scheme in ("http", "https") and _is_shareable_host(host):
                return candidate
    return None


def handle_lyrics_never_search(
    key: str, home: Path, http_fn: HttpFn
) -> dict[str, object]:
    """Send one-way `POST /1/lyrics-never-search` for *key*."""
    return _post_authenticated(home, "/1/lyrics-never-search", {"key": key}, http_fn)
