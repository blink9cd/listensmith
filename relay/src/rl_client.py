"""Loopback HTTP client for `listensmith relay` control and inspection commands.

Targets `http://127.0.0.1:<port>` directly via `http.client.HTTPConnection` with an
explicit per-call timeout and no proxy interference. Write requests authenticate with
the store write token read via `store_token.read_token`.

Entry point assumptions: imported only, with `src/` on `sys.path` via `rl_libs`.
"""

from __future__ import annotations

import http.client
import json
import os
import sys
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path
from typing import Final

import rl_libs  # noqa: F401 - puts contract, store_config, and store_token on sys.path
import contract
import rl_config
import rl_routes
import store_token

#: Loopback host every local relay client connects to.
LOOPBACK_HOST: Final = "127.0.0.1"
#: Default per-request HTTP timeout in seconds.
DEFAULT_TIMEOUT_S: Final = 5.0
#: Maximum HTTP response body read from the relay (1 MiB).
MAX_RESPONSE_BYTES: Final = 1024 * 1024
#: Valid TCP port bounds accepted by `relay_port`.
_MIN_TCP_PORT: Final = 1
_MAX_TCP_PORT: Final = 65535


class ClientError(Exception):
    """Base error for loopback relay client failures."""


class UnreachableError(ClientError):
    """The relay could not be reached over loopback or returned a malformed reply."""


@dataclass(frozen=True)
class ApiResponse:
    """One decoded JSON object response from the relay."""

    status: int
    data: dict[str, object]

    @property
    def ok(self) -> bool:
        """True when the relay answered 200 OK."""
        return self.status == HTTPStatus.OK

    @property
    def error_message(self) -> str:
        """The relay's `error` string, or a fallback naming the HTTP status."""
        raw = self.data.get("error")
        if isinstance(raw, str) and raw:
            return raw
        return f"HTTP {self.status}"


def relay_port(home: Path) -> int:
    """The relay's configured port under `home`, or the contract default if uninstalled."""
    config = rl_config.read_config_file(home)
    port = contract.load_defaults().relay_port if config is None else config.port
    if not (_MIN_TCP_PORT <= port <= _MAX_TCP_PORT):
        raise rl_config.RelayConfigError(
            f"{rl_config.CONFIG_NAME}: port {port} must be from "
            f"{_MIN_TCP_PORT} to {_MAX_TCP_PORT}"
        )
    return port


def loopback_url(port: int) -> str:
    """The loopback base URL for `port`."""
    return f"http://{LOOPBACK_HOST}:{port}/"


def current_uid() -> int:
    """The current process's user id on POSIX, or 0 on Windows."""
    if sys.platform == "win32":  # pragma: only-on win32
        return 0
    return os.getuid()  # pragma: only-on posix


def read_write_token(home: Path, *, uid: int | None = None) -> str:
    """Read the store write token under `home`, verifying owner-only permissions."""
    resolved_uid = current_uid() if uid is None else uid
    return store_token.read_token(store_token.token_path(home), uid=resolved_uid)


