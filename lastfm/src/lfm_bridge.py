"""Optional outbound scrobbler bridge for Last.fm and ListenBrainz.

Reads counted plays from `listens.sqlite3` via `ins_read.load_plays`, tracks per-target
progress and failed-batch retry queues in an atomically written state file, and posts
batches with explicit timeouts, escalating backoff, and secret redaction.

Entry point assumptions: imported only, with `lastfm/src` on
`sys.path`. No real network calls occur when callers supply a fake `sender`.
"""

from __future__ import annotations

import dataclasses
import hashlib
import http.client
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import lfm_libs  # noqa: F401 - bootstraps store, insights, and shared utilities
import atomic_write
import ins_read
import lfm_http

LASTFM_ENDPOINT: Final = "https://ws.audioscrobbler.com/2.0/"
LISTENBRAINZ_ENDPOINT: Final = "https://api.listenbrainz.org/1/submit-listens"
LASTFM_BATCH_SIZE: Final = 50
LB_BATCH_SIZE: Final = 100
DEFAULT_TIMEOUT_S: Final = 15.0
DEFAULT_MAX_RETRIES: Final = 3
DEFAULT_SLEEP_S: Final = 0.25
MAX_SENT_KEYS: Final = 5000
MAX_RESPONSE_BYTES: Final = lfm_http.MAX_RESPONSE_BYTES

_STATE_MAX_BYTES: Final = 8 * 1024 * 1024
_STATE_MODE: Final = 0o600
_EXCLUDED_SIG_KEYS: Final = frozenset({"format", "callback"})
_ERROR_BODY_LIMIT: Final = 200
_TARGET_LASTFM: Final = "lastfm"
_TARGET_LISTENBRAINZ: Final = "listenbrainz"

Sender = Callable[[str, bytes, Mapping[str, str], float], tuple[int, bytes]]
Sleeper = Callable[[float], None]
RequestBuilder = Callable[
    [Sequence[ins_read.PlayRecord]], tuple[str, bytes, dict[str, str]]
]


@dataclass(frozen=True)
class LastfmCredentials:
    """API credentials and user session key for Last.fm `track.scrobble`."""

    api_key: str
    api_secret: str
    session_key: str


@dataclass(frozen=True)
class ListenBrainzCredentials:
    """User token and endpoint URL for ListenBrainz `submit-listens`."""

    token: str
    endpoint: str = LISTENBRAINZ_ENDPOINT

    def __post_init__(self) -> None:
        """Validate that the ListenBrainz endpoint uses HTTPS."""
        if not self.endpoint.startswith("https://"):
            raise ValueError("ListenBrainz endpoint must use https://")


@dataclass(frozen=True)
class BridgeTargetResult:
    """Outcome summary for one outbound scrobble target."""

    target: str
    pending: int
    sent: int
    queued_retry: int
    errors: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-serializable dictionary representation."""
        return {**dataclasses.asdict(self), "errors": list(self.errors)}


@dataclass(frozen=True)
class BridgeResult:
    """Combined outcome of a `sync_bridge` run across configured targets."""

    dry_run: bool
    targets: tuple[BridgeTargetResult, ...]

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-serializable dictionary representation."""
        return {"dry_run": self.dry_run, "targets": [t.to_dict() for t in self.targets]}


@dataclass
class _TargetState:
    """Mutable per-target sync cursor and bounded key sets."""

    last_listened_at: int
    sent_keys: list[str]
    retry_keys: list[str]


def _play_key(play: ins_read.PlayRecord) -> str:
    """Return the stable deduplication key `<client>:<play_id>` for `play`."""
    return f"{play.submission_client}:{play.play_id}"


def sign_lastfm_params(params: Mapping[str, str], api_secret: str) -> str:
    """Compute the Last.fm API MD5 signature over sorted `params` plus `api_secret`."""
    pieces = [f"{k}{params[k]}" for k in sorted(params) if k not in _EXCLUDED_SIG_KEYS]
    raw = "".join([*pieces, api_secret]).encode("utf-8")
    return hashlib.md5(raw, usedforsecurity=False).hexdigest()


def build_lastfm_scrobble_params(
    plays: Sequence[ins_read.PlayRecord], creds: LastfmCredentials
) -> dict[str, str]:
    """Build signed form parameters for one Last.fm `track.scrobble` batch."""
    params: dict[str, str] = {
        "method": "track.scrobble",
        "api_key": creds.api_key,
        "sk": creds.session_key,
    }
    for idx, play in enumerate(plays):
        params[f"artist[{idx}]"] = play.artist
        params[f"track[{idx}]"] = play.track
        params[f"timestamp[{idx}]"] = str(play.listened_at)
        if play.album:
            params[f"album[{idx}]"] = play.album
    params["api_sig"] = sign_lastfm_params(params, creds.api_secret)
    params["format"] = "json"
    return params


