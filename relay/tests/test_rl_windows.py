"""Tests for Windows runtime parity and zero-config streaming-only relay defaults."""

from __future__ import annotations

import dataclasses
import http.client
import json
import secrets
import socket
import sys
import sysconfig
import threading
import unittest
from pathlib import Path
from typing import Any, TextIO, cast
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import _rl_fixtures  # noqa: E402 - the tripwire, and src/ on sys.path
import _rl_host_fixtures  # noqa: E402
import _rl_server_fixtures as fx  # noqa: E402
import atomic_write  # noqa: E402
import contract  # noqa: E402
import launchd_agent  # noqa: E402
import ln_paths  # noqa: E402
import relay  # noqa: E402
import rl_cli  # noqa: E402
import rl_config  # noqa: E402
import rl_events  # noqa: E402
import rl_feed  # noqa: E402
import rl_health  # noqa: E402
import rl_host  # noqa: E402
import rl_net  # noqa: E402
import rl_recent  # noqa: E402
import rl_relay  # noqa: E402
import rl_resources  # noqa: E402
import rl_server  # noqa: E402
import rl_status  # noqa: E402
import rl_tracks  # noqa: E402
import rl_win_agent  # noqa: E402
import store_report  # noqa: E402
import store_token  # noqa: E402

_STREAM_SAMPLE = (
    _rl_fixtures.CONTRACT_SAMPLES / "valid" / "playing-now-youtube-music.json"
)
_FAKE_SERVER = object()


def _free_user_port() -> int:
    """Find an unused loopback TCP port inside the contract's user-port range."""
    for candidate in range(47900, 49000):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind((fx.LOOPBACK, candidate))
            except OSError:
                continue
            return candidate
    raise AssertionError("no free user port in 47900..48999")  # pragma: no cover


def _write_token(home: Path) -> str:
    """Write a valid store token file without POSIX-only hardlink requirements."""
    token = secrets.token_hex(32)
    path = store_token.token_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write.replace_bytes(path, f"{token}\n".encode("ascii"), mode=0o600)
    return token


def _windows_kit(test: unittest.TestCase) -> _rl_host_fixtures.Kit:
    """A fake host marked `win32` whose launchctl fails if ever called."""
    kit = _rl_host_fixtures.make_kit(test)

    def forbid_launchctl(
        argv: object, timeout: float
    ) -> launchd_agent.Launchctl:  # pragma: no cover - must never run
        raise AssertionError(f"launchctl must not be called on Windows: {argv!r}")

    win_launchctl = launchd_agent.Launchctl(
        run=forbid_launchctl,  # type: ignore[arg-type]
        uid=0,
        clock=kit.launchd.clock,
        sleep=kit.launchd.sleep,
    )
    host = dataclasses.replace(
        kit.host,
        uid=kit.host.uid,
        launchctl=win_launchctl,
        fstab=None,
        platform="win32",
    )
    return dataclasses.replace(kit, host=host)


def _start_streaming_server(
    test: unittest.TestCase, home: Path, token: str, *, port: int = 0
) -> tuple[rl_server.RelayServer, int]:
    """Start a real `RelayServer` with empty roots and `local_name=None` on loopback."""
    clock = _rl_fixtures.FakeClock()
    hub = rl_events.Hub()
    paths = ln_paths.paths_for(home)
    tracks = rl_tracks.Tracks(roots=(), ln_paths=paths)
    recent = rl_recent.RecentTable(
        read=lambda _limit: (),
        roots=(),
        ln_paths=paths,
        clock=clock,
    )
    instance = rl_relay.Relay(
        feed=rl_feed.Feed(stale_after_s=75.0, idle_after_s=300.0),
        tracks=tracks,
        hub=hub,
        worker=None,
        clock=clock,
        end_tolerance_s=1.0,
        recent=recent,
    )
    static = rl_resources.load_static(
        _rl_fixtures.PROJECT / "live", rl_resources.STATIC_FILES
    )
    log_stream = _rl_host_fixtures.io.StringIO()
    server = rl_server.make_server(
        port=port,
        bind=fx.LOOPBACK,
        token=token,
        relay=instance,
        local_name=None,
        static=static,
        log=log_stream,
    )
    bound_port = server.port
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": fx.POLL_S}, daemon=True
    )
    thread.start()
    test.addCleanup(thread.join, fx.TIMEOUT_S)
    test.addCleanup(server.server_close)
    test.addCleanup(server.shutdown)
    test.addCleanup(hub.close)
    return server, bound_port