def request_json(
    port: int,
    method: str,
    path: str,
    *,
    payload: dict[str, object] | None = None,
    token: str | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> ApiResponse:
    """Send one loopback HTTP request to `127.0.0.1:<port>` and decode its JSON object."""
    headers: dict[str, str] = {"Host": f"{LOOPBACK_HOST}:{port}"}
    body: bytes | None = None
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
        headers["Content-Length"] = str(len(body))
    if token is not None:
        headers["Authorization"] = f"Token {token}"
    conn = http.client.HTTPConnection(LOOPBACK_HOST, port, timeout=timeout_s)
    try:
        conn.request(method, path, body=body, headers=headers)
        response = conn.getresponse()
        raw = response.read(MAX_RESPONSE_BYTES + 1)
        status = response.status
    except (OSError, http.client.HTTPException) as error:
        raise UnreachableError(
            f"relay at {LOOPBACK_HOST}:{port} is unreachable ({type(error).__name__})"
        ) from None
    finally:
        conn.close()
    if len(raw) > MAX_RESPONSE_BYTES:
        raise UnreachableError(
            f"relay at {LOOPBACK_HOST}:{port} returned an oversized response"
        )
    try:
        decoded = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise UnreachableError(
            f"relay at {LOOPBACK_HOST}:{port} returned invalid JSON (HTTP {status})"
        ) from None
    if not isinstance(decoded, dict):
        raise UnreachableError(
            f"relay at {LOOPBACK_HOST}:{port} returned a non-object JSON response"
        )
    return ApiResponse(status=status, data=decoded)


def get_now(
    home: Path,
    *,
    port: int | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> ApiResponse:
    """Fetch the current now-playing view from `GET /now`."""
    target_port = relay_port(home) if port is None else port
    return request_json(target_port, "GET", rl_routes.NOW_PATH, timeout_s=timeout_s)


def post_player_control(
    home: Path,
    action: str,
    *,
    position_seconds: float | None = None,
    port: int | None = None,
    uid: int | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> ApiResponse:
    """Send a Music.app playback control command to `POST /1/player-control`."""
    target_port = relay_port(home) if port is None else port
    token = read_write_token(home, uid=uid)
    payload: dict[str, object] = {"action": action}
    if position_seconds is not None:
        payload["position_seconds"] = position_seconds
    return request_json(
        target_port,
        "POST",
        rl_routes.PLAYER_CONTROL_PATH,
        payload=payload,
        token=token,
        timeout_s=timeout_s,
    )


def post_lyrics_offset(
    home: Path,
    key: str,
    step: str,
    *,
    port: int | None = None,
    uid: int | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> ApiResponse:
    """Nudge or reset a track's lyrics offset via `POST /1/lyrics-offset`."""
    target_port = relay_port(home) if port is None else port
    token = read_write_token(home, uid=uid)
    return request_json(
        target_port,
        "POST",
        rl_routes.LYRICS_OFFSET_PATH,
        payload={"key": key, "step": step},
        token=token,
        timeout_s=timeout_s,
    )


def get_lookup_prefs(
    home: Path,
    *,
    port: int | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> ApiResponse:
    """Read the relay's online lookup preferences from `GET /1/lookup-prefs`."""
    target_port = relay_port(home) if port is None else port
    return request_json(
        target_port, "GET", rl_routes.LOOKUP_PREFS_PATH, timeout_s=timeout_s
    )


def post_lookup_prefs(
    home: Path,
    *,
    auto_fetch_lyrics: bool | None = None,
    online_lookup_notes: bool | None = None,
    port: int | None = None,
    uid: int | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> ApiResponse:
    """Update one or both online lookup switches via `POST /1/lookup-prefs`."""
    target_port = relay_port(home) if port is None else port
    token = read_write_token(home, uid=uid)
    payload: dict[str, object] = {}
    if auto_fetch_lyrics is not None:
        payload["auto_fetch_lyrics"] = auto_fetch_lyrics
    if online_lookup_notes is not None:
        payload["online_lookup_notes"] = online_lookup_notes
    return request_json(
        target_port,
        "POST",
        rl_routes.LOOKUP_PREFS_PATH,
        payload=payload,
        token=token,
        timeout_s=timeout_s,
    )


def post_lyrics_never_search(
    home: Path,
    key: str,
    *,
    port: int | None = None,
    uid: int | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> ApiResponse:
    """Mark a track as never-search via `POST /1/lyrics-never-search`."""
    target_port = relay_port(home) if port is None else port
    token = read_write_token(home, uid=uid)
    return request_json(
        target_port,
        "POST",
        rl_routes.LYRICS_NEVER_SEARCH_PATH,
        payload={"key": key},
        token=token,
        timeout_s=timeout_s,
    )