def build_listenbrainz_payload(
    plays: Sequence[ins_read.PlayRecord],
) -> dict[str, object]:
    """Build a ListenBrainz `import` listen submission payload."""
    items: list[dict[str, object]] = []
    for play in plays:
        meta: dict[str, object] = {"artist_name": play.artist, "track_name": play.track}
        if play.album:
            meta["release_name"] = play.album
        items.append({"listened_at": play.listened_at, "track_metadata": meta})
    return {"listen_type": "import", "payload": items}


def _default_sender(
    url: str, body: bytes, headers: Mapping[str, str], timeout_s: float
) -> tuple[int, bytes]:  # pragma: no cover - live network seam replaced in tests
    """POST `body` to `url` with an explicit `timeout_s` and 16 MiB response cap."""
    req = urllib.request.Request(url, data=body, headers=dict(headers), method="POST")
    try:
        with lfm_http.build_no_redirect_opener().open(req, timeout=timeout_s) as resp:
            return int(resp.status), resp.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        with exc:
            return int(exc.code), exc.read(MAX_RESPONSE_BYTES + 1)


def _collect_secrets(
    lastfm_creds: LastfmCredentials | None,
    lb_creds: ListenBrainzCredentials | None,
) -> tuple[str, ...]:
    """Collect all non-empty credential strings for error redaction."""
    raw: list[str] = []
    if lastfm_creds is not None:
        raw += [lastfm_creds.api_key, lastfm_creds.api_secret, lastfm_creds.session_key]
    if lb_creds is not None:
        raw.append(lb_creds.token)
    return tuple(v for v in raw if v)


def _load_state(state_path: Path) -> dict[str, _TargetState]:
    """Read per-target bridge state safely, returning empty state when absent."""
    try:
        raw_bytes = atomic_write.read_bytes_nofollow(
            state_path, max_bytes=_STATE_MAX_BYTES
        ).data
    except FileNotFoundError:
        return {}
    fname = state_path.name
    try:
        parsed = json.loads(
            raw_bytes.decode("utf-8"), parse_constant=lfm_http.reject_constant
        )
    except lfm_http.JSON_DECODE_ERRORS as exc:
        raise ValueError(f"invalid bridge state JSON: {fname}") from exc
    if not isinstance(parsed, dict) or not isinstance(parsed.get("targets"), dict):
        raise ValueError(f"invalid bridge state structure: {fname}")
    result: dict[str, _TargetState] = {}
    for name, entry in parsed["targets"].items():
        if not isinstance(name, str) or not isinstance(entry, dict):
            raise ValueError(f"invalid bridge state structure: {fname}")
        last_ts = entry.get("last_listened_at", 0)
        if isinstance(last_ts, bool) or not isinstance(last_ts, int):
            raise ValueError(f"invalid bridge state field 'last_listened_at': {fname}")
        sent = lfm_http.parse_str_list(entry.get("sent_keys", []), "sent_keys", fname)
        retry = lfm_http.parse_str_list(
            entry.get("retry_keys", []), "retry_keys", fname
        )
        result[name] = _TargetState(last_ts, sent, retry)
    return result


def _save_state(state_path: Path, state: Mapping[str, _TargetState]) -> None:
    """Persist per-target bridge state atomically with `0o600` permissions."""
    state_path.parent.mkdir(parents=True, exist_ok=True)
    serialized = {"targets": {n: dataclasses.asdict(e) for n, e in state.items()}}
    text = json.dumps(serialized, indent=2, sort_keys=True) + "\n"
    atomic_write.replace_text(state_path, text, mode=_STATE_MODE)


def _pending_plays(
    plays: Sequence[ins_read.PlayRecord],
    state: _TargetState,
    since: int | None,
) -> list[ins_read.PlayRecord]:
    """Select unsent plays that are queued for retry or at/after `last_listened_at`."""
    sent_set, retry_set = set(state.sent_keys), set(state.retry_keys)
    pending: list[ins_read.PlayRecord] = []
    for play in plays:
        if since is not None and play.listened_at < since:
            continue
        key = _play_key(play)
        if key in sent_set:
            continue
        if key in retry_set or play.listened_at >= state.last_listened_at:
            pending.append(play)
    return pending