def _http_call(
    port: int,
    method: str,
    path: str,
    *,
    host: str,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, bytes]:
    """Issue one loopback HTTP request with explicit `Host` header."""
    conn = http.client.HTTPConnection(fx.LOOPBACK, port, timeout=fx.TIMEOUT_S)
    try:
        sent = {"Host": host}
        if headers:
            sent.update(headers)
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        for name, value in sent.items():
            conn.putheader(name, value)
        if body is not None and "Content-Length" not in sent:
            conn.putheader("Content-Length", str(len(body)))
        conn.endheaders(body)
        resp = conn.getresponse()
        return resp.status, resp.read()
    finally:
        conn.close()


class ZeroConfigStreamingTests(unittest.TestCase):
    """Streaming-only `relay.toml` and missing-config fallback semantics."""

    def setUp(self) -> None:
        self.kit = _windows_kit(self)
        self.home = self.kit.home

    def test_missing_relay_toml_on_serve_uses_loopback_defaults(self) -> None:
        token = _write_token(self.home)
        built: list[dict[str, Any]] = []

        def fake_build(
            *,
            port: int,
            bind: str,
            token: str,
            relay: rl_relay.Relay,
            local_name: str | None,
            static: dict[str, tuple[bytes, str]],
            log: TextIO,
            health: rl_health.StatusBoard,
        ) -> rl_server.RelayServer:
            built.append(
                {
                    "port": port,
                    "bind": bind,
                    "token": token,
                    "relay": relay,
                    "local_name": local_name,
                }
            )
            return cast(rl_server.RelayServer, _FAKE_SERVER)

        code = rl_cli.serve(
            self.kit.host,
            bind=None,
            fetch=None,
            build=fake_build,
            loop=lambda _server, _relay, *, out: 0,
            has_ipv6=True,
        )
        self.assertEqual(code, 0)
        (seen,) = built
        self.assertEqual(seen["port"], contract.load_defaults().relay_port)
        self.assertEqual(seen["bind"], "127.0.0.1")
        self.assertEqual(seen["token"], token)
        self.assertIsNone(seen["local_name"])
        self.assertEqual(seen["relay"].tracks.roots, ())

    def test_empty_roots_and_omitted_local_name_round_trip_in_config(self) -> None:
        path = rl_config.config_path(self.home)
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write.replace_text(path, "roots = []\n")
        loaded = rl_config.load_config(self.home, self.kit.git.run)
        assert loaded is not None
        self.assertEqual(loaded.roots, ())
        self.assertIsNone(loaded.local_name)
        self.assertEqual(loaded.port, contract.load_defaults().relay_port)
        self.assertNotIn("local_name", rl_config.config_text(loaded))
        rl_config.write_config(self.home, loaded, self.kit.git.run)
        self.assertEqual(rl_config.load_config(self.home, self.kit.git.run), loaded)

    def test_streaming_server_with_none_local_name_serves_loopback_hosts(self) -> None:
        token = _write_token(self.home)
        _server, port = _start_streaming_server(self, self.home, token)
        body = _STREAM_SAMPLE.read_bytes()
        status, reply = _http_call(
            port,
            "POST",
            rl_server.SUBMIT_PATH,
            host=f"127.0.0.1:{port}",
            body=body,
            headers={"Authorization": f"Token {token}"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(reply.decode("utf-8")), {"status": "ok"})

        for host_header in (f"127.0.0.1:{port}", f"localhost:{port}"):
            with self.subTest(host=host_header):
                page_status, _ = _http_call(port, "GET", "/", host=host_header)
                self.assertEqual(page_status, 200)
                now_status, now_body = _http_call(port, "GET", "/now", host=host_header)
                self.assertEqual(now_status, 200)
                self.assertEqual(
                    json.loads(now_body.decode("utf-8"))["state"], "playing"
                )

        bad_status, _ = _http_call(port, "GET", "/now", host=f"rebind.invalid:{port}")
        self.assertEqual(bad_status, 403)
        self.assertFalse(
            rl_net.host_is_allowed(
                f"rebind.invalid:{port}",
                port=port,
                local_name=None,
                loopback_peer=True,
            )
        )


class WindowsHostAndCliTests(unittest.TestCase):
    """Windows `rl_host`, Task Scheduler `install`/`uninstall`, and loopback `status`."""

    def setUp(self) -> None:
        task_patch = mock.patch.object(
            rl_win_agent, "read_windows_task_state", return_value="running"
        )
        task_patch.start()
        self.addCleanup(task_patch.stop)

    def test_real_host_on_simulated_win32_avoids_getuid_and_launchctl(self) -> None:
        script = Path("/invented/relay.py")
        sysconfig.get_config_vars()
        no_launchctl = mock.patch.object(
            launchd_agent,
            "real_launchctl",
            side_effect=AssertionError("must not call real_launchctl on win32"),
        )
        with mock.patch.object(sys, "platform", "win32"), no_launchctl:
            host = rl_host.real_host(script)
        self.assertEqual(host.platform, "win32")
        self.assertEqual(host.uid, 0)
        self.assertIsNone(host.fstab)
        with self.assertRaises(launchd_agent.LaunchdError):
            host.launchctl.run(["launchctl", "print"], 1.0)

    def test_install_on_windows_requires_store_token(self) -> None:
        kit = _windows_kit(self)
        code = relay.main(["install"], prog="listensmith relay", host=kit.host)
        self.assertEqual(code, 2)
        self.assertIn("store install", kit.err.getvalue())

    def test_windows_serve_cli_runs_without_config(self) -> None:
        kit = _windows_kit(self)
        _write_token(kit.home)
        seen: list[tuple[int, str]] = []

        def fake_loop(
            server: rl_server.RelayServer, instance: rl_relay.Relay, *, out: TextIO
        ) -> int:
            seen.append((server.port, str(server.server_address[0])))
            server.server_close()
            instance.close()
            return 0

        real_serve = rl_cli.serve
        with mock.patch.object(
            rl_cli,
            "serve",
            side_effect=lambda host, **kw: real_serve(host, loop=fake_loop, **kw),
        ):
            code = relay.main(
                ["serve", "--no-fetch", "--bind", "127.0.0.1"],
                prog="listensmith relay",
                host=kit.host,
            )
        self.assertEqual(code, 0, kit.err.getvalue())
        self.assertEqual(seen, [(contract.load_defaults().relay_port, "127.0.0.1")])

    def test_windows_status_reports_running_for_live_loopback_relay(self) -> None:
        kit = _windows_kit(self)
        token = _write_token(kit.home)
        _server, port = _start_streaming_server(
            self, kit.home, token, port=_free_user_port()
        )
        config = rl_config.RelayConfig(
            port=port,
            roots=(),
            local_name=None,
            idle_after_s=rl_config.DEFAULT_IDLE_AFTER_S,
            bind=rl_config.LOOPBACK_BIND,
        )
        rl_config.write_config(kit.home, config, kit.git.run)
        report = rl_status.gather(kit.host)
        self.assertEqual(report.exit_code, store_report.EXIT_HEALTHY)
        self.assertEqual(report.reasons, ())
        rows = dict(report.rows)
        self.assertEqual(rows["server"], f"running on 127.0.0.1:{port}")
        self.assertEqual(report.addresses, (f"http://127.0.0.1:{port}/",))
        self.assertEqual(rl_status.session_lines(kit.host), [])

        code = relay.main(["status", "--json"], prog="listensmith relay", host=kit.host)
        self.assertEqual(code, 0)
        parsed = json.loads(kit.out.getvalue())
        self.assertEqual(parsed["tool"], "relay")
        self.assertEqual(parsed["verdict"], "healthy")

    def test_windows_status_reports_stopped_when_loopback_relay_is_silent(self) -> None:
        kit = _windows_kit(self)
        unused_port = _free_user_port()
        config = rl_config.RelayConfig(
            port=unused_port,
            roots=(),
            local_name=None,
            idle_after_s=rl_config.DEFAULT_IDLE_AFTER_S,
            bind=rl_config.LOOPBACK_BIND,
        )
        rl_config.write_config(kit.home, config, kit.git.run)
        report = rl_status.gather(kit.host)
        self.assertEqual(report.exit_code, store_report.EXIT_ATTENTION)
        rows = dict(report.rows)
        self.assertEqual(rows["server"], "stopped")
        self.assertEqual(len(rl_status.session_lines(kit.host)), 1)
        with mock.patch.object(
            rl_win_agent, "read_windows_task_state", return_value="disabled"
        ):
            disabled_report = rl_status.gather(kit.host)
            self.assertEqual(disabled_report.exit_code, store_report.EXIT_HEALTHY)
            self.assertEqual(disabled_report.reasons, ())
            self.assertEqual(dict(disabled_report.rows)["task"], "disabled")
            self.assertEqual(rl_status.session_lines(kit.host), [])

    def _mock_probe(self, answer: rl_status.Answer) -> Any:
        return mock.patch.multiple(
            rl_status,
            probe_patiently=mock.Mock(return_value=answer),
            fetch_now=mock.Mock(return_value=(rl_status.Answer.SILENT, None)),
        )

    def test_windows_status_without_config_uses_default_loopback_port(self) -> None:
        kit = _windows_kit(self)
        with self._mock_probe(rl_status.Answer.RELAY):
            report = rl_status.gather(kit.host)
        self.assertEqual(report.exit_code, store_report.EXIT_HEALTHY)
        rows = dict(report.rows)
        default_port = contract.load_defaults().relay_port
        self.assertEqual(rows["port"], str(default_port))
        self.assertEqual(rows["bind"], "127.0.0.1")
        self.assertEqual(report.addresses, (f"http://127.0.0.1:{default_port}/",))

    def test_windows_status_handles_late_other_bad_config_and_missing_root(
        self,
    ) -> None:
        kit = _windows_kit(self)
        for answer, expected in (
            (rl_status.Answer.LATE, store_report.EXIT_TIMED_OUT),
            (rl_status.Answer.OTHER, store_report.EXIT_ATTENTION),
        ):
            with self.subTest(answer=answer), self._mock_probe(answer):
                self.assertEqual(rl_status.gather(kit.host).exit_code, expected)

        missing_root = kit.home / "MissingMusic"
        config = rl_config.RelayConfig(
            port=contract.load_defaults().relay_port,
            roots=(missing_root,),
            local_name=None,
            idle_after_s=rl_config.DEFAULT_IDLE_AFTER_S,
            bind=rl_config.EVERY_INTERFACE,
        )
        rl_config.write_config(kit.home, config, kit.git.run)
        self.assertEqual(rl_status.page_hosts(config), (rl_status.LOOPBACK,))
        with self._mock_probe(rl_status.Answer.RELAY):
            root_report = rl_status.gather(kit.host)
        self.assertEqual(root_report.exit_code, store_report.EXIT_ATTENTION)
        expected_root = store_report.redact_home(str(missing_root), kit.home)
        self.assertIn(("music root", f"{expected_root} (missing)"), root_report.rows)

        rl_config.config_path(kit.home).write_bytes(b"port = [\n")
        bad_report = rl_status.gather(kit.host)
        self.assertEqual(bad_report.exit_code, store_report.EXIT_CANNOT_JUDGE)

    def test_probe_and_probe_patiently_cover_all_outcomes(self) -> None:
        class _FakeResponse:
            def __init__(self, status: int, body: bytes) -> None:
                self.status = status
                self._body = body

            def read(self, _limit: int) -> bytes:
                return self._body

        class _FakeConn:
            def __init__(self, reply: _FakeResponse | Exception) -> None:
                self._reply = reply

            def request(
                self, _method: str, _path: str, *, headers: dict[str, str]
            ) -> None:
                if isinstance(self._reply, Exception):
                    raise self._reply

            def getresponse(self) -> _FakeResponse:
                assert isinstance(self._reply, _FakeResponse)
                return self._reply

            def close(self) -> None:
                pass

        for reply, expected in (
            (TimeoutError("slow"), rl_status.Answer.LATE),
            (OSError("refused"), rl_status.Answer.SILENT),
            (_FakeResponse(500, b"{}"), rl_status.Answer.OTHER),
            (_FakeResponse(200, b"not-json"), rl_status.Answer.OTHER),
            (_FakeResponse(200, b'{"other": 1}'), rl_status.Answer.OTHER),
            (_FakeResponse(200, b'{"state": "idle"}'), rl_status.Answer.RELAY),
        ):
            with (
                self.subTest(expected=expected),
                mock.patch.object(
                    http.client, "HTTPConnection", return_value=_FakeConn(reply)
                ),
            ):
                self.assertEqual(rl_status.probe(47832, 1.0), expected)

        # probe_patiently retries while LATE and budget remains, then returns final answer.
        now = [0.0]
        budget = store_report.Budget(lambda: now[0], 10.0)
        answers = iter(
            (rl_status.Answer.LATE, rl_status.Answer.LATE, rl_status.Answer.RELAY)
        )
        with mock.patch.object(
            rl_status, "probe", side_effect=lambda _p, _t: next(answers)
        ):
            self.assertEqual(
                rl_status.probe_patiently(47832, budget), rl_status.Answer.RELAY
            )

        # probe_patiently stops retrying when budget is exhausted.
        spent = store_report.Budget(lambda: 100.0, 0.0)
        with mock.patch.object(
            rl_status, "probe", return_value=rl_status.Answer.LATE
        ) as probed:
            self.assertEqual(
                rl_status.probe_patiently(47832, spent), rl_status.Answer.LATE
            )
        self.assertEqual(probed.call_count, 1)


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
