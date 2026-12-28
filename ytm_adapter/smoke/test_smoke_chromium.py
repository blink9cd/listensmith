"""Unit tests for the standalone Chromium Playwright smoke test helpers and flow."""

from __future__ import annotations

import io
import json
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:  # pragma: no branch - avoid duplicate path
    sys.path.insert(0, str(_HERE))

import smoke_chromium  # noqa: E402 - import follows the sys.path bootstrap above


def _base_info() -> dict[str, object]:
    return {
        "submission_client": "listensmith-ytm-chrome",
        "submission_client_version": "0.1.0",
        "media_player": "Chrome",
        "music_service": "music.youtube.com",
        "music_service_name": "YouTube Music",
        "ls_media_type": "music",
        "ls_play_id": "11111111-2222-4333-8444-555555555555",
        "origin_url": smoke_chromium.WATCH_URL,
        "ls_source": "catalog",
        "ls_catalog_provider": "youtube_music",
        "ls_catalog_id": smoke_chromium.VIDEO_ID,
        "duration": 15,
    }


def _make_playing_now(
    *,
    state: str = "playing",
    title: str = smoke_chromium.TRACK_TITLE,
    artist: str = smoke_chromium.TRACK_ARTIST,
) -> dict[str, object]:
    info = {
        **_base_info(),
        "ls_state": state,
        "ls_position_seconds": 3.0,
        "ls_measured_at": 1700000003.0,
    }
    meta = {
        "artist_name": artist,
        "track_name": title,
        "release_name": smoke_chromium.TRACK_ALBUM,
        "additional_info": info,
    }
    return {"listen_type": "playing_now", "payload": [{"track_metadata": meta}]}


def _make_single(
    *,
    title: str = smoke_chromium.TRACK_TITLE,
    artist: str = smoke_chromium.TRACK_ARTIST,
    duration_played: int = 3,
) -> dict[str, object]:
    info = {**_base_info(), "ls_piece": 1, "duration_played": duration_played}
    meta = {
        "artist_name": artist,
        "track_name": title,
        "release_name": smoke_chromium.TRACK_ALBUM,
        "additional_info": info,
    }
    return {
        "listen_type": "single",
        "payload": [{"listened_at": 1700000000, "track_metadata": meta}],
    }


def _http_request(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    data: bytes | None = None,
) -> tuple[int, dict[str, object]]:
    req = Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urlopen(req, timeout=5.0) as resp:
            return int(resp.status), json.loads(resp.read().decode("utf-8"))
    except HTTPError as err:
        try:
            return int(err.code), json.loads(err.read().decode("utf-8"))
        finally:
            err.close()


def _error_playwright_factory(exc: Exception) -> Any:
    def _factory() -> Any:
        class _FailChromium:
            def launch_persistent_context(self, **_: object) -> Any:
                raise exc

        class _FakePw:
            chromium = _FailChromium()

            def __enter__(self) -> _FakePw:
                return self

            def __exit__(self, *_: object) -> None:
                return

        return _FakePw()

    return _factory


