"""Tests for rl_server's write path, its page files, its headers and its stop on SIGTERM.

The server runs on a thread bound to 127.0.0.1, and each request's peer address is the
one a test injects (`_rl_server_fixtures.PeerHandler`).
"""

from __future__ import annotations

import io
import signal
import socket
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import _rl_fixtures  # noqa: F401 - the tripwire, first
import _rl_server_fixtures as fx
import contract
import rl_cli
import rl_resources
import rl_server
import rl_serving

CSP = (
    "default-src 'self'; img-src 'self'; connect-src 'self'; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)


def read_to_end(sock: socket.socket) -> bytes:
    """Every byte the server sends until it closes the connection."""
    chunks = []
    while chunk := sock.recv(65536):
        chunks.append(chunk)
    return b"".join(chunks)


class SubmitTest(fx.ServerCase):
    def test_a_valid_record_is_taken_and_answered_ok(self) -> None:
        answer = self.submit(self.body(self.track()))
        self.assertEqual((answer.status, answer.json()), (200, {"status": "ok"}))
        self.assertEqual(self.relay.current_view().state, "playing")

    def test_each_loopback_origin_may_write(self) -> None:
        for host in (f"127.0.0.1:{self.port}", f"[::1]:{self.port}",
                     f"localhost:{self.port}"):  # fmt: skip
            with self.subTest(host=host):
                self.assertEqual(self.submit(self.body(), host=host).status, 200)

    def test_a_peer_off_loopback_is_403(self) -> None:
        answer = self.submit(self.body(), peer=fx.HOME_PEER)
        self.assertEqual(answer.status, 403)
        self.assertEqual(self.relay.current_view().state, "idle")

    def test_a_host_not_the_loopback_origin_is_403(self) -> None:
        for host in (f"{fx.LOCAL}:{self.port}", f"rebind.invalid:{self.port}"):
            with self.subTest(host=host):
                self.assertEqual(self.submit(self.body(), host=host).status, 403)

    def test_a_wrong_or_missing_token_is_401(self) -> None:
        for headers in (
            {"Authorization": "Token " + "0" * 32},
            {"Authorization": self.token},
            {"Authorization": f"Bearer {self.token}"},
            {"Authorization": "Token " + "é" * 8},
        ):
            with self.subTest(headers=headers):
                answer = self.call(
                    "POST", rl_server.SUBMIT_PATH, body=self.body(), headers=headers
                )
                self.assertEqual(answer.status, 401)
        answer = self.call("POST", rl_server.SUBMIT_PATH, body=self.body())
        self.assertEqual(answer.status, 401)

    def test_duplicate_authorization_headers_are_401(self) -> None:
        body = self.body()
        head = (
            f"POST {rl_server.SUBMIT_PATH} HTTP/1.0\r\n"
            f"Host: 127.0.0.1:{self.port}\r\n"
            f"Authorization: Token {self.token}\r\n"
            f"Authorization: Token {self.token}\r\n"
            f"Content-Length: {len(body)}\r\n\r\n"
        )
        with socket.create_connection(
            (fx.LOOPBACK, self.port), timeout=fx.TIMEOUT_S
        ) as sock:
            sock.sendall(head.encode("ascii") + body)
            answer = read_to_end(sock)
        self.assertIn(b" 401 ", answer.split(b"\r\n")[0])

    def test_http_10_post_closes_connection_after_reading_body(self) -> None:
        body = self.body()
        head = (
            f"POST {rl_server.SUBMIT_PATH} HTTP/1.0\r\n"
            f"Host: 127.0.0.1:{self.port}\r\n"
            f"Authorization: Token {self.token}\r\n"
            f"Content-Length: {len(body)}\r\n\r\n"
        )
        with socket.create_connection(
            (fx.LOOPBACK, self.port), timeout=fx.TIMEOUT_S
        ) as sock:
            sock.sendall(head.encode("ascii") + body)
            answer = read_to_end(sock)
        self.assertIn(b" 200 ", answer.split(b"\r\n")[0])

    def test_a_body_over_the_listen_size_is_413(self) -> None:
        body = b" " * (contract.MAX_LISTEN_SIZE + 1)
        self.assertEqual(self.submit(body).status, 413)
        huge = {"Content-Length": "9" * 40}
        self.assertEqual(self.submit(b"", headers=huge).status, 413)

    def test_a_body_at_the_listen_size_is_read(self) -> None:
        body = self.body()
        padded = body + b" " * (contract.MAX_LISTEN_SIZE - len(body))
        self.assertEqual(self.submit(padded).status, 200)

    def test_a_missing_or_bad_length_is_400(self) -> None:
        for headers in (
            {"Content-Length": "-1"},
            {"Content-Length": "1_0"},
            {"Content-Length": "10", "Transfer-Encoding": "chunked"},
        ):
            with self.subTest(headers=headers):
                self.assertEqual(
                    self.submit(b"0123456789", headers=headers).status, 400
                )
        token = {"Authorization": f"Token {self.token}"}
        answer = self.call("POST", rl_server.SUBMIT_PATH, headers=token)
        self.assertEqual(answer.status, 400)

    def test_a_short_body_is_400(self) -> None:
        head = (
            f"POST {rl_server.SUBMIT_PATH} HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
            f"Authorization: Token {self.token}\r\nContent-Length: 4\r\n\r\n"
        )
        with socket.create_connection(
            (fx.LOOPBACK, self.port), timeout=fx.TIMEOUT_S
        ) as sock:
            sock.sendall(head.encode("ascii") + b"{}")
            sock.shutdown(socket.SHUT_WR)  # the two bytes promised never come
            answer = read_to_end(sock)
        self.assertIn(b" 400 ", answer.split(b"\r\n")[0])
        self.assertIn(b"body shorter than its Content-Length", answer)

    def test_an_invalid_record_is_400_with_its_findings(self) -> None:
        answer = self.submit(b'{"listen_type": "playing_now"}')
        self.assertEqual(answer.status, 400)
        self.assertEqual(answer.json()["error"], "invalid listen record")
        self.assertTrue(answer.json()["findings"])

    def test_a_listen_for_the_store_is_400(self) -> None:
        body = _rl_fixtures.CONTRACT_SAMPLES / "valid" / "single-local-file.json"
        answer = self.submit(body.read_bytes())
        self.assertEqual(answer.status, 400)
        self.assertEqual(answer.json()["findings"], ["listens go to the store"])

    def test_a_refusal_with_no_or_an_over_cap_length_reads_nothing(self) -> None:
        self.as_peer(fx.HOME_PEER)
        self.assertEqual(self.call("POST", rl_server.SUBMIT_PATH).status, 403)
        huge = {"Content-Length": str(contract.MAX_LISTEN_SIZE + 1)}
        answer = self.submit(b"", peer=fx.HOME_PEER, headers=huge)
        self.assertEqual(answer.status, 403)

    def test_post_elsewhere_is_404_and_a_bad_target_400(self) -> None:
        self.assertEqual(self.call("POST", "/nothing", body=b"").status, 404)
        self.assertEqual(self.call("POST", "//x", body=b"").status, 400)

    def test_early_errors_before_body_read_close_http11_connection(self) -> None:
        """M7: unread POST/PUT bodies must not desync an HTTP/1.1 keep-alive connection."""
        prev_handler = self.server.RequestHandlerClass
        self.addCleanup(setattr, self.server, "RequestHandlerClass", prev_handler)
        self.server.RequestHandlerClass = type(
            "KeepAliveLoopback",
            (fx.PeerHandler,),
            {"injected_peer": fx.LOOPBACK, "protocol_version": "HTTP/1.1"},
        )
        smuggled = b"GET / HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
        cases = (
            ("POST", "/nothing", b" 404 "),
            ("POST", "/", b" 405 "),
            ("PUT", "/", b" 405 "),
            ("POST", "//bad", b" 400 "),
        )
        for method, target, expected_status in cases:
            with self.subTest(method=method, target=target):
                head = (
                    f"{method} {target} HTTP/1.1\r\n"
                    f"Host: 127.0.0.1:{self.port}\r\n"
                    "Connection: keep-alive\r\n"
                    f"Content-Length: {len(smuggled)}\r\n\r\n"
                ).encode("ascii")
                with socket.create_connection(
                    (fx.LOOPBACK, self.port), timeout=fx.TIMEOUT_S
                ) as sock:
                    sock.sendall(head + smuggled)
                    answer = read_to_end(sock)
                first_line = answer.split(b"\r\n", 1)[0]
                self.assertTrue(first_line.startswith(b"HTTP/1.1"))
                self.assertIn(expected_status, first_line)
                self.assertIn(b"Connection: close", answer)
                # Only one HTTP response — the smuggled body was never parsed.
                self.assertEqual(answer.count(b"HTTP/1."), 1)

    def test_get_on_the_submit_path_is_405(self) -> None:
        self.assertEqual(self.call("GET", rl_server.SUBMIT_PATH).status, 405)


class PageTest(fx.ServerCase):
    def test_the_root_is_the_page(self) -> None:
        answer = self.read("/")
        self.assertEqual(answer.status, 200)
        self.assertEqual(answer.body, (self.live_dir / "index.html").read_bytes())
        self.assertEqual(answer.headers["content-type"], "text/html; charset=utf-8")
        self.assertEqual(answer.headers["cache-control"], "no-cache")

    def test_every_static_file_is_served_with_its_type(self) -> None:
        types = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "text/javascript; charset=utf-8",
            ".svg": "image/svg+xml",
            ".png": "image/png",
        }
        for name in rl_resources.STATIC_FILES:
            with self.subTest(name=name):
                answer = self.read(f"/live/{name}")
                self.assertEqual(answer.status, 200)
                self.assertEqual(answer.body, (self.live_dir / name).read_bytes())
                self.assertEqual(
                    answer.headers["content-type"],
                    types[Path(name).suffix],
                )

    def test_the_icons_are_served_from_the_page_prefix(self) -> None:
        for path, kind in (
            ("/live/icon.svg", "image/svg+xml"),
            ("/live/apple-touch-icon.png", "image/png"),
        ):
            with self.subTest(path=path):
                answer = self.read(path)
                self.assertEqual(answer.status, 200)
                self.assertEqual(answer.headers["content-type"], kind)
                self.assertTrue(answer.body)

    def test_nothing_else_under_live_is_reachable(self) -> None:
        for target in ("/live/package.json", "/live/page/test_page.mjs",
                       "/live/../relay/relay.md", "/live/icon.png", "/live/", "/live/page/%2e%2e/x",
                       "/index.html", "/nothing"):  # fmt: skip
            with self.subTest(target=target):
                self.assertEqual(self.read(target).status, 404)

    def test_the_files_are_read_once_at_start(self) -> None:
        folder = fx._rl_fixtures.temp_home(self)
        for name in rl_resources.STATIC_FILES:
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text(
                f"// invented {name}\n", encoding="utf-8", newline="\n"
            )
        static = rl_resources.load_static(folder, rl_resources.STATIC_FILES)
        server = rl_server.make_server(
            port=0, bind=fx.LOOPBACK, token=self.token, relay=self.relay,
            local_name=fx.LOCAL, static=static, log=io.StringIO(),
        )  # fmt: skip
        self.addCleanup(server.server_close)
        (folder / "live.css").write_text("changed", encoding="utf-8", newline="\n")
        self.assertEqual(server.static["live.css"][0], b"// invented live.css\n")

    def test_a_missing_page_file_stops_the_read(self) -> None:
        with self.assertRaises(FileNotFoundError):
            rl_resources.load_static(
                fx._rl_fixtures.temp_home(self), rl_resources.STATIC_FILES
            )

    def test_the_static_files_are_every_page_file_on_disk(self) -> None:
        # Nothing else holds the hand list equal to the folder, so a new page module
        # would 404 unseen; tests and their helpers (every `.mjs`) are never served.
        live = rl_cli.LIVE_DIR
        on_disk = {
            path.relative_to(live).as_posix() for path in (live / "page").glob("*.js")
        }
        # The stylesheets are on disk too: a second one would 404 unseen as well.
        sheets = {path.name for path in live.glob("*.css")}
        # The tab's two icons, which icons/ generates, are served too.
        icons = {"icon.svg", "apple-touch-icon.png"}
        self.assertEqual(
            set(rl_resources.STATIC_FILES), {"index.html"} | sheets | on_disk | icons
        )
        self.assertEqual(
            len(rl_resources.STATIC_FILES), len(set(rl_resources.STATIC_FILES))
        )

    def test_a_query_is_ignored(self) -> None:
        self.assertEqual(self.read("/?v=2").status, 200)


