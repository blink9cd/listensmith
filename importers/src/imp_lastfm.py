"""Last.fm scrobble archive and live `user.getRecentTracks` history importer.

Parses both offline Last.fm JSON exports (full `user.getRecentTracks` responses or raw
lists of track dicts) and live paginated API responses into contract-shaped foreign
listen dicts via `imp_pipeline`.

Entry point assumptions: imported by `importers.py` and tests with `src/` on `sys.path`.
"""

from __future__ import annotations

import http.client
import json
import math
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import IO, Final, cast

import imp_libs  # noqa: F401 - bootstraps store, contract, and shared utilities
import atomic_write
import imp_pipeline
import store_layout

SOURCE_NAME: Final = "lastfm"
CLIENT_NAME: Final = "listensmith_import_lastfm"
API_ENDPOINT: Final = "https://ws.audioscrobbler.com/2.0/"
DEFAULT_PAGE_SIZE: Final = 200
DEFAULT_TIMEOUT_S: Final = 15.0
DEFAULT_MAX_RETRIES: Final = 3
DEFAULT_SLEEP_S: Final = 0.25
MAX_PAGES: Final = 10_000
MAX_RESPONSE_BYTES: Final = 16 * 1024 * 1024
_FETCH_ERRORS: Final = (
    urllib.error.URLError,
    http.client.HTTPException,
    TimeoutError,
    OSError,
)
_JSON_DECODE_ERRORS: Final = (
    UnicodeDecodeError,
    json.JSONDecodeError,
    RecursionError,
    ValueError,
)


def _error_outcome(message: str) -> tuple[imp_pipeline.ParseOutcome, int, int]:
    """Build an empty `ParseOutcome` carrying one error message with `(1, 1)` paging."""
    return (imp_pipeline.ParseOutcome(SOURCE_NAME, (), {}, (message,)), 1, 1)


def _parse_ascii_uint(raw: str) -> int | None:
    """Parse an ASCII non-negative decimal integer string, or return None."""
    stripped = raw.strip()
    if not (stripped.isascii() and stripped.isdigit()):
        return None
    try:
        return int(stripped)
    except ValueError:
        return None


def _parse_positive_int(raw: object, default: int = 1) -> int:
    """Parse a positive integer from an int or string, returning `default` otherwise."""
    if isinstance(raw, bool):
        return default
    if isinstance(raw, int):
        return raw if raw >= 1 else default
    if isinstance(raw, str):
        value = _parse_ascii_uint(raw)
        return value if value is not None and value >= 1 else default
    return default


def _extract_text_and_mbid(raw: object) -> tuple[str, str | None]:
    """Extract `(name, optional_uuid)` from a Last.fm string or `{"#text", "mbid"}` dict."""
    if isinstance(raw, str):
        return raw.strip(), None
    if isinstance(raw, dict):
        text_raw = raw.get("#text")
        name = text_raw.strip() if isinstance(text_raw, str) else ""
        mbid_raw = raw.get("mbid")
        mbid = (
            imp_pipeline.normalize_uuid(mbid_raw) if isinstance(mbid_raw, str) else None
        )
        return name, mbid
    return "", None


def _parse_uts(entry: Mapping[str, object]) -> int | None:
    """Parse contract-bounded Unix seconds from `entry["date"]["uts"]`."""
    date_obj = entry.get("date")
    if not isinstance(date_obj, dict):
        return None
    uts = date_obj.get("uts")
    if isinstance(uts, bool):
        return None
    if isinstance(uts, int):
        seconds = uts
    elif isinstance(uts, str):
        parsed = _parse_ascii_uint(uts)
        if parsed is None:
            return None
        seconds = parsed
    else:
        return None
    if seconds < imp_pipeline.MIN_LISTENED_AT or seconds > imp_pipeline.MAX_LISTENED_AT:
        return None
    return seconds


def _is_now_playing(entry: Mapping[str, object]) -> bool:
    """True when the track entry represents an in-progress Last.fm scrobble."""
    attr = entry.get("@attr")
    if not isinstance(attr, dict):
        return False
    flag = attr.get("nowplaying")
    return flag is True or (isinstance(flag, str) and flag.strip().lower() == "true")


def _extract_origin_url(entry: Mapping[str, object]) -> str | None:
    """Return a cleaned `http://` or `https://` track URL, or None."""
    url_raw = entry.get("url")
    if isinstance(url_raw, str):
        cleaned = url_raw.strip()
        if cleaned.startswith(("https://", "http://")):
            return cleaned
    return None


