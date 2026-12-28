"""Tests for rl_control and the `POST /1/player-control` HTTP route (item 47)."""

from __future__ import annotations

import http.client
import json
import subprocess
import sys
import unittest
from http import HTTPStatus
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import relay  # noqa: E402, F401 - puts relay/src and siblings on sys.path
import _rl_server_fixtures as fx  # noqa: E402
import rl_control  # noqa: E402
import rl_net  # noqa: E402
import rl_routes  # noqa: E402


class PlayerControlUnitTest(unittest.TestCase):
    def test_parse_request_accepts_valid_actions_and_seek_position(self) -> None:
        self.assertEqual(
            rl_control.parse_request(b'{"action":"playpause"}'),
            rl_control.ControlCommand("playpause"),
        )
        self.assertEqual(
            rl_control.parse_request(b'{"action":"next"}'),
            rl_control.ControlCommand("next"),
        )
        self.assertEqual(
            rl_control.parse_request(b'{"action":"previous"}'),
            rl_control.ControlCommand("previous"),
        )
        self.assertEqual(
            rl_control.parse_request(b'{"action":"seek","position_seconds":42.5}'),
            rl_control.ControlCommand("seek", 42.5),
        )

    def test_parse_request_rejects_bad_json_actions_positions_and_extra_keys(
        self,
    ) -> None:
        bad_payloads = (
            b"\xff\xfe",
            b"not json",
            b"[]",
            b'{"action":"playpause","extra":1}',
            b'{"action":"stop"}',
            b'{"action":123}',
            b'{"action":"playpause","position_seconds":10}',
            b'{"action":"seek"}',
            b'{"action":"seek","position_seconds":true}',
            b'{"action":"seek","position_seconds":"10"}',
            b'{"action":"seek","position_seconds":-1}',
            b'{"action":"seek","position_seconds":999999}',
            b'{"action":"seek","position_seconds":NaN}',
        )
        for raw in bad_payloads:
            self.assertIsNone(rl_control.parse_request(raw), raw)

    def test_script_for_guards_music_running_for_every_action(self) -> None:
        pp = rl_control.script_for(rl_control.ControlCommand("playpause"))
        self.assertIn("with timeout of 5 seconds", pp)
        self.assertIn("playpause", pp)
        self.assertIn("player state as text", pp)
        self.assertIn(
            "next track", rl_control.script_for(rl_control.ControlCommand("next"))
        )
        self.assertIn(
            "previous track",
            rl_control.script_for(rl_control.ControlCommand("previous")),
        )
        self.assertIn(
            "set player position to 12.250",
            rl_control.script_for(rl_control.ControlCommand("seek", 12.25)),
        )
        self.assertIn(
            "set player position to 0.000",
            rl_control.script_for(rl_control.ControlCommand("seek", None)),
        )

        # Authoritative readback parsing (valid, bad state, bad float, NaN).
        ok_rb = rl_control.execute_command(
            rl_control.ControlCommand("playpause"),
            run=lambda _s: (0, "ok\tpaused\t42.5\n"),
        )
        self.assertEqual((ok_rb.state, ok_rb.position_s), ("paused", 42.5))
        bad_state = rl_control.execute_command(
            rl_control.ControlCommand("playpause"),
            run=lambda _s: (0, "ok\tunknown\t10\n"),
        )
        self.assertEqual((bad_state.state, bad_state.position_s), (None, None))
        bad_num = rl_control.execute_command(
            rl_control.ControlCommand("playpause"),
            run=lambda _s: (0, "ok\tplaying\tNaN\n"),
        )
        self.assertEqual((bad_num.state, bad_num.position_s), ("playing", None))
        bad_str = rl_control.execute_command(
            rl_control.ControlCommand("playpause"),
            run=lambda _s: (0, "ok\tplaying\tabc\n"),
        )
        self.assertEqual((bad_str.state, bad_str.position_s), ("playing", None))

    def test_execute_command_maps_ok_not_running_error_timeout_and_oserror(
        self,
    ) -> None:
        cmd = rl_control.ControlCommand("playpause")
        ok = rl_control.execute_command(cmd, run=lambda _s: (0, "ok\n"))
        self.assertEqual(ok, rl_control.ControlResult(True, HTTPStatus.OK, "ok"))

        closed = rl_control.execute_command(cmd, run=lambda _s: (0, "not_running\n"))
        self.assertEqual(closed.status, HTTPStatus.CONFLICT)

        failed = rl_control.execute_command(cmd, run=lambda _s: (1, ""))
        self.assertEqual(failed.status, HTTPStatus.BAD_GATEWAY)

        def _timeout(_s: str) -> tuple[int, str]:
            raise subprocess.TimeoutExpired(["osascript"], 5.0)

        self.assertEqual(
            rl_control.execute_command(cmd, run=_timeout).status,
            HTTPStatus.GATEWAY_TIMEOUT,
        )

        def _missing(_s: str) -> tuple[int, str]:
            raise OSError("missing")

        self.assertEqual(
            rl_control.execute_command(cmd, run=_missing).status,
            HTTPStatus.SERVICE_UNAVAILABLE,
        )