class ReadCheckTest(fx.ServerCase):
    def test_a_peer_outside_the_home_networks_is_403(self) -> None:
        self.assertEqual(self.read("/", peer=fx.OUTSIDE_PEER).status, 403)

    def test_a_rebinding_name_is_403(self) -> None:
        self.as_peer(fx.HOME_PEER)
        answer = self.call("GET", "/", host=f"rebind.invalid:{self.port}")
        self.assertEqual(answer.status, 403)

    def test_an_ip_literal_host_and_a_loopback_peer_may_read(self) -> None:
        self.as_peer(fx.LOOPBACK)
        self.assertEqual(self.call("GET", "/").status, 200)

    def test_a_target_not_one_slash_and_a_path_is_400(self) -> None:
        for target in ("//evil/", "*", "http://harbor-mac.local/"):
            with self.subTest(target=target):
                self.assertEqual(self.read(target).status, 400)

    def test_another_method_is_405(self) -> None:
        for method in ("PUT", "DELETE", "HEAD"):
            with self.subTest(method=method):
                self.as_peer(fx.HOME_PEER)
                answer = self.call(method, "/", host=f"{fx.LOCAL}:{self.port}")
                self.assertEqual(answer.status, 405)

    def test_post_on_a_read_path_is_405(self) -> None:
        self.assertEqual(self.call("POST", "/", body=b"").status, 405)


