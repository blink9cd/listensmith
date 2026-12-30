"""Tests for rl_client and the live `GET /now` loopback HTTP endpoint."""

from __future__ import annotations

import http.client
import socket
import sys
import tempfile
import threading
import unittest
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import relay  # noqa: E402, F401 - puts relay/src and siblings on sys.path
import _rl_server_fixtures as fx  # noqa: E402
import atomic_write  # noqa: E402
import contract  # noqa: E402
import rl_client  # noqa: E402
import rl_config  # noqa: E402
import rl_control  # noqa: E402
import rl_routes  # noqa: E402
import store_config  # noqa: E402
import store_token  # noqa: E402


def _write_relay_toml(home: Path, port: int) -> None:
    """Write a minimal valid relay.toml under `home` targeting `port`."""
    cfg_dir = store_config.config_dir(home)
    cfg_dir.mkdir(parents=True, exist_ok=True)
    music = home / "Music"
    music.mkdir(exist_ok=True)
    atomic_write.replace_text(
        cfg_dir / rl_config.CONFIG_NAME,
        f'port = {port}\nroots = ["{music.as_posix()}"]\nlocal_name = "invented.local"\n',
    )


def _install_token(home: Path, uid: int) -> str:
    """Create a valid 64-hex owner-only token file under `home` and return it."""
    token, _ = store_token.ensure_token(store_token.token_path(home), uid=uid)
    return token


