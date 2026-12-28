"""Tests for `ls_tray_relay`: `now-playing`, `lyrics-offset`, and `lyrics-never-search`.

Verifies loopback HTTP calls, base64 artwork encoding, token header handling, and
failure/error paths using in-memory HTTP fakes and temporary directories.
"""

from __future__ import annotations

import base64
import http.server
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

_TRAY_DIR = Path(__file__).resolve().parents[1]
if str(_TRAY_DIR) not in sys.path:
    sys.path.insert(0, str(_TRAY_DIR))

import tray  # noqa: E402, F401 - bootstraps src/ and shared libraries
import atomic_write  # noqa: E402 - on sys.path via tray
import ls_tray_actions  # noqa: E402 - module under test
import ls_tray_relay  # noqa: E402 - module under test


class TestLsTrayRelay(unittest.TestCase):
    """Behavior tests for loopback relay PageApp actions."""

    def setUp(self) -> None:
        """Create isolated home and tray data directories."""
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = self.tmp / "home"
        self.data_dir = self.tmp / "tray-data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.home.mkdir(parents=True, exist_ok=True)

    def _write_req(self, payload: object) -> Path:
        """Write one JSON bridge request file and return its path."""
        req_file = self.tmp / "req.json"
        atomic_write.replace_text(req_file, json.dumps(payload))
        return req_file

    def _write_token(self, token: str = "test-token-123") -> Path:
        """Write a fake store/relay token under the temp home."""
        token_path = self.home / ".config" / "listensmith" / "token"
        token_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write.replace_text(token_path, f"{token}\n")
        return token_path

    def test_now_playing_all_branches(self) -> None:
        """Covers unreachable, non-200, malformed JSON, playing+lyrics+art, and sub-errors."""
        err = io.StringIO()

        def failing_http(
            method: str,
            url: str,
            headers: dict[str, str],
            body: bytes | None,
            timeout: float,
        ) -> ls_tray_actions.HttpReply:
            del method, url, headers, body, timeout
            raise OSError("connection refused")

        out = io.StringIO()
        self.assertEqual(
            ls_tray_actions.run_action(
                self._write_req({"action": "now-playing"}),
                home=self.home,
                data_dir=self.data_dir,
                out=out,
                err=err,
                http_fn=failing_http,
            ),
            0,
        )
        self.assertFalse(json.loads(out.getvalue())["relay_running"])

        out_500 = io.StringIO()
        ls_tray_actions.run_action(
            self._write_req({}),
            explicit_action="now-playing",
            home=self.home,
            data_dir=self.data_dir,
            out=out_500,
            err=err,
            http_fn=lambda m, u, h, b, t: ls_tray_actions.HttpReply(
                500, "text/plain", b""
            ),
        )
        self.assertFalse(json.loads(out_500.getvalue())["relay_running"])

        out_bad = io.StringIO()
        ls_tray_actions.run_action(
            self._write_req({}),
            explicit_action="now-playing",
            home=self.home,
            data_dir=self.data_dir,
            out=out_bad,
            err=err,
            http_fn=lambda m, u, h, b, t: ls_tray_actions.HttpReply(
                200, "application/json", b"{"
            ),
        )
        reply_bad = json.loads(out_bad.getvalue())
        self.assertTrue(reply_bad["relay_running"])
        self.assertIsNone(reply_bad["now"])

        art_bytes = b"\x89PNG\r\n\x1a\nfake"

        def playing_http(
            method: str,
            url: str,
            headers: dict[str, str],
            body: bytes | None,
            timeout: float,
        ) -> ls_tray_actions.HttpReply:
            del method, headers, body, timeout
            if url.endswith("/now"):
                return ls_tray_actions.HttpReply(
                    200,
                    "application/json",
                    json.dumps({"state": "playing", "key": "trk-1"}).encode(),
                )
            if url.endswith("/lyrics/trk-1"):
                return ls_tray_actions.HttpReply(
                    200,
                    "application/json",
                    json.dumps({"kind": "timed", "lines": []}).encode(),
                )
            if url.endswith("/art/trk-1"):
                return ls_tray_actions.HttpReply(200, "image/png", art_bytes)
            return ls_tray_actions.HttpReply(404, "application/json", b"{}")

        out2 = io.StringIO()
        ls_tray_actions.run_action(
            self._write_req({}),
            explicit_action="now-playing",
            home=self.home,
            data_dir=self.data_dir,
            out=out2,
            err=err,
            http_fn=playing_http,
        )
        reply2 = json.loads(out2.getvalue())
        expected_uri = (
            f"data:image/png;base64,{base64.b64encode(art_bytes).decode('ascii')}"
        )
        self.assertEqual(reply2["art_data_url"], expected_uri)
        self.assertEqual(reply2["lyrics"]["kind"], "timed")

        def sub_error_http(
            method: str,
            url: str,
            headers: dict[str, str],
            body: bytes | None,
            timeout: float,
        ) -> ls_tray_actions.HttpReply:
            del method, headers, body, timeout
            if url.endswith("/now"):
                return ls_tray_actions.HttpReply(
                    200, "application/json", json.dumps({"key": "k2"}).encode()
                )
            raise OSError("sub down")

        out3 = io.StringIO()
        ls_tray_actions.run_action(
            self._write_req({}),
            explicit_action="now-playing",
            home=self.home,
            data_dir=self.data_dir,
            out=out3,
            err=err,
            http_fn=sub_error_http,
        )
        reply3 = json.loads(out3.getvalue())
        self.assertIsNone(reply3["lyrics"])
        self.assertIsNone(reply3["art_data_url"])

        def sub_bad_http(
            method: str,
            url: str,
            headers: dict[str, str],
            body: bytes | None,
            timeout: float,
        ) -> ls_tray_actions.HttpReply:
            del method, headers, body, timeout
            if url.endswith("/now"):
                return ls_tray_actions.HttpReply(
                    200, "application/json", json.dumps({"key": "k3"}).encode()
                )
            if "/lyrics/" in url:
                return ls_tray_actions.HttpReply(200, "application/json", b"{bad")
            return ls_tray_actions.HttpReply(404, "image/png", b"")

        out4 = io.StringIO()
        ls_tray_actions.run_action(
            self._write_req({}),
            explicit_action="now-playing",
            home=self.home,
            data_dir=self.data_dir,
            out=out4,
            err=err,
            http_fn=sub_bad_http,
        )
        self.assertIsNone(json.loads(out4.getvalue())["lyrics"])
        self.assertIsNone(json.loads(out4.getvalue())["art_data_url"])

        def sub_lyr_404(
            method: str,
            url: str,
            headers: dict[str, str],
            body: bytes | None,
            timeout: float,
        ) -> ls_tray_actions.HttpReply:
            del method, headers, body, timeout
            if url.endswith("/now"):
                return ls_tray_actions.HttpReply(
                    200, "application/json", json.dumps({"key": "k4"}).encode()
                )
            return ls_tray_actions.HttpReply(404, "application/json", b"{}")

        out5 = io.StringIO()
        ls_tray_actions.run_action(
            self._write_req({}),
            explicit_action="now-playing",
            home=self.home,
            data_dir=self.data_dir,
            out=out5,
            err=err,
            http_fn=sub_lyr_404,
        )
        self.assertIsNone(json.loads(out5.getvalue())["lyrics"])

    def test_lyrics_offset_and_never_search_success_and_errors(self) -> None:
        """Covers earlier/later/reset, never-search, token missing/empty, HTTP 409, and OSError."""
        err = io.StringIO()
        self.assertEqual(
            ls_tray_actions.run_action(
                self._write_req({"key": "trk-1", "delta_ms": 250}),
                explicit_action="lyrics-offset",
                home=self.home,
                data_dir=self.data_dir,
                out=io.StringIO(),
                err=err,
            ),
            2,
        )
        self._write_token("   ")
        self.assertEqual(
            ls_tray_actions.run_action(
                self._write_req({"key": "trk-1", "delta_ms": 250}),
                explicit_action="lyrics-offset",
                home=self.home,
                data_dir=self.data_dir,
                out=io.StringIO(),
                err=err,
            ),
            2,
        )

        self._write_token("secret-abc")
        calls: list[tuple[str, str, dict[str, str], bytes | None]] = []

        def fake_http(
            method: str,
            url: str,
            headers: dict[str, str],
            body: bytes | None,
            timeout: float,
        ) -> ls_tray_actions.HttpReply:
            del timeout
            calls.append((method, url, dict(headers), body))
            return ls_tray_actions.HttpReply(200, "application/json", b'{"ok":true}')

        for req_body, expected_step in (
            ({"key": "trk-1", "delta_ms": 250}, "earlier"),
            ({"key": "trk-1", "delta_ms": -250}, "later"),
            ({"key": "trk-1", "reset": True}, "reset"),
        ):
            out = io.StringIO()
            code = ls_tray_actions.run_action(
                self._write_req(req_body),
                explicit_action="lyrics-offset",
                home=self.home,
                data_dir=self.data_dir,
                out=out,
                err=err,
                http_fn=fake_http,
            )
            self.assertEqual(code, 0)
            self.assertEqual(
                json.loads((calls[-1][3] or b"{}").decode("utf-8")),
                {"key": "trk-1", "step": expected_step},
            )
        self.assertEqual(calls[0][2]["Authorization"], "Token secret-abc")

        self.assertEqual(
            ls_tray_actions.run_action(
                self._write_req({"key": "trk-1", "delta_ms": 0}),
                explicit_action="lyrics-offset",
                home=self.home,
                data_dir=self.data_dir,
                out=io.StringIO(),
                err=err,
                http_fn=fake_http,
            ),
            2,
        )

        out_ns = io.StringIO()
        self.assertEqual(
            ls_tray_actions.run_action(
                self._write_req({"key": "trk-1"}),
                explicit_action="lyrics-never-search",
                home=self.home,
                data_dir=self.data_dir,
                out=out_ns,
                err=err,
                http_fn=fake_http,
            ),
            0,
        )
        self.assertTrue(json.loads(out_ns.getvalue())["ok"])

        out_409 = io.StringIO()
        ls_tray_actions.run_action(
            self._write_req({"key": "trk-1"}),
            explicit_action="lyrics-never-search",
            home=self.home,
            data_dir=self.data_dir,
            out=out_409,
            err=err,
            http_fn=lambda m, u, h, b, t: ls_tray_actions.HttpReply(
                409, "text/plain", b"conflict"
            ),
        )
        self.assertFalse(json.loads(out_409.getvalue())["ok"])

        def _err_http(
            m: str, u: str, h: dict[str, str], b: bytes | None, t: float
        ) -> ls_tray_actions.HttpReply:
            del m, u, h, b, t
            raise OSError("down")

        out_down = io.StringIO()
        ls_tray_actions.run_action(
            self._write_req({"key": "trk-1"}),
            explicit_action="lyrics-never-search",
            home=self.home,
            data_dir=self.data_dir,
            out=out_down,
            err=err,
            http_fn=_err_http,
        )
        self.assertFalse(json.loads(out_down.getvalue())["ok"])

    def test_default_http_no_redirect_no_proxy_and_loopback_only(self) -> None:
        """default_http rejects non-loopback, ignores HTTP_PROXY, and never follows 3xx."""
        with self.assertRaises(ls_tray_relay.RelayActionError):
            ls_tray_relay.default_http("GET", "http://example.com/now", {}, None, 2.0)
        with self.assertRaises(ls_tray_relay.RelayActionError):
            ls_tray_relay.default_http("GET", "https://127.0.0.1/now", {}, None, 2.0)

        class _Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                del format, args

            def do_GET(self) -> None:
                if self.path == "/redir":
                    self.send_response(302)
                    self.send_header("Location", "http://example.com/blocked")
                    self.send_header("Content-Type", "text/plain")
                    self.end_headers()
                    self.wfile.write(b"moved")
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"path": self.path}).encode("utf-8"))

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                payload = self.rfile.read(length)
                self.send_response(201)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                reply = {"hdr": self.headers.get("X-Test"), "body": payload.decode()}
                self.wfile.write(json.dumps(reply).encode("utf-8"))

        server = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            proxy_env = {
                "HTTP_PROXY": "http://127.0.0.1:1",
                "http_proxy": "http://127.0.0.1:1",
            }
            with mock.patch.dict(os.environ, proxy_env):
                ok = ls_tray_relay.default_http(
                    "GET", f"http://127.0.0.1:{port}/now?a=1", {}, None, 5.0
                )
                self.assertEqual(ok.status, 200)
                self.assertEqual(
                    json.loads(ok.body.decode("utf-8")), {"path": "/now?a=1"}
                )

                redir = ls_tray_relay.default_http(
                    "GET", f"http://127.0.0.1:{port}/redir", {}, None, 5.0
                )
                self.assertEqual(redir.status, 302)
                self.assertEqual(redir.body, b"moved")

                posted = ls_tray_relay.default_http(
                    "POST",
                    f"http://127.0.0.1:{port}/echo",
                    {"X-Test": "ok"},
                    b"hello",
                    5.0,
                )
                self.assertEqual(posted.status, 201)
                self.assertEqual(
                    json.loads(posted.body.decode("utf-8")),
                    {"hdr": "ok", "body": "hello"},
                )
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


if __name__ == "__main__":  # pragma: no cover - direct test invocation
    unittest.main()