class PlayerControlRouteTest(fx.ServerCase):
    def setUp(self) -> None:
        super().setUp()
        self.commands: list[rl_control.ControlCommand] = []
        self.next_result = rl_control.ControlResult(True, HTTPStatus.OK, "ok")
        self.server.control_runner = self._run_control

    def _run_control(self, cmd: rl_control.ControlCommand) -> rl_control.ControlResult:
        self.commands.append(cmd)
        return self.next_result

    def _post(
        self, body: bytes, headers: dict[str, str]
    ) -> tuple[int, dict[str, object]]:
        conn = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=5.0)
        try:
            conn.request(
                "POST", rl_routes.PLAYER_CONTROL_PATH, body=body, headers=headers
            )
            resp = conn.getresponse()
            data = json.loads(resp.read().decode("utf-8"))
            return resp.status, data
        finally:
            conn.close()

    def test_route_class_and_get_405(self) -> None:
        self.assertEqual(
            rl_routes.route_class(rl_routes.PLAYER_CONTROL_PATH), "player-control"
        )
        conn = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=5.0)
        try:
            conn.request("GET", rl_routes.PLAYER_CONTROL_PATH)
            self.assertEqual(conn.getresponse().status, 405)
        finally:
            conn.close()

    def test_accepts_same_origin_browser_and_loopback_token(self) -> None:
        host = f"127.0.0.1:{self.server.port}"
        status, data = self._post(
            b'{"action":"playpause"}',
            {"Host": host, "Origin": f"http://{host}"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(data["action"], "playpause")

        status2, _ = self._post(
            b'{"action":"next"}',
            {"Host": host, "Sec-Fetch-Site": "same-origin"},
        )
        self.assertEqual(status2, 200)

        token = self.server.token.decode("ascii")
        status3, _ = self._post(
            b'{"action":"seek","position_seconds":15}',
            {"Host": host, "Authorization": f"Token {token}"},
        )
        self.assertEqual(status3, 200)
        self.assertEqual(len(self.commands), 3)

    def test_refuses_cross_site_missing_proof_bad_host_off_network_and_bad_body(
        self,
    ) -> None:
        host = f"127.0.0.1:{self.server.port}"
        token = self.server.token.decode("ascii")
        status, _ = self._post(b'{"action":"playpause"}', {"Host": host})
        self.assertEqual(status, 403)
        status, _ = self._post(
            b'{"action":"playpause"}',
            {"Host": host, "Origin": "http://evil.example"},
        )
        self.assertEqual(status, 403)
        status, _ = self._post(
            b'{"action":"playpause"}',
            {
                "Host": f"evil.example:{self.server.port}",
                "Origin": f"http://evil.example:{self.server.port}",
            },
        )
        self.assertEqual(status, 403)
        status, _ = self._post(
            b'{"action":"nope"}',
            {"Host": host, "Authorization": f"Token {token}"},
        )
        self.assertEqual(status, 400)
        self.next_result = rl_control.ControlResult(
            False, HTTPStatus.CONFLICT, "Music is not running"
        )
        status, data = self._post(
            b'{"action":"previous"}',
            {"Host": host, "Authorization": f"Token {token}"},
        )
        self.assertEqual(status, 409)
        self.assertEqual(data["error"], "Music is not running")

        orig = rl_net.peer_is_private
        try:
            rl_net.peer_is_private = lambda _peer: False  # type: ignore[assignment]
            status, _ = self._post(
                b'{"action":"playpause"}',
                {"Host": host, "Origin": f"http://{host}"},
            )
            self.assertEqual(status, 403)
        finally:
            rl_net.peer_is_private = orig  # type: ignore[assignment]

    def test_optimistic_control_updates_relay_view_and_pushes_frame(self) -> None:
        from rl_types import NowRecord, PlayerKey

        host = f"127.0.0.1:{self.server.port}"
        token = self.server.token.decode("ascii")
        auth = {"Host": host, "Authorization": f"Token {token}"}

        # Idle relay: apply_control is a no-op.
        self.relay.apply_control("playpause")
        self.assertEqual(self.relay.current_view().state, "idle")

        rec = NowRecord(
            player=PlayerKey("mac", "music"),
            state="playing",
            measured_at=100.0,
            position_s=10.0,
            rate=1.0,
            artist="Band",
            title="Song",
            album="LP",
            duration_s=180.0,
            year=2026,
            favorited=False,
            media_type="music",
            file_path=None,
            catalog_id="1",
            play_id="p1",
        )
        self.relay.submit(rec)
        # Seek immediately updates relay position via POST /1/player-control.
        status, _ = self._post(b'{"action":"seek","position_seconds":75}', auth)
        self.assertEqual(status, 200)
        self.assertAlmostEqual(self.relay.current_view().position_s, 75.0, places=0)

        # Play/pause immediately flips playing -> paused -> playing, and ignores stale polls.
        status2, _ = self._post(b'{"action":"playpause"}', auth)
        self.assertEqual(status2, 200)
        self.assertEqual(self.relay.current_view().state, "paused")
        # Stale scrobbler poll measured before our control click must not revert to playing.
        stale = NowRecord(
            player=PlayerKey("mac", "music"),
            state="playing",
            measured_at=0.0,
            position_s=10.0,
            rate=1.0,
            artist="Band",
            title="Song",
            album="LP",
            duration_s=180.0,
            year=2026,
            favorited=False,
            media_type="music",
            file_path=None,
            catalog_id="1",
            play_id="p1",
        )
        self.relay.submit(stale)
        self.assertEqual(self.relay.current_view().state, "paused")
        status3, _ = self._post(b'{"action":"playpause"}', auth)
        self.assertEqual(status3, 200)
        self.assertEqual(self.relay.current_view().state, "playing")

        # Authoritative readback prevents double-toggle inversion even if scrobbler already paused.
        self.next_result = rl_control.ControlResult(
            True, HTTPStatus.OK, "ok", state="paused", position_s=999.0
        )
        status4, data4 = self._post(b'{"action":"playpause"}', auth)
        self.assertEqual(status4, 200)
        self.assertEqual(data4["state"], "paused")
        self.assertEqual(data4["position_s"], 999.0)
        self.assertEqual(self.relay.current_view().state, "paused")
        # Clamped to duration_s (180.0).
        self.assertAlmostEqual(self.relay.current_view().position_s, 180.0, places=0)
        self.next_result = rl_control.ControlResult(True, HTTPStatus.OK, "ok")

        # Next/previous leave the held state unchanged; seek with None position is a no-op.
        self.relay.apply_control("next")
        self.relay.apply_control("seek", None)
        self.assertEqual(self.relay.current_view().state, "paused")


class SerialRunnerTest(unittest.TestCase):
    """Tests for M1: worker thread lifecycle, -1712 vs wedged timeout, and timeout budget."""

    def test_runner_wait_timeout_fits_under_monitor_six_second_limit(self) -> None:
        import rl_osascript

        self.assertGreater(
            rl_osascript.RUNNER_WAIT_TIMEOUT_S, rl_control.CONTROL_TIMEOUT_S
        )
        self.assertLess(rl_osascript.RUNNER_WAIT_TIMEOUT_S, 6.0)

    def test_ae_timeout_keeps_worker_alive_while_wedged_worker_stops_and_exits(
        self,
    ) -> None:
        import threading
        import rl_osascript

        unblock = threading.Event()
        seen_threads: list[int] = []
        mode = ["ok"]

        def _exec(script: str) -> tuple[int, str]:
            seen_threads.append(threading.get_ident())
            if mode[0] == "ae_timeout":
                raise subprocess.TimeoutExpired(["NSAppleScript"], 5.0)
            if mode[0] == "wedge":
                unblock.wait(timeout=2.0)
            return 0, f"ran:{script}"

        worker = rl_osascript.SerialWorker(_exec, timeout_s=0.1)
        self.addCleanup(worker.stop)
        self.assertEqual(worker.run("first"), (0, "ran:first"))

        # -1712 (plain TimeoutExpired) must NOT stop the healthy worker thread.
        mode[0] = "ae_timeout"
        with self.assertRaises(subprocess.TimeoutExpired) as ctx:
            worker.run("slow")
        self.assertNotIsInstance(ctx.exception, rl_osascript.WorkerWedgedError)
        mode[0] = "ok"
        self.assertEqual(worker.run("second"), (0, "ran:second"))
        self.assertEqual(len(set(seen_threads)), 1)

        # queue.Empty raises WorkerWedgedError and stops the worker so it exits once unblocked.
        mode[0] = "wedge"
        with self.assertRaises(rl_osascript.WorkerWedgedError):
            worker.run("stuck")
        unblock.set()
        worker.join(timeout=2.0)
        self.assertFalse(worker.is_alive())

        # Stopping an idle worker wakes it from the queue and exits cleanly.
        idle = rl_osascript.SerialWorker(lambda s: (0, s), timeout_s=0.5)
        idle.stop()
        idle.join(timeout=2.0)
        self.assertFalse(idle.is_alive())

    def test_runner_pool_drops_only_on_wedged_and_falls_back_on_oserror(self) -> None:
        import rl_osascript

        created: list[object] = []

        class _FakeRunner:
            def __init__(self, behavior: str) -> None:
                self.behavior = behavior
                self.calls = 0
                created.append(self)

            def run(self, script: str) -> tuple[int, str]:
                self.calls += 1
                if self.behavior == "ae_timeout":
                    raise subprocess.TimeoutExpired(["NSAppleScript"], 5.0)
                if self.behavior == "wedged":
                    raise rl_osascript.WorkerWedgedError(["NSAppleScript"], 5.0)
                if self.behavior == "oserror":
                    raise OSError("no libobjc")
                return 0, script

        behaviors = iter(["ae_timeout", "ok"])
        pool = rl_osascript.RunnerPool(
            factory=lambda: _FakeRunner(next(behaviors)),
            fallback=lambda s: (0, f"fallback:{s}"),
            is_darwin=lambda: True,
        )
        # -1712 keeps the same runner instance.
        with self.assertRaises(subprocess.TimeoutExpired):
            pool.run("a")
        self.assertEqual(len(created), 1)
        first = created[0]
        assert isinstance(first, _FakeRunner)
        first.behavior = "wedged"
        # Wedged runner is dropped and replaced on the next call.
        with self.assertRaises(rl_osascript.WorkerWedgedError):
            pool.run("b")
        first.behavior = "ok"
        self.assertEqual(pool.run("c"), (0, "c"))
        self.assertEqual(len(created), 2)

        # OSError disables the in-process runner and uses the fallback.
        pool_err = rl_osascript.RunnerPool(
            factory=lambda: _FakeRunner("oserror"),
            fallback=lambda s: (0, f"fallback:{s}"),
            is_darwin=lambda: True,
        )
        self.assertEqual(pool_err.run("d"), (0, "fallback:d"))
        self.assertEqual(pool_err.run("e"), (0, "fallback:e"))

        # Non-macOS platform skips the in-process runner altogether.
        pool_other = rl_osascript.RunnerPool(
            factory=lambda: _FakeRunner("ok"),
            fallback=lambda s: (0, f"fallback:{s}"),
            is_darwin=lambda: False,
        )
        self.assertEqual(pool_other.run("f"), (0, "fallback:f"))