def _parse_track_entry(
    entry: object, *, client_version: str
) -> imp_pipeline.Listen | str:
    """Convert one Last.fm track object into a listen dict or a skip-reason key."""
    if not isinstance(entry, dict):
        return "missing_metadata"
    if _is_now_playing(entry):
        return "now_playing"
    artist_name, artist_mbid = _extract_text_and_mbid(entry.get("artist"))
    name_raw = entry.get("name")
    track_name = name_raw.strip() if isinstance(name_raw, str) else ""
    if not artist_name or not track_name:
        return "missing_metadata"
    listened_at = _parse_uts(entry)
    if listened_at is None:
        return "invalid_timestamp"
    album_name, release_mbid = _extract_text_and_mbid(entry.get("album"))
    extra_info: dict[str, object] = {"music_service": "last.fm"}
    rec_raw = entry.get("mbid")
    rec_mbid = (
        imp_pipeline.normalize_uuid(rec_raw) if isinstance(rec_raw, str) else None
    )
    if rec_mbid is not None:
        extra_info["recording_mbid"] = rec_mbid
    if release_mbid is not None:
        extra_info["release_mbid"] = release_mbid
    if artist_mbid is not None:
        extra_info["artist_mbids"] = [artist_mbid]
    origin_url = _extract_origin_url(entry)
    if origin_url is not None:
        extra_info["origin_url"] = origin_url
    try:
        return imp_pipeline.build_listen(
            listened_at=listened_at,
            artist_name=artist_name,
            track_name=track_name,
            release_name=album_name or None,
            submission_client=CLIENT_NAME,
            submission_client_version=client_version,
            extra_info=extra_info,
        )
    except imp_pipeline.InputError:
        return "invalid_metadata"


def _unwrap_payload(
    payload: object,
) -> tuple[list[object] | None, int, int, str | None]:
    """Extract `(tracks, page, total_pages, error_message)` from decoded JSON."""
    if isinstance(payload, list):
        return payload, 1, 1, None
    if not isinstance(payload, dict):
        return None, 1, 1, "Last.fm payload must be a JSON object or array"
    if "error" in payload:
        code = payload.get("error")
        message = payload.get("message", "API error")
        return None, 1, 1, f"Last.fm API error {code}: {message}"

    recent = payload.get("recenttracks")
    if not isinstance(recent, dict):
        return None, 1, 1, "Last.fm payload missing 'recenttracks' object"

    attr = recent.get("@attr")
    attr_dict = attr if isinstance(attr, dict) else {}
    page = _parse_positive_int(attr_dict.get("page"), 1)
    total_pages = _parse_positive_int(attr_dict.get("totalPages"), 1)

    raw_tracks = recent.get("track")
    if raw_tracks is None:
        return [], page, total_pages, None
    # Last.fm returns a single dict instead of a 1-element list when only one track exists.
    if isinstance(raw_tracks, dict):
        return [raw_tracks], page, total_pages, None
    if isinstance(raw_tracks, list):
        return raw_tracks, page, total_pages, None
    return None, 1, 1, "Last.fm 'recenttracks.track' has unexpected type"


# fuzz-target
def parse_lastfm_page_bytes(
    raw: bytes, *, client_version: str = "0.1.0"
) -> tuple[imp_pipeline.ParseOutcome, int, int]:
    """Parse one Last.fm JSON page or offline track list into `(outcome, page, total_pages)`."""
    try:
        text = raw.decode("utf-8-sig")
        payload: object = json.loads(text, parse_constant=store_layout.reject_constant)
    except _JSON_DECODE_ERRORS as error:
        return _error_outcome(f"invalid Last.fm JSON: {error}")

    tracks, page, total_pages, error_msg = _unwrap_payload(payload)
    if error_msg is not None or tracks is None:
        return _error_outcome(error_msg or "invalid Last.fm payload")

    listens: list[imp_pipeline.Listen] = []
    skipped: dict[str, int] = {}
    for entry in tracks:
        parsed = _parse_track_entry(entry, client_version=client_version)
        if isinstance(parsed, str):
            skipped[parsed] = skipped.get(parsed, 0) + 1
        else:
            listens.append(parsed)

    return (
        imp_pipeline.ParseOutcome(SOURCE_NAME, tuple(listens), skipped, ()),
        page,
        total_pages,
    )


def load_lastfm_file(
    path: Path, *, client_version: str = "0.1.0"
) -> imp_pipeline.ParseOutcome:
    """Read a regular Last.fm JSON file from disk and parse its listens."""
    raw = imp_pipeline.read_regular_bytes(path)
    outcome, _, _ = parse_lastfm_page_bytes(raw, client_version=client_version)
    return outcome


