#!/usr/bin/env python3
"""Standalone Chromium Playwright smoke test for ListenSmith YouTube Music Adapter.

Loads the unpacked MV3 extension in full Chromium, configures it via Options
against loopback stub store/relay servers, drives a routed local YouTube Music
fixture, and validates captured `playing_now` and `single` records.
"""

from __future__ import annotations

import argparse
import importlib
import json
import sys
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Final, Literal
from urllib.parse import urlparse

sys.path += [
    str(Path(__file__).resolve().parents[2] / lib)
    for lib in ("stdio_utf8", "help_formatter")
]

_HERE = Path(__file__).resolve().parent
_CONTRACT_DIR = _HERE.parent.parent / "contract"
if str(_CONTRACT_DIR) not in sys.path:  # pragma: no branch - avoid duplicate path
    sys.path.append(str(_CONTRACT_DIR))

import contract  # noqa: E402 - import follows the sys.path bootstrap above
import help_formatter  # noqa: E402 - import follows the sys.path bootstrap above
import stdio_utf8  # noqa: E402 - import follows the sys.path bootstrap above

DEFAULT_EXTENSION_DIR: Final = _HERE.parent / "extension"
DEFAULT_TIMEOUT_S, MAX_REQUEST_BODY_BYTES = 30.0, 1_048_576
MIN_PLAYBACK_S, POLL_INTERVAL_S, SERVER_JOIN_TIMEOUT_S = 2.6, 0.1, 5.0
STUB_TOKEN, VIDEO_ID = "0" * 64, "dQw4w9WgXcQ"
WATCH_URL: Final = f"https://music.youtube.com/watch?v={VIDEO_ID}"
TRACK_TITLE, TRACK_ARTIST, TRACK_ALBUM = (
    "Smoke Test Track",
    "Smoke Test Artist",
    "Smoke Test Album",
)
AD_TITLE, AD_ARTIST = "Sponsored Smoke Ad", "Ad Network"
EXIT_OK, EXIT_SMOKE_FAILED, EXIT_PREREQ_OR_USAGE = 0, 1, 2
PlaywrightFactory = Callable[[], Any]
EPILOG: Final = (
    "Prerequisites: Playwright and Chromium installed in the active Python environment "
    "(for example, `python -m playwright install chromium`). "
    "Exit codes: 0 smoke test passed, 1 extension or contract assertion failed, "
    "2 missing prerequisites or invalid arguments."
)


class SmokeFailure(RuntimeError):
    """An end-to-end smoke check assertion or timeout failed."""


class PrerequisiteError(RuntimeError):
    """A runtime prerequisite (Playwright, Chromium, or extension path) is missing."""


@dataclass
class StubServerState:
    """Thread-safe request recorder shared by a loopback stub HTTP server."""

    mode: Literal["store", "relay"]
    expected_token: str
    lock: threading.Lock = field(default_factory=threading.Lock)
    validate_calls: int = 0
    now_calls: int = 0
    records: list[dict[str, object]] = field(default_factory=list)

    def snapshot_records(self) -> list[dict[str, object]]:
        """Return a shallow copy of captured JSON submission payloads."""
        with self.lock:
            return list(self.records)