def _check_response(
    target: str, status: int, body: bytes, secrets: Sequence[str], batch_size: int
) -> tuple[str | None, int | None]:
    """Return `(error, partial_accepted)` for an HTTP/API response."""
    if status < 200 or status >= 300:
        decoded = body.decode("utf-8", errors="replace")
        snippet = lfm_http.redact_secrets(decoded, secrets)[:_ERROR_BODY_LIMIT]
        return f"HTTP {status}: {snippet}", None
    parsed = lfm_http.decode_json_object(body)
    if parsed is None:
        label = "Last.fm" if target == _TARGET_LASTFM else "ListenBrainz"
        return f"{label} returned invalid or non-object JSON", None
    if target == _TARGET_LASTFM:
        if "error" in parsed:
            return f"Last.fm error {parsed['error']}: {parsed.get('message', '')}", None
        scrobbles = parsed.get("scrobbles")
        if not isinstance(scrobbles, dict):
            return "Last.fm response missing 'scrobbles' object", None
        attr = scrobbles.get("@attr")
        if isinstance(attr, dict):
            ignored = lfm_http.as_nonneg_int(attr.get("ignored"), batch_size)
            if ignored > 0:
                accepted = lfm_http.as_nonneg_int(
                    attr.get("accepted"), max(0, batch_size - ignored)
                )
                msg = f"Last.fm ignored {ignored} scrobble(s) ({accepted} accepted)"
                return msg, accepted
            if "accepted" in attr:
                accepted = lfm_http.as_nonneg_int(attr.get("accepted"), batch_size)
                if accepted < batch_size:
                    return (
                        f"Last.fm accepted {accepted} of {batch_size} "
                        "scrobble(s) (0 ignored)",
                        accepted,
                    )
    return None, None


def _send_with_retry(
    target: str,
    url: str,
    body: bytes,
    headers: Mapping[str, str],
    *,
    batch_size: int,
    timeout_s: float,
    max_retries: int,
    sleep_s: float,
    sender: Sender,
    sleeper: Sleeper,
    secrets: Sequence[str],
) -> tuple[str | None, int | None]:
    """Send one batch with escalating backoff; return `(redacted_error, partial_accepted)`."""
    last_error = ""
    for attempt in range(max_retries):
        try:
            status, resp_body = sender(url, body, headers, timeout_s)
        except (OSError, http.client.HTTPException) as exc:
            last_error = str(exc)
        else:
            if len(resp_body) > MAX_RESPONSE_BYTES:
                return f"response exceeds {MAX_RESPONSE_BYTES} bytes", None
            err, accepted = _check_response(
                target, status, resp_body, secrets, batch_size
            )
            if err is None:
                return None, None
            if accepted is not None:
                return lfm_http.redact_secrets(err, secrets), accepted
            last_error = err
            if 300 <= status < 500 and status != 429:
                break
        if attempt + 1 < max_retries and sleep_s > 0:
            sleeper(sleep_s * (2**attempt))
    return lfm_http.redact_secrets(last_error, secrets), None


def _record_batch_success(
    state: _TargetState, batch: Sequence[ins_read.PlayRecord]
) -> None:
    """Update `state` after `batch` is accepted by the remote service."""
    batch_keys = [_play_key(play) for play in batch]
    batch_key_set = set(batch_keys)
    state.retry_keys = [key for key in state.retry_keys if key not in batch_key_set]
    state.sent_keys.extend(batch_keys)
    if len(state.sent_keys) > MAX_SENT_KEYS:
        state.sent_keys = state.sent_keys[-MAX_SENT_KEYS:]
    state.last_listened_at = max(
        [state.last_listened_at, *(p.listened_at for p in batch)]
    )


def _record_batch_failure(
    state: _TargetState, batch: Sequence[ins_read.PlayRecord]
) -> None:
    """Queue failed `batch` play keys for retry without duplicating entries."""
    existing = set(state.retry_keys)
    for play in batch:
        key = _play_key(play)
        if key not in existing:
            state.retry_keys.append(key)
            existing.add(key)