class HeaderTest(fx.ServerCase):
    def test_every_answer_carries_nosniff_and_the_csp(self) -> None:
        answers = [
            self.read("/"),
            self.read("/nothing"),
            self.read("/", peer=fx.OUTSIDE_PEER),
            self.submit(self.body()),
            self.submit(b"x"),
            self.call("PUT", "/"),
            self.read("//x"),
        ]
        for answer in answers:
            with self.subTest(status=answer.status):
                self.assertEqual(answer.headers["x-content-type-options"], "nosniff")
                self.assertEqual(answer.headers["content-security-policy"], CSP)
                self.assertEqual(answer.headers["server"], "listensmith-relay")

    def test_a_protocol_error_carries_them_too(self) -> None:
        # Past http.client's 100-header limit the base class answers 431 itself.
        headers = b"".join(b"X-Invented-%d: 1\r\n" % n for n in range(101))
        with socket.create_connection(
            (fx.LOOPBACK, self.port), timeout=fx.TIMEOUT_S
        ) as sock:
            sock.sendall(b"GET / HTTP/1.1\r\n" + headers + b"\r\n")
            answer = read_to_end(sock)
        self.assertIn(b" 431 ", answer.split(b"\r\n")[0])
        self.assertIn(b"X-Content-Type-Options: nosniff", answer)
        self.assertIn(b'"error": "request header fields too large"', answer)