def _build_page_url(
    username: str, api_key: str, page: int, date_from: int | None, date_to: int | None
) -> str:
    """Construct a `user.getRecentTracks` query URL for one page."""
    params: dict[str, str] = {
        "method": "user.getRecentTracks",
        "user": username,
        "api_key": api_key,
        "format": "json",
        "limit": str(DEFAULT_PAGE_SIZE),
        "page": str(page),
    }
    if date_from is not None:
        params["from"] = str(date_from)
    if date_to is not None:
        params["to"] = str(date_to)
    return f"{API_ENDPOINT}?{urllib.parse.urlencode(params)}"


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse HTTP redirects so API keys and URLs never follow untrusted hops."""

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


def _default_fetcher(
    client_version: str,
) -> Callable[[str, float], bytes]:  # pragma: no cover - live network seam
    """Return a polite `urllib.request` fetcher with an explicit per-call timeout."""

    def _fetch(url: str, timeout: float) -> bytes:
        req = urllib.request.Request(
            url, headers={"User-Agent": f"Listensmith/{client_version}"}
        )
        opener = urllib.request.build_opener(_NoRedirectHandler)
        with opener.open(req, timeout=timeout) as response:
            data = cast(bytes, response.read(MAX_RESPONSE_BYTES + 1))
        if len(data) > MAX_RESPONSE_BYTES:
            raise imp_pipeline.InputError(
                f"Last.fm response exceeds {MAX_RESPONSE_BYTES} bytes"
            )
        return data

    return _fetch


def _require_resume_bound(
    data: Mapping[str, object], key: str, state_file: Path
) -> int | None:
    """Validate optional `date_from`/`date_to` checkpoint timestamp."""
    raw = data.get(key)
    if raw is None:
        return None
    if (
        isinstance(raw, bool)
        or not isinstance(raw, int)
        or not (imp_pipeline.MIN_LISTENED_AT <= raw <= imp_pipeline.MAX_LISTENED_AT)
    ):
        raise imp_pipeline.InputError(f"{state_file}: invalid state field {key!r}")
    return raw


def _check_date_bounds(
    date_from: int | None, date_to: int | None, context: str
) -> None:
    """Raise `InputError` when both bounds are set and `date_from > date_to`."""
    if date_from is not None and date_to is not None and date_from > date_to:
        raise imp_pipeline.InputError(f"{context}: date_from must not exceed date_to")


def _read_resume_state(
    state_file: Path | None, username: str
) -> tuple[int, int | None, int | None, bool]:
    """Read `(next_page, date_from, date_to, resumed)` from `state_file` for `username`."""
    if state_file is None or not state_file.exists():
        return 1, None, None, False
    raw = imp_pipeline.read_regular_bytes(state_file)
    try:
        data: object = json.loads(
            raw.decode("utf-8"), parse_constant=store_layout.reject_constant
        )
    except _JSON_DECODE_ERRORS as error:
        raise imp_pipeline.InputError(
            f"{state_file}: corrupt Last.fm state file ({error})"
        ) from error
    if isinstance(data, dict) and data.get("username") == username:
        raw_page = data.get("next_page")
        if isinstance(raw_page, bool) or not isinstance(raw_page, int) or raw_page < 1:
            raise imp_pipeline.InputError(
                f"{state_file}: invalid state field 'next_page'"
            )
        saved_from = _require_resume_bound(data, "date_from", state_file)
        saved_to = _require_resume_bound(data, "date_to", state_file)
        _check_date_bounds(saved_from, saved_to, str(state_file))
        return raw_page, saved_from, saved_to, True
    return 1, None, None, False


def _write_checkpoint(
    state_file: Path,
    username: str,
    next_page: int,
    date_from: int | None,
    date_to: int,
) -> None:
    """Atomically persist the next Last.fm page and pinned `date_from`/`date_to` bounds."""
    state_file.parent.mkdir(parents=True, exist_ok=True)
    payload: dict[str, object] = {
        "username": username,
        "next_page": next_page,
        "date_from": date_from,
        "date_to": date_to,
    }
    atomic_write.replace_text(state_file, json.dumps(payload) + "\n")


def _fetch_page_with_retries(
    *,
    url: str,
    page: int,
    api_key: str,
    timeout_s: float,
    sleep_s: float,
    fetch_fn: Callable[[str, float], bytes],
    sleep_fn: Callable[[float], None],
) -> bytes:
    """Fetch one Last.fm API page with escalating backoff on transient network errors."""
    last_error_text = ""
    for attempt in range(DEFAULT_MAX_RETRIES):
        try:
            data = fetch_fn(url, timeout_s)
        except _FETCH_ERRORS as error:
            last_error_text = str(error)
            if isinstance(error, urllib.error.HTTPError):
                is_permanent = 300 <= error.code < 500 and error.code != 429
                error.close()
                if is_permanent:
                    break
            if attempt + 1 < DEFAULT_MAX_RETRIES and sleep_s > 0:
                sleep_fn(sleep_s * (2**attempt))
            continue
        if len(data) > MAX_RESPONSE_BYTES:
            raise imp_pipeline.InputError(
                f"Last.fm response on page {page} exceeds {MAX_RESPONSE_BYTES} bytes"
            )
        return data
    detail = imp_pipeline.redact_secret(last_error_text, api_key)
    raise imp_pipeline.InputError(
        f"Last.fm request failed on page {page} after "
        f"{DEFAULT_MAX_RETRIES} attempts: {detail}"
    ) from None


def fetch_lastfm_history(
    *,
    username: str,
    api_key: str,
    date_from: int | None = None,
    date_to: int | None = None,
    state_file: Path | None = None,
    client_version: str = "0.1.0",
    timeout_s: float = DEFAULT_TIMEOUT_S,
    sleep_s: float = DEFAULT_SLEEP_S,
    fetcher: Callable[[str, float], bytes] | None = None,
    sleeper: Callable[[float], None] | None = None,
    on_page: Callable[[imp_pipeline.ParseOutcome], None] | None = None,
) -> imp_pipeline.ParseOutcome:
    """Paginate `user.getRecentTracks` for `username`, checkpointing progress if given."""
    clean_user = username.strip()
    clean_key = api_key.strip()
    if not clean_user:
        raise imp_pipeline.InputError("Last.fm username must not be empty")
    if not clean_key:
        raise imp_pipeline.InputError("Last.fm API key must not be empty")
    if not (
        math.isfinite(timeout_s)
        and timeout_s > 0
        and math.isfinite(sleep_s)
        and sleep_s >= 0
    ):
        raise imp_pipeline.InputError("timeout_s must be > 0 and sleep_s >= 0 (finite)")

    fetch_fn = _default_fetcher(client_version) if fetcher is None else fetcher
    sleep_fn = time.sleep if sleeper is None else sleeper
    page, saved_from, saved_to, resumed = _read_resume_state(state_file, clean_user)
    if resumed and date_from is not None and date_from != saved_from:
        raise imp_pipeline.InputError("cannot change --from while resuming checkpoint")
    if resumed and date_to is not None and saved_to is not None and date_to != saved_to:
        raise imp_pipeline.InputError("cannot change --to while resuming checkpoint")
    effective_date_from = saved_from if date_from is None else date_from
    effective_date_to = date_to if date_to is not None else saved_to
    if effective_date_to is None and state_file is not None:
        effective_date_to = int(time.time())
    _check_date_bounds(effective_date_from, effective_date_to, "Last.fm fetch")

    all_listens: list[imp_pipeline.Listen] = []
    skipped: dict[str, int] = {}
    while True:
        url = _build_page_url(
            clean_user, clean_key, page, effective_date_from, effective_date_to
        )
        raw = _fetch_page_with_retries(
            url=url,
            page=page,
            api_key=clean_key,
            timeout_s=timeout_s,
            sleep_s=sleep_s,
            fetch_fn=fetch_fn,
            sleep_fn=sleep_fn,
        )
        outcome, _, total_pages = parse_lastfm_page_bytes(
            raw, client_version=client_version
        )
        if outcome.errors:
            raise imp_pipeline.InputError(
                imp_pipeline.redact_secret(outcome.errors[0], clean_key)
            )
        if on_page is not None:
            on_page(outcome)
        all_listens.extend(outcome.listens)
        for reason, count in outcome.skipped.items():
            skipped[reason] = skipped.get(reason, 0) + count
        if page >= min(total_pages, MAX_PAGES) or (page > 1 and not outcome.listens):
            if state_file is not None:
                state_file.unlink(missing_ok=True)
            break
        page += 1
        if state_file is not None:
            assert effective_date_to is not None
            _write_checkpoint(
                state_file, clean_user, page, effective_date_from, effective_date_to
            )
        if sleep_s > 0:
            sleep_fn(sleep_s)
    return imp_pipeline.ParseOutcome(SOURCE_NAME, tuple(all_listens), skipped, ())