class LoopbackStubServerTest(unittest.TestCase):
    """Exercise every GET/POST branch of the store and relay stub servers."""

    def test_store_and_relay_stub_endpoints(self) -> None:
        auth = {"Authorization": f"Token {smoke_chromium.STUB_TOKEN}"}
        with smoke_chromium.LoopbackStubServer(
            "store", smoke_chromium.STUB_TOKEN
        ) as srv:
            base = f"http://127.0.0.1:{srv.port}"
            self.assertEqual(
                _http_request(f"{base}/1/validate-token", headers=auth)[0], 200
            )
            self.assertEqual(
                _http_request(
                    f"{base}/1/validate-token", headers={"Authorization": "Token bad"}
                )[0],
                401,
            )
            self.assertEqual(_http_request(f"{base}/unknown")[0], 404)
            self.assertEqual(
                _http_request(f"{base}/unknown", method="POST", data=b"{}")[0], 404
            )
            self.assertEqual(
                _http_request(
                    f"{base}/1/submit-listens",
                    method="POST",
                    headers={"Authorization": "Token bad"},
                    data=b"{}",
                )[0],
                401,
            )
            self.assertEqual(
                _http_request(
                    f"{base}/1/submit-listens",
                    method="POST",
                    headers={**auth, "Content-Length": "bad"},
                    data=b"{}",
                )[0],
                400,
            )
            self.assertEqual(
                _http_request(
                    f"{base}/1/submit-listens",
                    method="POST",
                    headers={
                        **auth,
                        "Content-Length": str(
                            smoke_chromium.MAX_REQUEST_BODY_BYTES + 1
                        ),
                    },
                    data=b"{}",
                )[0],
                413,
            )
            self.assertEqual(
                _http_request(
                    f"{base}/1/submit-listens", method="POST", headers=auth, data=b"bad"
                )[0],
                400,
            )
            self.assertEqual(
                _http_request(
                    f"{base}/1/submit-listens", method="POST", headers=auth, data=b"[]"
                )[0],
                400,
            )
            payload = json.dumps(_make_single()).encode("utf-8")
            self.assertEqual(
                _http_request(
                    f"{base}/1/submit-listens",
                    method="POST",
                    headers=auth,
                    data=payload,
                )[0],
                200,
            )
            self.assertEqual(len(srv.state.snapshot_records()), 1)

        with smoke_chromium.LoopbackStubServer(
            "relay", smoke_chromium.STUB_TOKEN
        ) as relay:
            status, body = _http_request(f"http://127.0.0.1:{relay.port}/now")
            self.assertEqual(
                (status, body["state"], relay.state.now_calls), (200, "stopped", 1)
            )


class HelpersAndValidationTest(unittest.TestCase):
    """Cover fixture generation, polling, extension ID extraction, and verification."""

    def test_fixture_polling_and_extension_id(self) -> None:
        html = smoke_chromium.build_fixture_html()
        for token in (
            'id="movie_player"',
            'id="smoke-video"',
            smoke_chromium.VIDEO_ID,
            "__smokeToggleAd",
        ):
            self.assertIn(token, html)

        calls = 0

        def _pred() -> bool:
            nonlocal calls
            calls += 1
            return calls >= 2

        smoke_chromium.poll_until(
            _pred, timeout=1.0, interval=0.01, description="retry"
        )
        self.assertEqual(calls, 2)
        with self.assertRaises(smoke_chromium.SmokeFailure):
            smoke_chromium.poll_until(
                lambda: False, timeout=0.02, interval=0.01, description="never"
            )

        self.assertEqual(
            smoke_chromium.extract_extension_id(
                "chrome-extension://abcdefghijklmnop/worker.js"
            ),
            "abcdefghijklmnop",
        )
        with self.assertRaises(smoke_chromium.SmokeFailure):
            smoke_chromium.extract_extension_id("https://example.invalid/worker.js")

    def test_verify_captured_records_accepts_valid_and_rejects_defects(self) -> None:
        valid_relay = [
            _make_playing_now(state="playing"),
            _make_playing_now(state="playing"),
            _make_playing_now(state="stopped"),
        ]
        valid_store = [_make_single()]
        smoke_chromium.verify_captured_records(valid_relay, valid_store)

        bad_cases: list[tuple[list[dict[str, object]], list[dict[str, object]]]] = [
            ([{"listen_type": "bogus"}], valid_store),
            (
                [*valid_relay, _make_playing_now(title=smoke_chromium.AD_TITLE)],
                valid_store,
            ),
            (
                [
                    _make_playing_now(state="playing"),
                    _make_playing_now(state="stopped"),
                ],
                valid_store,
            ),
            (
                [
                    _make_playing_now(state="playing"),
                    _make_playing_now(state="playing"),
                ],
                valid_store,
            ),
            (valid_relay, []),
            (valid_relay, [_make_single(title="Other Track")]),
            (valid_relay, [_make_single(duration_played=1)]),
        ]
        for relay_recs, store_recs in bad_cases:
            with self.assertRaises(smoke_chromium.SmokeFailure):
                smoke_chromium.verify_captured_records(relay_recs, store_recs)

        self.assertEqual(smoke_chromium._record_track_metadata({}), {})
        self.assertEqual(smoke_chromium._record_track_metadata({"payload": [{}]}), {})
        self.assertIsNone(smoke_chromium._record_state({}))