def _sync_target(
    target: str,
    plays: Sequence[ins_read.PlayRecord],
    state: _TargetState,
    *,
    batch_size: int,
    build_request: RequestBuilder,
    dry_run: bool,
    since: int | None,
    timeout_s: float,
    max_retries: int,
    sleep_s: float,
    sender: Sender,
    sleeper: Sleeper,
    secrets: Sequence[str],
    save_state: Callable[[], None],
) -> BridgeTargetResult:
    """Sync pending plays for one target, persisting state after each batch."""
    pending = _pending_plays(plays, state, since)
    if dry_run:
        return BridgeTargetResult(target, len(pending), 0, 0, ())
    sent = queued_retry = 0
    errors: list[str] = []
    for offset in range(0, len(pending), batch_size):
        batch = pending[offset : offset + batch_size]
        url, body, headers = build_request(batch)
        err, accepted = _send_with_retry(
            target,
            url,
            body,
            headers,
            batch_size=len(batch),
            timeout_s=timeout_s,
            max_retries=max_retries,
            sleep_s=sleep_s,
            sender=sender,
            sleeper=sleeper,
            secrets=secrets,
        )
        if err is None:
            sent += len(batch)
            _record_batch_success(state, batch)
        elif accepted is not None:
            sent += accepted
            errors.append(err)
            _record_batch_success(state, batch)
        else:
            queued_retry += len(batch)
            errors.append(err)
            _record_batch_failure(state, batch)
        save_state()
    return BridgeTargetResult(target, len(pending), sent, queued_retry, tuple(errors))


def _lastfm_request_builder(creds: LastfmCredentials) -> RequestBuilder:
    """Return a request builder for Last.fm `track.scrobble` batches."""

    def _build(
        batch: Sequence[ins_read.PlayRecord],
    ) -> tuple[str, bytes, dict[str, str]]:
        params = build_lastfm_scrobble_params(batch, creds)
        body = urllib.parse.urlencode(params).encode("utf-8")
        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        }
        return LASTFM_ENDPOINT, body, headers

    return _build


def _lb_request_builder(creds: ListenBrainzCredentials) -> RequestBuilder:
    """Return a request builder for ListenBrainz `submit-listens` batches."""

    def _build(
        batch: Sequence[ins_read.PlayRecord],
    ) -> tuple[str, bytes, dict[str, str]]:
        body = json.dumps(build_listenbrainz_payload(batch)).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Token {creds.token}",
        }
        return creds.endpoint, body, headers

    return _build


def sync_bridge(
    db_path: Path,
    state_path: Path,
    *,
    lastfm_creds: LastfmCredentials | None = None,
    lb_creds: ListenBrainzCredentials | None = None,
    dry_run: bool = False,
    since: int | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    sleep_s: float = DEFAULT_SLEEP_S,
    max_retries: int = DEFAULT_MAX_RETRIES,
    sender: Sender | None = None,
    sleeper: Sleeper | None = None,
) -> BridgeResult:
    """Scrobble unsent counted plays from `db_path` to Last.fm and/or ListenBrainz."""
    if lastfm_creds is None and lb_creds is None:
        raise ValueError("at least one of lastfm_creds or lb_creds must be supplied")
    if max_retries < 1:
        raise ValueError(f"max_retries must be >= 1, got {max_retries}")
    lfm_http.validate_timeouts(timeout_s, sleep_s)

    counted_plays = tuple(play for play in ins_read.load_plays(db_path) if play.counted)
    state = _load_state(state_path)
    sender_fn = _default_sender if sender is None else sender
    sleeper_fn = time.sleep if sleeper is None else sleeper
    secrets = _collect_secrets(lastfm_creds, lb_creds)

    targets: list[tuple[str, int, RequestBuilder]] = []
    if lastfm_creds is not None:
        targets.append(
            (_TARGET_LASTFM, LASTFM_BATCH_SIZE, _lastfm_request_builder(lastfm_creds))
        )
    if lb_creds is not None:
        targets.append(
            (_TARGET_LISTENBRAINZ, LB_BATCH_SIZE, _lb_request_builder(lb_creds))
        )

    results: list[BridgeTargetResult] = []
    for name, batch_size, builder in targets:
        target_state = state.setdefault(name, _TargetState(0, [], []))
        results.append(
            _sync_target(
                name,
                counted_plays,
                target_state,
                batch_size=batch_size,
                build_request=builder,
                dry_run=dry_run,
                since=since,
                timeout_s=timeout_s,
                max_retries=max_retries,
                sleep_s=sleep_s,
                sender=sender_fn,
                sleeper=sleeper_fn,
                secrets=secrets,
                save_state=lambda: _save_state(state_path, state),
            )
        )

    if not dry_run:
        _save_state(state_path, state)

    return BridgeResult(dry_run=dry_run, targets=tuple(results))
