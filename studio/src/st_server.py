"""Loopback-only HTTP server and pure request router for Listensmith Studio.

Binds strictly to `127.0.0.1`, enforces Host/Origin/Sec-Fetch-Site guards, caps request
bodies at `MAX_BODY_BYTES`, sets nosniff/CSP response headers, and routes UI and JSON API
calls through `dispatch()` to `st_ui` and `st_api`.

Entry point assumptions: imported by `studio.py` and tests with `src/` on `sys.path`.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Final, cast
from urllib.parse import parse_qs, urlparse

import st_libs  # noqa: F401 - bootstraps sibling roles and shared libraries
import contract
import st_api
import st_compare_api
import st_setup
import st_ui
import store_db
import store_layout
import store_token

LOOPBACK_HOST: Final = "127.0.0.1"
DEFAULT_PORT: Final = 47833
#: Upload cap matching the importer file ceiling (64 MiB).
MAX_BODY_BYTES: Final = 64 * 1024 * 1024
_MAX_CONTENT_LENGTH_DIGITS: Final = 20
_DEFAULT_CSP: Final = (
    "default-src 'self'; img-src 'self' data: blob:; "
    "style-src 'self' 'unsafe-inline'; script-src 'self'; "
    "frame-ancestors 'none'"
)
_ALLOWED_SEC_FETCH_SITES: Final = frozenset({"same-origin", "none"})


@dataclass(frozen=True)
class HttpReply:
    """One serialized HTTP response ready for `BaseHTTPRequestHandler`."""

    status: int
    content_type: str
    body: bytes


def _json_reply(response: st_api.ApiResponse) -> HttpReply:
    """Serialize an `ApiResponse` to a UTF-8 JSON `HttpReply`."""
    raw = json.dumps(response.body, ensure_ascii=False).encode("utf-8")
    return HttpReply(response.status, "application/json; charset=utf-8", raw)


def is_loopback_origin(origin: str | None, *, bound_port: int | None = None) -> bool:
    """True when `origin` is absent (same-origin/CLI) or a matching loopback URL."""
    if origin is None:
        return True
    if not origin:
        return False
    try:
        parsed = urlparse(origin)
        port = parsed.port
    except ValueError:
        return False
    if parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        return False
    if bound_port is not None:
        return parsed.scheme == "http" and port == bound_port
    return parsed.scheme in {"http", "https"}


def _parse_content_length(cl_values: Sequence[str]) -> int | None:
    """Parse zero or one strict ASCII-digit `Content-Length` value; None if invalid."""
    if not cl_values:
        return 0
    if len(cl_values) > 1:
        return None
    stripped = cl_values[0].strip()
    if (
        not stripped
        or len(stripped) > _MAX_CONTENT_LENGTH_DIGITS
        or not stripped.isascii()
        or not stripped.isdigit()
    ):
        return None
    return int(stripped)


def _validate_request_headers(
    *,
    host: str | None,
    origin: str | None,
    sec_fetch_site: str | None,
    bound_port: int | None,
) -> HttpReply | None:
    """Enforce Host, Origin, and Sec-Fetch-Site loopback guards; None when allowed."""
    if bound_port is not None:
        allowed_hosts = {
            f"127.0.0.1:{bound_port}",
            f"localhost:{bound_port}",
            f"[::1]:{bound_port}",
        }
        if not host or host.strip().lower() not in allowed_hosts:
            return _json_reply(
                st_api.ApiResponse(403, {"error": "invalid Host header"})
            )
    if (
        sec_fetch_site is not None
        and sec_fetch_site.strip().lower() not in _ALLOWED_SEC_FETCH_SITES
    ):
        return _json_reply(
            st_api.ApiResponse(403, {"error": "cross-site request refused"})
        )
    if not is_loopback_origin(origin, bound_port=bound_port):
        return _json_reply(
            st_api.ApiResponse(403, {"error": "cross-origin request refused"})
        )
    return None


def _validate_header_values(
    *,
    hosts: Sequence[str],
    origins: Sequence[str],
    sec_fetch_sites: Sequence[str],
    bound_port: int | None,
) -> HttpReply | None:
    """Validate header multiplicity and values for Host, Origin, and Sec-Fetch-Site."""
    if bound_port is not None and len(hosts) != 1:
        return _json_reply(st_api.ApiResponse(403, {"error": "invalid Host header"}))
    if len(origins) > 1:
        return _json_reply(
            st_api.ApiResponse(403, {"error": "cross-origin request refused"})
        )
    for value in sec_fetch_sites:
        if value.strip().lower() not in _ALLOWED_SEC_FETCH_SITES:
            return _json_reply(
                st_api.ApiResponse(403, {"error": "cross-site request refused"})
            )
    return _validate_request_headers(
        host=hosts[0] if hosts else None,
        origin=origins[0] if origins else None,
        sec_fetch_site=sec_fetch_sites[0] if sec_fetch_sites else None,
        bound_port=bound_port,
    )


def _flat_query(query: str) -> dict[str, str]:
    """Flatten a URL query string into a single-value mapping."""
    return {
        key: values[0]
        for key, values in parse_qs(query, keep_blank_values=True).items()
        if values
    }


def _dispatch_get(
    db_path: Path, path: str, params: Mapping[str, str], config_dir: Path
) -> HttpReply:
    """Route a GET request to the Studio UI or a read-only JSON API endpoint."""
    if path in {"/", "/index.html"}:
        page = st_ui.render_studio_html(contract.project_version()).encode("utf-8")
        return HttpReply(200, "text/html; charset=utf-8", page)
    if path == "/studio.js":
        script = st_ui.render_studio_js().encode("utf-8")
        return HttpReply(200, "application/javascript; charset=utf-8", script)
    if path == "/api/health":
        return _json_reply(st_api.handle_health(db_path))
    if path == "/api/setup/status":
        return _json_reply(
            st_api.ApiResponse(
                200, st_setup.inspect_setup(db_path, config_dir).to_dict()
            )
        )
    if path == "/api/corrections":
        return _json_reply(st_api.handle_corrections_list(db_path))
    if path == "/api/lastfm/stats":
        return _json_reply(st_api.handle_lastfm_stats(db_path, params))
    if path == "/api/compare/card":
        return _json_reply(st_compare_api.handle_taste_card(db_path, params))
    if path.startswith("/api/compare/"):
        kind = path.removeprefix("/api/compare/")
        status, ctype, payload_bytes = st_compare_api.handle_visual_svg(
            db_path, kind, params
        )
        return HttpReply(status, ctype, payload_bytes)
    if path == "/api/insights/cleanup":
        try:
            window = int(params.get("window_seconds", "120"))
        except ValueError:
            return _json_reply(
                st_api.ApiResponse(400, {"error": "window_seconds must be an integer"})
            )
        return _json_reply(
            st_api.handle_cleanup_preview(db_path, window_seconds=window)
        )
    if path.startswith("/api/insights/"):
        kind = path.removeprefix("/api/insights/")
        return _json_reply(st_api.handle_discover(db_path, kind, params))
    return _json_reply(st_api.ApiResponse(404, {"error": "not found"}))


def _dispatch_post(
    db_path: Path,
    path: str,
    params: Mapping[str, str],
    body: bytes,
    max_body_bytes: int,
    config_dir: Path,
) -> HttpReply:
    """Route a POST request after header guards and body-size enforcement."""
    if len(body) > max_body_bytes:
        return _json_reply(st_api.ApiResponse(413, {"error": "request body too large"}))
    if path == "/api/setup/init":
        try:
            res = st_setup.run_init(db_path, config_dir)
        except (store_db.StoreError, store_token.TokenError) as error:
            return _json_reply(st_api.ApiResponse(400, {"error": str(error)}))
        except (sqlite3.Error, OSError) as error:
            return _json_reply(st_api.ApiResponse(500, {"error": str(error)}))
        return _json_reply(st_api.ApiResponse(200, res.to_dict()))
    if path == "/api/import/upload":
        try:
            min_sec = int(params.get("min_seconds", "30"))
        except ValueError:
            return _json_reply(
                st_api.ApiResponse(400, {"error": "min_seconds must be an integer"})
            )
        return _json_reply(
            st_api.handle_import_upload(
                db_path,
                source=params.get("source", ""),
                filename=params.get("filename", "upload.json"),
                raw_bytes=body,
                dry_run=params.get("dry_run", "").lower() in {"1", "true", "yes"},
                min_seconds=min_sec,
                include_podcasts=params.get("include_podcasts", "").lower()
                in {"1", "true", "yes"},
                max_bytes=max_body_bytes,
            )
        )
    if path in {
        "/api/import/lastfm",
        "/api/insights/cleanup/apply",
        "/api/corrections/undo",
        "/api/lastfm/enrich",
        "/api/lastfm/bridge",
        "/api/compare/match",
    }:
        decoded = store_layout.decode(body)
        if decoded is store_layout.NOT_JSON:
            return _json_reply(st_api.ApiResponse(400, {"error": "invalid JSON body"}))
        if not isinstance(decoded, dict):
            return _json_reply(
                st_api.ApiResponse(400, {"error": "JSON body must be an object"})
            )
        if path == "/api/import/lastfm":
            return _json_reply(st_api.handle_import_lastfm(db_path, decoded))
        if path == "/api/corrections/undo":
            return _json_reply(st_api.handle_corrections_undo(db_path, decoded))
        if path == "/api/lastfm/enrich":
            return _json_reply(st_api.handle_lastfm_enrich(db_path, decoded))
        if path == "/api/lastfm/bridge":
            return _json_reply(st_api.handle_lastfm_bridge(db_path, decoded))
        if path == "/api/compare/match":
            return _json_reply(st_compare_api.handle_compare_match(db_path, decoded))
        return _json_reply(st_api.handle_cleanup_apply(db_path, decoded))
    return _json_reply(st_api.ApiResponse(404, {"error": "not found"}))


def dispatch(
    db_path: Path,
    *,
    method: str,
    target: str,
    origin: str | None = None,
    host: str | None = None,
    sec_fetch_site: str | None = None,
    bound_port: int | None = None,
    body: bytes = b"",
    max_body_bytes: int = MAX_BODY_BYTES,
    config_dir: Path | None = None,
) -> HttpReply:
    """Pure HTTP router for Listensmith Studio (GET and POST)."""
    blocked = _validate_request_headers(
        host=host,
        origin=origin,
        sec_fetch_site=sec_fetch_site,
        bound_port=bound_port,
    )
    if blocked is not None:
        return blocked
    try:
        parsed = urlparse(target)
    except ValueError:
        return _json_reply(st_api.ApiResponse(400, {"error": "invalid request target"}))
    params = _flat_query(parsed.query)
    cfg = config_dir if config_dir is not None else db_path.parent / "config"
    if method == "GET":
        return _dispatch_get(db_path, parsed.path, params, cfg)
    if method == "POST":
        return _dispatch_post(db_path, parsed.path, params, body, max_body_bytes, cfg)
    return _json_reply(st_api.ApiResponse(405, {"error": "method not allowed"}))


class StudioServer(ThreadingHTTPServer):  # pragma: no cover - real socket bind seam
    """Loopback `ThreadingHTTPServer` holding the configured store and config paths."""

    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        db_path: Path,
        *,
        config_dir: Path | None = None,
        max_body_bytes: int = MAX_BODY_BYTES,
    ) -> None:
        """Bind the loopback HTTP server for `db_path` and `config_dir`."""
        self.db_path = db_path
        self.config_dir = config_dir
        self.max_body_bytes = max_body_bytes
        super().__init__(server_address, _StudioHandler)


class _StudioHandler(
    BaseHTTPRequestHandler
):  # pragma: no cover - real socket handler seam
    """Thin HTTP handler delegating every request to `dispatch()`."""

    timeout = 30.0

    def log_message(self, format: str, *args: object) -> None:
        del format, args

    @property
    def studio(self) -> StudioServer:
        return cast(StudioServer, self.server)

    def _write_reply(self, reply: HttpReply) -> None:
        self.send_response(reply.status)
        self.send_header("Content-Type", reply.content_type)
        self.send_header("Content-Length", str(len(reply.body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        csp = (
            "sandbox"
            if reply.content_type.startswith("image/svg+xml")
            else _DEFAULT_CSP
        )
        self.send_header("Content-Security-Policy", csp)
        self.end_headers()
        self.wfile.write(reply.body)

    def _check_headers(self) -> HttpReply | None:
        return _validate_header_values(
            hosts=self.headers.get_all("Host") or [],
            origins=self.headers.get_all("Origin") or [],
            sec_fetch_sites=self.headers.get_all("Sec-Fetch-Site") or [],
            bound_port=self.studio.server_port,
        )

    def do_GET(self) -> None:
        blocked = self._check_headers()
        if blocked is not None:
            self._write_reply(blocked)
            return
        self._write_reply(
            dispatch(
                self.studio.db_path,
                method="GET",
                target=self.path,
                origin=self.headers.get("Origin"),
                host=self.headers.get("Host"),
                sec_fetch_site=self.headers.get("Sec-Fetch-Site"),
                bound_port=self.studio.server_port,
                config_dir=self.studio.config_dir,
            )
        )

    def do_POST(self) -> None:
        blocked = self._check_headers()
        if blocked is not None:
            self._write_reply(blocked)
            return
        te_values = self.headers.get_all("Transfer-Encoding") or []
        if any(val.strip() for val in te_values):
            self._write_reply(
                _json_reply(
                    st_api.ApiResponse(
                        411,
                        {"error": "Transfer-Encoding is not supported"},
                    )
                )
            )
            return
        cl_values = self.headers.get_all("Content-Length") or []
        length = _parse_content_length(cl_values)
        if length is None:
            self._write_reply(
                _json_reply(
                    st_api.ApiResponse(400, {"error": "invalid Content-Length"})
                )
            )
            return
        if length > self.studio.max_body_bytes:
            self._write_reply(
                _json_reply(
                    st_api.ApiResponse(413, {"error": "request body too large"})
                )
            )
            return
        body = self.rfile.read(length) if length else b""
        if len(body) != length:
            self._write_reply(
                _json_reply(
                    st_api.ApiResponse(400, {"error": "truncated request body"})
                )
            )
            return
        self._write_reply(
            dispatch(
                self.studio.db_path,
                method="POST",
                target=self.path,
                origin=self.headers.get("Origin"),
                host=self.headers.get("Host"),
                sec_fetch_site=self.headers.get("Sec-Fetch-Site"),
                bound_port=self.studio.server_port,
                body=body,
                max_body_bytes=self.studio.max_body_bytes,
                config_dir=self.studio.config_dir,
            )
        )


def create_server(
    db_path: Path,
    *,
    config_dir: Path | None = None,
    port: int = DEFAULT_PORT,
    max_body_bytes: int = MAX_BODY_BYTES,
) -> StudioServer:  # pragma: no cover - real socket bind seam
    """Create a loopback-bound `StudioServer` on `127.0.0.1:<port>`."""
    return StudioServer(
        (LOOPBACK_HOST, port),
        db_path,
        config_dir=config_dir,
        max_body_bytes=max_body_bytes,
    )