def _unused_port() -> int:
    """Return an ephemeral loopback port that is currently closed."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class _StubServer:
    """Minimal loopback HTTP server returning controlled raw responses."""

    def __init__(self, status: int, body: bytes) -> None:
        self.status = status
        self.body = body

        outer = self

        class _Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler dispatch
                self.send_response(outer.status)
                self.send_header("Content-Length", str(len(outer.body)))
                self.end_headers()
                self.wfile.write(outer.body)

            def log_message(
                self,
                format: str,
                *args: object,  # noqa: A002 - base class signature
            ) -> None:
                return

        self.httpd = HTTPServer(("127.0.0.1", 0), _Handler)
        self.port = int(self.httpd.server_address[1])
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self) -> _StubServer:
        self.thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2.0)


class RelayClientUnitTest(unittest.TestCase):
    def test_relay_port_uses_config_default_and_validates_range(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            self.assertEqual(
                rl_client.relay_port(home), contract.load_defaults().relay_port
            )
            _write_relay_toml(home, 8421)
            self.assertEqual(rl_client.relay_port(home), 8421)
            self.assertEqual(rl_client.loopback_url(8421), "http://127.0.0.1:8421/")

            _write_relay_toml(home, 70000)
            with self.assertRaises(rl_config.RelayConfigError):
                rl_client.relay_port(home)

    def test_api_response_ok_and_error_message_fallback(self) -> None:
        ok = rl_client.ApiResponse(status=200, data={"state": "idle"})
        self.assertTrue(ok.ok)
        self.assertEqual(ok.error_message, "HTTP 200")

        err = rl_client.ApiResponse(status=409, data={"error": "Music is not running"})
        self.assertFalse(err.ok)
        self.assertEqual(err.error_message, "Music is not running")

        bare = rl_client.ApiResponse(status=500, data={"code": 500})
        self.assertEqual(bare.error_message, "HTTP 500")

    def test_request_json_handles_unreachable_bad_json_non_object_and_oversized(
        self,
    ) -> None:
        closed = _unused_port()
        with self.assertRaises(rl_client.UnreachableError):
            rl_client.request_json(closed, "GET", rl_routes.NOW_PATH, timeout_s=1.0)

        with _StubServer(200, b"not-json") as stub:
            with self.assertRaises(rl_client.UnreachableError):
                rl_client.request_json(stub.port, "GET", "/now")

        deep_json = ("[" * 1500 + "]" * 1500).encode("ascii")
        with _StubServer(200, deep_json) as stub:
            with self.assertRaises(rl_client.UnreachableError):
                rl_client.request_json(stub.port, "GET", "/now")
            import rl_status

            self.assertEqual(rl_status.probe(stub.port, 1.0), rl_status.Answer.OTHER)

        with _StubServer(200, b"[1, 2, 3]") as stub:
            with self.assertRaises(rl_client.UnreachableError):
                rl_client.request_json(stub.port, "GET", "/now")

        with (
            mock.patch.object(rl_client, "MAX_RESPONSE_BYTES", 8),
            _StubServer(200, b'{"too":"long"}') as stub,
        ):
            with self.assertRaises(rl_client.UnreachableError):
                rl_client.request_json(stub.port, "GET", "/now")


class RelayClientLoopbackLiveTest(fx.ServerCase):
    """Live loopback HTTP smoke test covering GET /now and every client call."""

    def setUp(self) -> None:
        super().setUp()
        self.commands: list[rl_control.ControlCommand] = []
        self.server.control_runner = self._run_control
        _write_relay_toml(self.home, self.server.port)
        self.uid = rl_client.current_uid()
        token = _install_token(self.home, self.uid)
        self.token = token
        self.server.token = token.encode("ascii")

    def _run_control(self, cmd: rl_control.ControlCommand) -> rl_control.ControlResult:
        self.commands.append(cmd)
        return rl_control.ControlResult(True, HTTPStatus.OK, "ok")

    def test_now_route_class_guard_headers_and_method_refusal(self) -> None:
        self.assertEqual(rl_routes.route_class(rl_routes.NOW_PATH), "now")

        resp = self.read(rl_routes.NOW_PATH)
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.headers.get("content-type"), "application/json")
        self.assertEqual(resp.headers.get("cache-control"), "no-store")
        self.assertEqual(
            resp.json(), {"state": "idle", "ended": False, "clients_seen": {}}
        )

        refused = self.read(rl_routes.NOW_PATH, peer=fx.OUTSIDE_PEER)
        self.assertEqual(refused.status, 403)

        conn = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=5.0)
        try:
            conn.request(
                "POST",
                rl_routes.NOW_PATH,
                body=b"{}",
                headers={"Host": f"127.0.0.1:{self.server.port}"},
            )
            post_resp = conn.getresponse()
            self.assertEqual(post_resp.status, 405)
        finally:
            conn.close()

    def test_client_get_now_and_all_control_endpoints_over_loopback(self) -> None:
        idle = rl_client.get_now(self.home)
        self.assertTrue(idle.ok)
        self.assertEqual(
            idle.data, {"state": "idle", "ended": False, "clients_seen": {}}
        )

        audio = self.track()
        self.assertEqual(self.submit(self.body(audio)).status, 200)

        playing = rl_client.get_now(self.home)
        self.assertTrue(playing.ok)
        self.assertEqual(playing.data["state"], "playing")
        key = playing.data["key"]
        self.assertIsInstance(key, str)
        assert isinstance(key, str)

        ctrl = rl_client.post_player_control(self.home, "playpause", uid=self.uid)
        self.assertTrue(ctrl.ok)
        seek = rl_client.post_player_control(
            self.home, "seek", position_seconds=42.5, uid=self.uid
        )
        self.assertTrue(seek.ok)
        self.assertEqual(
            self.commands,
            [
                rl_control.ControlCommand("playpause"),
                rl_control.ControlCommand("seek", 42.5),
            ],
        )

        nudge = rl_client.post_lyrics_offset(self.home, key, "earlier", uid=self.uid)
        self.assertTrue(nudge.ok)
        self.assertEqual(nudge.data["lyrics_offset_ms"], 250)

        prefs_get = rl_client.get_lookup_prefs(self.home)
        self.assertTrue(prefs_get.ok)
        self.assertEqual(prefs_get.data["auto_fetch_lyrics"], False)

        prefs_set = rl_client.post_lookup_prefs(
            self.home, auto_fetch_lyrics=True, online_lookup_notes=True, uid=self.uid
        )
        self.assertTrue(prefs_set.ok)
        self.assertEqual(prefs_set.data["auto_fetch_lyrics"], True)
        self.assertEqual(prefs_set.data["online_lookup_notes"], True)

        prefs_auto = rl_client.post_lookup_prefs(
            self.home, auto_fetch_lyrics=False, uid=self.uid
        )
        self.assertTrue(prefs_auto.ok)
        self.assertEqual(prefs_auto.data["auto_fetch_lyrics"], False)
        self.assertEqual(prefs_auto.data["online_lookup_notes"], True)

        prefs_notes = rl_client.post_lookup_prefs(
            self.home, online_lookup_notes=False, uid=self.uid
        )
        self.assertTrue(prefs_notes.ok)
        self.assertEqual(prefs_notes.data["online_lookup_notes"], False)

        never = rl_client.post_lyrics_never_search(self.home, key, uid=self.uid)
        self.assertTrue(never.ok)
        self.assertEqual(never.data["status"], "ok")

    def test_client_missing_token_raises_token_error(self) -> None:
        store_token.token_path(self.home).unlink()
        with self.assertRaises(store_token.TokenError):
            rl_client.post_player_control(self.home, "playpause", uid=self.uid)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
