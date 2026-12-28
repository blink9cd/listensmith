"""Shared HTTP bounds, redaction, and coercion helpers for `listensmith lastfm`.

Entry point assumptions: imported only, with `lastfm/src` on `sys.path`.
"""

from __future__ import annotations

import http.client
import json
import math
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Sequence
from typing import IO, Final

#: Maximum bytes read from a single remote HTTP response (16 MiB).
MAX_RESPONSE_BYTES: Final = 16 * 1024 * 1024
#: Replacement marker inserted for redacted credentials.
REDACTED: Final = "[REDACTED]"
#: Exception tuple caught when decoding untrusted UTF-8 JSON payloads.
JSON_DECODE_ERRORS: Final = (
    UnicodeDecodeError,
    json.JSONDecodeError,
    RecursionError,
    ValueError,
)


def reject_constant(name: str) -> object:
    """Refuse NaN, Infinity, and -Infinity in JSON payloads."""
    raise ValueError(f"non-standard JSON constant {name}")


def decode_json_object(raw: bytes) -> dict[str, object] | None:
    """Decode UTF-8 (with optional BOM) JSON bytes into a dict, or None."""
    try:
        data = json.loads(raw.decode("utf-8-sig"), parse_constant=reject_constant)
    except JSON_DECODE_ERRORS:
        return None
    return data if isinstance(data, dict) else None


def lastfm_api_error(raw: bytes) -> str | None:
    """Extract Last.fm API `error` code and message from JSON `raw`, or None."""
    data = decode_json_object(raw)
    if data is not None and "error" in data:
        return f"Last.fm API error {data['error']}: {data.get('message', 'API error')}"
    return None


def parse_str_list(value: object, field: str, filename: str) -> list[str]:
    """Validate that `value` is a JSON list of strings."""
    if not isinstance(value, list) or not all(isinstance(k, str) for k in value):
        raise ValueError(f"invalid bridge state field {field!r}: {filename}")
    return list(value)


def is_valid_utf8_str(text: str) -> bool:
    """Return True when `text` can be UTF-8 encoded (no lone UTF-16 surrogates)."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def as_nonneg_int(value: object, max_value: int | None = None) -> int:
    """Parse a non-negative integer from an int or ASCII decimal string, else `0`."""
    result = 0
    if isinstance(value, int) and not isinstance(value, bool):
        result = value if value >= 0 else 0
    elif isinstance(value, str):
        stripped = value.strip()
        if stripped.isascii() and stripped.isdigit():
            try:
                result = int(stripped)
            except ValueError:
                return max_value if max_value is not None else 0
    return min(result, max_value) if max_value is not None else result


def redact_secrets(text: str, secrets: Sequence[str]) -> str:
    """Replace raw and URL-encoded forms of every credential in `secrets`."""
    result = text
    for secret in secrets:
        if not secret:
            continue
        for variant in (
            secret,
            urllib.parse.quote_plus(secret),
            urllib.parse.quote(secret, safe=""),
        ):
            result = result.replace(variant, REDACTED)
    return result


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse HTTP redirects so credentials and URLs never follow untrusted hops."""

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


def build_no_redirect_opener() -> urllib.request.OpenerDirector:
    """Return a `urllib.request` opener that refuses all HTTP redirects."""
    return urllib.request.build_opener(_NoRedirectHandler)


def is_permanent_http_error(exc: Exception) -> bool:
    """True when `exc` is an HTTP 3xx redirect or 4xx error other than 429."""
    return (
        isinstance(exc, urllib.error.HTTPError)
        and 300 <= exc.code < 500
        and exc.code != 429
    )


def validate_timeouts(timeout_s: float, sleep_s: float) -> None:
    """Raise `ValueError` when `timeout_s` or `sleep_s` is non-finite or out of range."""
    if (
        not math.isfinite(timeout_s)
        or timeout_s <= 0
        or not math.isfinite(sleep_s)
        or sleep_s < 0
    ):
        raise ValueError("timeout_s must be > 0 and sleep_s must be >= 0 (finite)")