class LogTest(fx.ServerCase):
    def test_a_line_is_the_method_route_class_and_status(self) -> None:
        self.submit(self.body())
        self.read("/")
        self.read("/live/live.css")
        self.read("/lyrics/k_unknown")
        self.read("/no/such/path?q=Harbor")
        self.call("PUT", "/")
        lines = self.log.getvalue().splitlines()
        self.assertEqual(
            lines,
            ["POST submit 200", "GET page 200", "GET live 200", "GET lyrics 404",
             "GET <other> 404", "<other> page 405"],
        )  # fmt: skip

    def test_an_unexpected_error_logs_its_type_only(self) -> None:
        with mock.patch.object(
            self.relay, "submit", side_effect=RuntimeError(fx.TITLE)
        ):
            with self.assertRaises(OSError):
                self.submit(self.body())
        deadline = time.monotonic() + fx.TIMEOUT_S
        while "error RuntimeError" not in self.log.getvalue():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.01)
        self.assertNotIn(fx.TITLE, self.log.getvalue())

    def test_the_problem_logger_writes_a_class_line(self) -> None:
        log = io.StringIO()
        rl_serving.problem_logger(log)("ID3NoHeaderError")
        self.assertEqual(log.getvalue(), "problem ID3NoHeaderError\n")


class ServeUntilStoppedTest(fx.ServerCase):
    def test_sigterm_stops_it_cleanly_and_the_tick_runs(self) -> None:
        server = rl_server.make_server(
            port=0, bind=fx.LOOPBACK, token=self.token, relay=self.relay,
            local_name=fx.LOCAL, static=self.static, log=io.StringIO(),
        )  # fmt: skip
        ticked = threading.Event()

        def stop_after_a_tick() -> None:
            ticked.wait(fx.TIMEOUT_S)
            signal.raise_signal(signal.SIGTERM)

        before = signal.getsignal(signal.SIGTERM)
        out = io.StringIO()
        closing = mock.patch.object(self.relay, "close", wraps=self.relay.close)
        with mock.patch.object(self.relay, "tick", side_effect=ticked.set), \
                mock.patch.object(rl_server, "TICK_S", 0.01), closing as closed:  # fmt: skip
            threading.Thread(target=stop_after_a_tick, daemon=True).start()
            self.assertEqual(
                rl_server.serve_until_stopped(server, self.relay, out=out), 0
            )
        closed.assert_called_once_with()  # the hub and the fetch worker both end
        self.assertTrue(ticked.is_set())
        self.assertEqual(signal.getsignal(signal.SIGTERM), before)
        self.assertIn(f"listening on port {server.server_address[1]}", out.getvalue())
        self.assertEqual(self.hub.subscribe(), None)  # the hub was closed

    def test_a_tick_that_raises_is_logged_and_the_ticks_go_on(self) -> None:
        log = io.StringIO()
        calls: list[int] = []

        def tick() -> None:
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError(fx.TITLE)

        stop = threading.Event()
        with mock.patch.object(self.relay, "tick", side_effect=tick):
            thread = rl_serving.start_ticks(self.relay, stop, log, interval_s=0.01)
            deadline = time.monotonic() + fx.TIMEOUT_S
            while len(calls) < 3:
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.01)
            stop.set()
            thread.join(fx.TIMEOUT_S)
        self.assertFalse(thread.is_alive())
        self.assertEqual(log.getvalue().splitlines()[0], "error RuntimeError")


class HandleErrorTest(fx.ServerCase):
    """A client that went away is an expected event, logged apart from errors."""

    def logged_for(self, error: BaseException) -> str:
        before = len(self.log.getvalue().splitlines())
        try:
            raise error
        except BaseException:
            self.server.handle_error(None, ("127.0.0.1", 0))
        return self.log.getvalue().splitlines()[before]

    def test_a_dropped_client_is_logged_as_gone_by_class(self) -> None:
        for error in (
            ConnectionResetError(),
            BrokenPipeError(),
            ConnectionAbortedError(),
        ):
            with self.subTest(error=type(error).__name__):
                self.assertEqual(
                    self.logged_for(error), f"client gone {type(error).__name__}"
                )

    def test_anything_else_is_still_an_error_by_class(self) -> None:
        self.assertEqual(self.logged_for(ValueError(fx.TITLE)), "error ValueError")


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