def _make_stub_handler(state: StubServerState) -> type[BaseHTTPRequestHandler]:
    """Build a request handler class bound to `state`."""

    class _StubHandler(BaseHTTPRequestHandler):
        def _send_json(self, status: int, body: dict[str, object]) -> None:
            encoded = json.dumps(body).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def _is_authorized(self) -> bool:
            return self.headers.get("Authorization") == f"Token {state.expected_token}"

        def do_GET(self) -> None:
            if state.mode == "store" and self.path == "/1/validate-token":
                with state.lock:
                    state.validate_calls += 1
                ok = self._is_authorized()
                return self._send_json(200 if ok else 401, {"valid": ok})
            if state.mode == "relay" and self.path == "/now":
                with state.lock:
                    state.now_calls += 1
                return self._send_json(200, {"state": "stopped"})
            return self._send_json(404, {"error": "not found"})

        def do_POST(self) -> None:
            if self.path != "/1/submit-listens":
                return self._send_json(404, {"error": "not found"})
            if not self._is_authorized():
                return self._send_json(401, {"error": "invalid token"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return self._send_json(400, {"error": "invalid Content-Length"})
            if length < 0 or length > MAX_REQUEST_BODY_BYTES:
                return self._send_json(413, {"error": "payload too large"})
            try:
                parsed: object = json.loads(self.rfile.read(length).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return self._send_json(400, {"error": "invalid JSON"})
            if not isinstance(parsed, dict):
                return self._send_json(400, {"error": "payload must be a JSON object"})
            with state.lock:
                state.records.append(parsed)
            return self._send_json(200, {"status": "ok"})

        def log_message(self, format: str, *args: object) -> None:
            return

    return _StubHandler


class LoopbackStubServer:
    """Context-managed loopback `ThreadingHTTPServer` for store or relay stubs."""

    def __init__(self, mode: Literal["store", "relay"], expected_token: str) -> None:
        """Bind a loopback HTTP server on an ephemeral port for `mode`."""
        self.state = StubServerState(mode=mode, expected_token=expected_token)
        self._server = ThreadingHTTPServer(
            ("127.0.0.1", 0), _make_stub_handler(self.state)
        )
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            kwargs={"poll_interval": 0.05},
            daemon=True,
        )

    @property
    def port(self) -> int:
        """Return the bound ephemeral loopback TCP port."""
        return int(self._server.server_address[1])

    def __enter__(self) -> LoopbackStubServer:
        """Start serving requests in a background thread."""
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        """Shut down the server and join its worker thread."""
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=SERVER_JOIN_TIMEOUT_S)


def build_fixture_html() -> str:
    """Return a self-contained YouTube Music fixture page with silent WAV playback."""
    ad_t, ad_a = json.dumps(AD_TITLE), json.dumps(AD_ARTIST)
    tr_t, tr_a, tr_al = (
        json.dumps(TRACK_TITLE),
        json.dumps(TRACK_ARTIST),
        json.dumps(TRACK_ALBUM),
    )
    wav_js = (
        "function wav(s,r){const n=s*r,b=new ArrayBuffer(44+n),v=new DataView(b),"
        "p=(o,t)=>{for(let i=0;i<t.length;i++)v.setUint8(o+i,t.charCodeAt(i))};"
        "p(0,'RIFF');v.setUint32(4,36+n,true);p(8,'WAVE');p(12,'fmt ');v.setUint32(16,16,true);"
        "v.setUint16(20,1,true);v.setUint16(22,1,true);v.setUint32(24,r,true);v.setUint32(28,r,true);"
        "v.setUint16(32,1,true);v.setUint16(34,8,true);p(36,'data');v.setUint32(40,n,true);"
        "new Uint8Array(b,44).fill(128);return new Blob([b],{type:'audio/wav'})}"
    )
    body_js = (
        "const pl=document.getElementById('movie_player'),vd=document.getElementById('smoke-video');"
        "vd.src=URL.createObjectURL(wav(15,8000));"
        "window.__smokeSetMetadata=(title,artist,album)=>{if('mediaSession'in navigator&&"
        "typeof MediaMetadata!=='undefined')navigator.mediaSession.metadata=new MediaMetadata({title,artist,album})};"
        "window.__smokeEmitSnapshot=()=>vd.dispatchEvent(new Event('playing'));"
        f"window.__smokeToggleAd=a=>{{pl.classList.toggle('ad-showing',Boolean(a));"
        f"if(a)window.__smokeSetMetadata({ad_t},{ad_a},'');else window.__smokeSetMetadata({tr_t},{tr_a},{tr_al});"
        "vd.dispatchEvent(new Event('playing'))};"
        f"window.__smokeSetMetadata({tr_t},{tr_a},{tr_al});"
    )
    return (
        f'<!doctype html><html lang="en"><head><meta charset="utf-8" />'
        f"<title>{TRACK_TITLE} - YouTube Music</title></head><body>"
        f'<div id="movie_player"><a class="ytp-title-link" href="/watch?v={VIDEO_ID}">'
        f'{TRACK_TITLE}</a><video id="smoke-video" muted playsinline></video></div>'
        f"<script>(() => {{{wav_js}{body_js}}})();</script></body></html>"
    )


def poll_until(
    predicate: Callable[[], bool],
    *,
    timeout: float,
    description: str,
    interval: float = POLL_INTERVAL_S,
) -> None:
    """Poll `predicate` until it returns True or `timeout` seconds elapse."""
    deadline = time.monotonic() + timeout
    while True:
        if predicate():
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise SmokeFailure(
                f"Timed out after {timeout:.1f}s waiting for {description}"
            )
        time.sleep(min(interval, remaining))


def extract_extension_id(worker_url: str) -> str:
    """Extract the extension ID from a chrome-extension:// worker URL."""
    parsed = urlparse(worker_url)
    if parsed.scheme != "chrome-extension" or not parsed.netloc:
        raise SmokeFailure(f"Unexpected service worker URL: {worker_url!r}")
    return parsed.netloc


def _record_track_metadata(record: dict[str, object]) -> dict[str, object]:
    """Return the first payload item's `track_metadata` dict, or an empty dict."""
    payload = record.get("payload")
    if isinstance(payload, list) and payload and isinstance(payload[0], dict):
        meta = payload[0].get("track_metadata")
        if isinstance(meta, dict):
            return meta
    return {}


def _record_state(record: dict[str, object]) -> str | None:
    """Return `additional_info.ls_state` for a `playing_now` record, if present."""
    info = _record_track_metadata(record).get("additional_info")
    if isinstance(info, dict) and isinstance(info.get("ls_state"), str):
        return info["ls_state"]
    return None


def _count_playing_states(records: Sequence[dict[str, object]], state: str) -> int:
    """Count `playing_now` records matching `state`."""
    return sum(
        1
        for rec in records
        if rec.get("listen_type") == "playing_now" and _record_state(rec) == state
    )


def verify_captured_records(
    relay_records: Sequence[dict[str, object]],
    store_records: Sequence[dict[str, object]],
) -> None:
    """Validate all captured relay and store payloads against the ListenSmith contract."""
    registry = contract.load_registry()
    for label, group in (("relay", relay_records), ("store", store_records)):
        for idx, rec in enumerate(group):
            findings = contract.validate_record(rec, registry=registry)
            if findings:
                msg = "; ".join(f"{f.path}: {f.message}" for f in findings)
                raise SmokeFailure(f"{label} record #{idx} failed contract: {msg}")
            meta = _record_track_metadata(rec)
            if (
                meta.get("track_name") == AD_TITLE
                or meta.get("artist_name") == AD_ARTIST
            ):
                raise SmokeFailure(f"{label} record #{idx} leaked ad metadata")

    if _count_playing_states(relay_records, "playing") < 2:
        raise SmokeFailure("Expected at least 2 playing_now (playing) updates")
    if _count_playing_states(relay_records, "stopped") < 1:
        raise SmokeFailure("Expected at least 1 playing_now (stopped) update")
    singles = [rec for rec in store_records if rec.get("listen_type") == "single"]
    if not singles:
        raise SmokeFailure("Expected at least 1 single listen delivered to store")
    meta = _record_track_metadata(singles[0])
    info = meta.get("additional_info")
    expected = (TRACK_TITLE, TRACK_ARTIST, TRACK_ALBUM)
    actual = (meta.get("track_name"), meta.get("artist_name"), meta.get("release_name"))
    if (
        actual != expected
        or not isinstance(info, dict)
        or info.get("ls_catalog_id") != VIDEO_ID
    ):
        raise SmokeFailure(f"Unexpected single listen metadata: {meta!r}")
    dur = info.get("duration_played")
    if not isinstance(dur, int) or dur < 2:
        raise SmokeFailure(f"Unexpected duration_played in single listen: {dur!r}")


def _load_sync_playwright() -> PlaywrightFactory:  # pragma: no cover - optional dep
    """Import and return `playwright.sync_api.sync_playwright`."""
    try:
        module = importlib.import_module("playwright.sync_api")
    except ModuleNotFoundError as exc:
        raise PrerequisiteError(
            "Playwright is not installed. Run `python -m playwright install chromium` first."
        ) from exc
    return module.sync_playwright  # type: ignore[no-any-return]


def _configure_extension(
    context: Any, ext_id: str, store_port: int, relay_port: int, t_ms: float
) -> None:
    """Fill the extension Options page, save settings, and verify Test connection."""
    page = context.new_page()
    try:
        page.goto(
            f"chrome-extension://{ext_id}/options.html",
            wait_until="domcontentloaded",
            timeout=t_ms,
        )
        page.wait_for_selector('#options-form[data-loaded="true"]', timeout=t_ms)
        page.fill("#token", STUB_TOKEN, timeout=t_ms)
        page.fill("#store-port", str(store_port), timeout=t_ms)
        page.fill("#relay-port", str(relay_port), timeout=t_ms)
        page.click("#save", timeout=t_ms)
        page.wait_for_function(
            "() => (document.getElementById('status')?.textContent || '').includes('Settings saved.')",
            timeout=t_ms,
        )
        page.click("#test-connection", timeout=t_ms)
        page.wait_for_function(
            "() => { const t = document.getElementById('test-result')?.textContent || '';"
            " return t.includes('Store: OK (token valid)') && t.includes('Relay: OK'); }",
            timeout=t_ms,
        )
    finally:
        page.close()


def _drive_playback_flow(
    context: Any,
    relay: LoopbackStubServer,
    store: LoopbackStubServer,
    fixture_html: str,
    timeout: float,
) -> None:
    """Open the routed YouTube Music fixture, play > 2.5s, toggle ad, and close tab."""
    t_ms = timeout * 1000.0
    context.route(
        "https://music.youtube.com/**",
        lambda r: r.fulfill(
            status=200, content_type="text/html; charset=utf-8", body=fixture_html
        ),
    )
    page = context.new_page()
    page.goto(WATCH_URL, wait_until="domcontentloaded", timeout=t_ms)
    page.wait_for_function(
        "() => Boolean(document.getElementById('smoke-video')?.readyState >= 3)",
        timeout=t_ms,
    )
    page.evaluate("() => document.getElementById('smoke-video').play()")

    def _has_state(state: str, count: int) -> bool:
        return _count_playing_states(relay.state.snapshot_records(), state) >= count

    poll_until(lambda: _has_state("playing", 1), timeout=timeout, description="playing")
    poll_until(
        lambda: (
            float(
                page.evaluate(
                    "() => document.getElementById('smoke-video').currentTime"
                )
            )
            >= MIN_PLAYBACK_S
        ),
        timeout=timeout,
        description=f"currentTime >= {MIN_PLAYBACK_S}s",
    )
    page.evaluate("() => window.__smokeEmitSnapshot()")
    page.evaluate("() => window.__smokeToggleAd(true)")
    page.evaluate("() => window.__smokeToggleAd(false)")
    poll_until(
        lambda: _has_state("playing", 2), timeout=timeout, description="ad resume"
    )
    page.close()
    poll_until(
        lambda: _has_state("stopped", 1) and len(store.state.snapshot_records()) >= 1,
        timeout=timeout,
        description="stopped playing_now and single listen",
    )


def run_smoke(
    extension_dir: Path,
    *,
    timeout: float = DEFAULT_TIMEOUT_S,
    playwright_factory: PlaywrightFactory | None = None,
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """Run the end-to-end Chromium extension smoke test and return captured records."""
    ext = extension_dir.resolve()
    if not (ext / "manifest.json").is_file():
        raise PrerequisiteError(f"Extension directory is missing manifest.json: {ext}")
    if timeout <= 0:
        raise PrerequisiteError(f"--timeout must be positive, got {timeout}")
    factory, t_ms = playwright_factory or _load_sync_playwright(), timeout * 1000.0
    ext_args = [f"--disable-extensions-except={ext}", f"--load-extension={ext}"]
    with (
        LoopbackStubServer("store", STUB_TOKEN) as store,
        LoopbackStubServer("relay", STUB_TOKEN) as relay,
        TemporaryDirectory(prefix="ytm-smoke-") as profile_dir,
        factory() as pw,
    ):
        try:
            ctx = pw.chromium.launch_persistent_context(
                user_data_dir=profile_dir,
                channel="chromium",
                headless=True,
                args=ext_args,
                timeout=t_ms,
            )
        except Exception as exc:
            if "Executable doesn't exist" in str(exc):
                raise PrerequisiteError(
                    "Chromium binary is not installed; run `python -m playwright install chromium`."
                ) from exc
            raise
        try:
            workers = ctx.service_workers
            worker = (
                workers[0]
                if workers
                else ctx.wait_for_event("serviceworker", timeout=t_ms)
            )
            _configure_extension(
                ctx, extract_extension_id(str(worker.url)), store.port, relay.port, t_ms
            )
            _drive_playback_flow(ctx, relay, store, build_fixture_html(), timeout)
        finally:
            ctx.close()
        relay_recs, store_recs = (
            relay.state.snapshot_records(),
            store.state.snapshot_records(),
        )
    verify_captured_records(relay_recs, store_recs)
    return relay_recs, store_recs


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser using named options and auto-derived defaults."""
    parser = stdio_utf8.EscapingArgumentParser(
        description="Run the standalone Chromium Playwright smoke test for ListenSmith YouTube Music.",
        epilog=EPILOG,
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    parser.add_argument(
        "--extension",
        type=Path,
        default=DEFAULT_EXTENSION_DIR,
        help="path to the unpacked MV3 extension directory",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_S,
        help="timeout in seconds for Playwright actions and stub polling",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Parse arguments, execute the Chromium smoke test, and report the verdict."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    args = build_parser().parse_args(argv)
    try:
        relay_recs, store_recs = run_smoke(args.extension, timeout=args.timeout)
    except PrerequisiteError as exc:
        print(f"prerequisite error: {exc}", file=sys.stderr)
        return EXIT_PREREQ_OR_USAGE
    except SmokeFailure as exc:
        print(f"smoke failed: {exc}", file=sys.stderr)
        return EXIT_SMOKE_FAILED
    print(
        f"PASS: verified {len(relay_recs)} relay and {len(store_recs)} store record(s)."
    )
    return EXIT_OK


if __name__ == "__main__":  # pragma: no cover - CLI entry point; main() is tested
    sys.exit(main())