class FakePlaywrightFlowTest(unittest.TestCase):
    """Exercise run_smoke and main() end-to-end against a fake Playwright seam."""

    def _build_fake_factory(
        self,
        *,
        preloaded_worker: bool = True,
        captured_launch: list[dict[str, object]] | None = None,
    ) -> Any:
        calls = captured_launch if captured_launch is not None else []

        def _factory() -> Any:
            ports = {"store": 0, "relay": 0}
            routes: list[Any] = []
            auth = {"Authorization": f"Token {smoke_chromium.STUB_TOKEN}"}

            class _FakeWorker:
                url = "chrome-extension://abcdefghijklmnop/worker.js"

            class _FakeRoute:
                def fulfill(self, **kwargs: object) -> None:
                    self.fulfilled = kwargs

            class _FakePage:
                def __init__(self) -> None:
                    self._url = ""
                    self._options_loaded = False

                def goto(self, url: str, **_: object) -> None:
                    self._url = url
                    if routes and url.startswith("https://music.youtube.com/"):
                        routes[0](_FakeRoute())

                def wait_for_selector(self, selector: str, **_: object) -> None:
                    if selector == '#options-form[data-loaded="true"]':
                        self._options_loaded = True

                def fill(self, selector: str, value: str, **_: object) -> None:
                    assert self._options_loaded
                    if selector == "#store-port":
                        ports["store"] = int(value)
                    elif selector == "#relay-port":
                        ports["relay"] = int(value)

                def click(self, selector: str, **_: object) -> None:
                    if selector == "#test-connection":
                        _http_request(
                            f"http://127.0.0.1:{ports['store']}/1/validate-token",
                            headers=auth,
                        )
                        _http_request(f"http://127.0.0.1:{ports['relay']}/now")

                def wait_for_function(self, *_: object, **__: object) -> None:
                    return

                def evaluate(self, expr: str) -> object:
                    if ".play()" in expr or "__smokeToggleAd(false)" in expr:
                        body = json.dumps(_make_playing_now(state="playing")).encode(
                            "utf-8"
                        )
                        _http_request(
                            f"http://127.0.0.1:{ports['relay']}/1/submit-listens",
                            method="POST",
                            headers=auth,
                            data=body,
                        )
                    elif "currentTime" in expr:
                        return 3.0
                    return None

                def close(self) -> None:
                    if self._url == smoke_chromium.WATCH_URL:
                        _http_request(
                            f"http://127.0.0.1:{ports['relay']}/1/submit-listens",
                            method="POST",
                            headers=auth,
                            data=json.dumps(_make_playing_now(state="stopped")).encode(
                                "utf-8"
                            ),
                        )
                        _http_request(
                            f"http://127.0.0.1:{ports['store']}/1/submit-listens",
                            method="POST",
                            headers=auth,
                            data=json.dumps(_make_single()).encode("utf-8"),
                        )

            class _FakeContext:
                def __init__(self) -> None:
                    self.service_workers = [_FakeWorker()] if preloaded_worker else []

                def wait_for_event(self, event: str, **_: object) -> _FakeWorker:
                    assert event == "serviceworker"
                    return _FakeWorker()

                def new_page(self) -> _FakePage:
                    return _FakePage()

                def route(self, pattern: str, handler: Any) -> None:
                    assert pattern == "https://music.youtube.com/**"
                    routes.append(handler)

                def close(self) -> None:
                    return

            class _FakeChromium:
                def launch_persistent_context(self, **kwargs: object) -> _FakeContext:
                    calls.append(dict(kwargs))
                    return _FakeContext()

            class _FakePlaywright:
                chromium = _FakeChromium()

                def __enter__(self) -> _FakePlaywright:
                    return self

                def __exit__(self, *_: object) -> None:
                    return

            return _FakePlaywright()

        return _factory

    def test_run_smoke_inputs_launch_errors_and_success(self) -> None:
        with TemporaryDirectory() as tmp:
            with self.assertRaises(smoke_chromium.PrerequisiteError):
                smoke_chromium.run_smoke(
                    Path(tmp), playwright_factory=self._build_fake_factory()
                )

        ext_dir = smoke_chromium.DEFAULT_EXTENSION_DIR
        with self.assertRaises(smoke_chromium.PrerequisiteError):
            smoke_chromium.run_smoke(
                ext_dir, timeout=0, playwright_factory=self._build_fake_factory()
            )

        resolved_ext = ext_dir.resolve()
        for preloaded in (True, False):
            launch_calls: list[dict[str, object]] = []
            relay_recs, store_recs = smoke_chromium.run_smoke(
                ext_dir,
                timeout=5.0,
                playwright_factory=self._build_fake_factory(
                    preloaded_worker=preloaded, captured_launch=launch_calls
                ),
            )
            self.assertEqual((len(relay_recs), len(store_recs)), (3, 1))
            self.assertEqual(len(launch_calls), 1)
            launch = launch_calls[0]
            self.assertEqual(launch["channel"], "chromium")
            self.assertIs(launch["headless"], True)
            self.assertEqual(launch["timeout"], 5000.0)
            self.assertEqual(
                launch["args"],
                [
                    f"--disable-extensions-except={resolved_ext}",
                    f"--load-extension={resolved_ext}",
                ],
            )

        with self.assertRaises(smoke_chromium.PrerequisiteError):
            smoke_chromium.run_smoke(
                ext_dir,
                timeout=5.0,
                playwright_factory=_error_playwright_factory(
                    RuntimeError("Executable doesn't exist")
                ),
            )
        with self.assertRaises(RuntimeError):
            smoke_chromium.run_smoke(
                ext_dir,
                timeout=5.0,
                playwright_factory=_error_playwright_factory(
                    RuntimeError("unexpected launch error")
                ),
            )

    def test_main_exit_codes_and_help(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf), self.assertRaises(SystemExit) as cm:
            smoke_chromium.main(["--help"])
        self.assertEqual(cm.exception.code, 0)
        self.assertIn("--extension", buf.getvalue())
        self.assertIn("--timeout", buf.getvalue())

        out = io.StringIO()
        with (
            mock.patch.object(
                smoke_chromium,
                "run_smoke",
                return_value=([_make_playing_now()], [_make_single()]),
            ),
            redirect_stdout(out),
        ):
            self.assertEqual(smoke_chromium.main([]), smoke_chromium.EXIT_OK)
        self.assertIn("PASS:", out.getvalue())

        for exc, expected in (
            (
                smoke_chromium.PrerequisiteError("missing"),
                smoke_chromium.EXIT_PREREQ_OR_USAGE,
            ),
            (smoke_chromium.SmokeFailure("bad"), smoke_chromium.EXIT_SMOKE_FAILED),
        ):
            err = io.StringIO()
            with (
                mock.patch.object(smoke_chromium, "run_smoke", side_effect=exc),
                redirect_stderr(err),
            ):
                self.assertEqual(smoke_chromium.main([]), expected)
            self.assertTrue(err.getvalue().strip())


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    sys.exit(0 if unittest.main(exit=False).result.wasSuccessful() else 1)
