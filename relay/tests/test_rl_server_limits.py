"""Tests for rl_server's limits: the connection bound, refusals that read nothing, and the
request shapes and peers that must never get a page.

The server runs on a thread bound to 127.0.0.1, with the peer injected
(`_rl_server_fixtures.PeerHandler`); raw sockets send the shapes `http.client` will not.
"""

from __future__ import annotations

import http.client
import http.server
import io
import select
import socket
import socketserver
import time
import unittest
from unittest import mock

import _rl_fixtures  # noqa: F401 - the tripwire, first
import _rl_server_fixtures as fx
import rl_events
import rl_net
import rl_server
import rl_serving
import store_deadline

#: How long a refusal that reads nothing may take; far under the request timeout.
QUICK_S = 2.0
#: How often a test asks again whether a freed slot is back.
RETRY_S = 0.05


def send_or_closed(sock: socket.socket, data: bytes) -> bool:
    """Send `data`; False when the server already closed (a reset or a broken pipe)."""
    try:
        sock.sendall(data)
    except (ConnectionResetError, BrokenPipeError):
        return False
    return True


def closed_by_server(sock: socket.socket) -> bool:
    """True when a readable `sock` was closed unanswered: an end of stream or a reset.

    A server closing with dripped bytes still unread sends a reset, not an end of
    stream, so either means the connection is gone; any byte means it answered.
    """
    try:
        return sock.recv(1) == b""
    except (ConnectionResetError, ConnectionAbortedError):
        return True


def read_to_end(sock: socket.socket) -> bytes:
    """Every byte the server sends until it closes the connection."""
    chunks = []
    while chunk := sock.recv(65536):
        chunks.append(chunk)
    return b"".join(chunks)


class LimitCase(fx.ServerCase):
    def raw(self, request: bytes, *, timeout: float = fx.TIMEOUT_S) -> bytes:
        """Send `request` as is and answer every byte the server sends back."""
        with socket.create_connection(
            (fx.LOOPBACK, self.port), timeout=timeout
        ) as sock:
            sock.sendall(request)
            return read_to_end(sock)

    def status_line(self, answer: bytes) -> bytes:
        return answer.split(b"\r\n")[0]

    def open_stream(self) -> http.client.HTTPResponse:
        """A GET of /events from a home peer; the answer, its headers read."""
        self.as_peer(fx.HOME_PEER)
        connection = self.connect()
        connection.putrequest("GET", "/events", skip_host=True)
        connection.putheader("Host", f"{fx.LOCAL}:{self.port}")
        connection.endheaders()
        return connection.getresponse()

    def answers_again(self) -> bool:
        """Whether a read is answered once the held stream's slot is given back."""
        # The stream's thread sees its page gone only at a keepalive write, so poll.
        for _ in range(int(fx.TIMEOUT_S / RETRY_S)):
            try:
                return self.read("/").status == 200
            except (http.client.RemoteDisconnected, ConnectionError):
                time.sleep(RETRY_S)
        return False


class ConnectionBoundTest(LimitCase):
    def test_the_default_bound(self) -> None:
        self.assertEqual(rl_server.MAX_CONNECTIONS, 64)

    def test_past_the_bound_a_connection_is_closed_unanswered(self) -> None:
        with (
            mock.patch.object(rl_server, "MAX_CONNECTIONS", 1),
            mock.patch.object(rl_serving, "LOOPBACK_SLOTS", 0),
            mock.patch.object(rl_events, "KEEPALIVE_S", 0.02),
        ):
            self.server = self.start()
            stream = self.open_stream()
            self.assertEqual(stream.status, 200)
            with self.assertRaises((http.client.RemoteDisconnected, ConnectionError)):
                self.read("/")
            stream.close()
            self.assertTrue(self.answers_again())

    def test_a_failed_thread_start_gives_its_slot_back(self) -> None:
        with (
            mock.patch.object(rl_server, "MAX_CONNECTIONS", 1),
            mock.patch.object(rl_serving, "LOOPBACK_SLOTS", 0),
        ):
            server = rl_server.make_server(
                port=0, bind=fx.LOOPBACK, token=self.token, relay=self.relay,
                local_name=fx.LOCAL, static=self.static, log=io.StringIO(),
            )  # fmt: skip
        self.addCleanup(server.server_close)
        failing = mock.patch.object(
            socketserver.ThreadingMixIn, "process_request", side_effect=RuntimeError
        )
        with failing, self.assertRaises(RuntimeError):
            server.process_request(mock.Mock(), (fx.LOOPBACK, 0))
        self.assertEqual(server.active, 0)


class KeepAliveTest(LimitCase):
    """Off this Mac, a connection is closed after its one answer."""

    def speak_http_1_1(self, peer: str) -> None:
        # The handler speaks HTTP/1.0, which already closes; HTTP/1.1 would keep the
        # connection open, so the close must hold there too.
        self.server.RequestHandlerClass = type(
            "KeepAlivePeer",
            (fx.PeerHandler,),
            {"injected_peer": peer, "protocol_version": "HTTP/1.1"},
        )

    def two_reads(self, *, host: str) -> bytes:
        one = f"GET / HTTP/1.1\r\nHost: {host}\r\n\r\n"
        last = f"GET / HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n"
        return self.raw((one + last).encode("ascii"))

    def test_a_home_peer_s_read_closes_its_connection(self) -> None:
        self.speak_http_1_1(fx.HOME_PEER)
        answer = self.two_reads(host=f"{fx.LOCAL}:{self.port}")
        self.assertEqual(answer.count(b"HTTP/1.1 200 "), 1)

    def test_a_home_peer_s_refusal_closes_its_connection(self) -> None:
        self.speak_http_1_1(fx.HOME_PEER)
        answer = self.two_reads(host=f"rebind.invalid:{self.port}")
        self.assertEqual(answer.count(b"HTTP/1.1 403 "), 1)

    def test_a_loopback_read_may_keep_its_connection(self) -> None:
        self.speak_http_1_1(fx.LOOPBACK)
        answer = self.two_reads(host=f"{fx.LOOPBACK}:{self.port}")
        self.assertEqual(answer.count(b"HTTP/1.1 200 "), 2)


class PerPeerBoundTest(LimitCase):
    """One peer address holds at most `MAX_PER_PEER` connections at once."""

    def test_this_mac_s_page_loads_beside_held_streams(self) -> None:
        # Regression: two held streams (the page's and the Monitor's) and the page's
        # parallel reads all come from loopback; past the per-peer cap they were reset.
        self.server = self.start()
        for _ in range(2):
            self.assertEqual(self.open_stream().status, 200)
        request = (
            f"GET / HTTP/1.1\r\nHost: {fx.LOCAL}:{self.port}\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii")
        burst = [
            socket.create_connection((fx.LOOPBACK, self.port), timeout=fx.TIMEOUT_S)
            for _ in range(rl_serving.MAX_PER_PEER)
        ]
        for sock in burst:
            self.addCleanup(sock.close)
        codes = [self.status_code(sock, request) for sock in burst]
        self.assertEqual(codes, [b"200"] * len(burst))

    def status_code(self, sock: socket.socket, request: bytes) -> bytes:
        """The status code `request` gets on `sock`; empty when the server reset it."""
        try:
            answer = read_to_end(sock) if send_or_closed(sock, request) else b""
        except ConnectionResetError:
            return b""
        return self.status_line(answer)[9:12]

    def bounded(self) -> rl_server.RelayServer:
        with (
            mock.patch.object(rl_serving, "MAX_PER_PEER", 1),
            mock.patch.object(rl_serving, "LOOPBACK_SLOTS", 0),
            mock.patch.object(rl_server, "MAX_CONNECTIONS", 2),
        ):
            server = rl_server.make_server(
                port=0, bind=fx.LOOPBACK, token=self.token, relay=self.relay,
                local_name=fx.LOCAL, static=self.static, log=io.StringIO(),
            )  # fmt: skip
        self.addCleanup(server.server_close)
        return server

    def test_a_mapped_address_counts_as_the_ipv4_it_wraps(self) -> None:
        server = self.bounded()
        started = mock.patch.object(socketserver.ThreadingMixIn, "process_request")
        with started as handed, mock.patch.object(server, "shutdown_request") as shut:
            server.process_request(mock.Mock(), ("::ffff:" + fx.OUTSIDE_PEER, 0))
            server.process_request(mock.Mock(), (fx.OUTSIDE_PEER, 0, 0, 0))
        self.assertEqual(handed.call_count, 1)
        shut.assert_called_once()
        self.assertEqual(server.peers, {fx.OUTSIDE_PEER: 1})
        # The refused one gave its global slot back; only the first still holds one.
        self.assertEqual(server.active, 1)

    def test_a_failed_thread_start_gives_the_peer_s_place_back(self) -> None:
        server = self.bounded()
        failing = mock.patch.object(
            socketserver.ThreadingMixIn, "process_request", side_effect=RuntimeError
        )
        with failing, self.assertRaises(RuntimeError):
            server.process_request(mock.Mock(), (fx.OUTSIDE_PEER, 0))
        self.assertEqual(server.peers, {})

    def test_a_finished_thread_gives_the_peer_s_place_back(self) -> None:
        server = self.bounded()
        handled = mock.patch.object(
            socketserver.ThreadingMixIn, "process_request_thread"
        )
        with mock.patch.object(socketserver.ThreadingMixIn, "process_request"):
            server.process_request(mock.Mock(), (fx.OUTSIDE_PEER, 0))
        self.assertEqual(server.peers, {fx.OUTSIDE_PEER: 1})
        with handled:
            server.process_request_thread(mock.Mock(), (fx.OUTSIDE_PEER, 0))
        self.assertEqual(server.peers, {})


class LoopbackSlotsTest(LimitCase):
    """A few slots stay for this Mac, so a flood from the network cannot block a write."""

    def bounded(self) -> rl_server.RelayServer:
        with (
            mock.patch.object(rl_serving, "LOOPBACK_SLOTS", 1),
            mock.patch.object(rl_server, "MAX_CONNECTIONS", 3),
        ):
            server = rl_server.make_server(
                port=0, bind=fx.LOOPBACK, token=self.token, relay=self.relay,
                local_name=fx.LOCAL, static=self.static, log=io.StringIO(),
            )  # fmt: skip
        self.addCleanup(server.server_close)
        return server

    def test_the_default_reserve(self) -> None:
        self.assertEqual(rl_serving.LOOPBACK_SLOTS, 4)
        self.assertLess(rl_serving.LOOPBACK_SLOTS, rl_server.MAX_CONNECTIONS)

    def test_a_network_flood_leaves_the_reserved_slots_to_loopback(self) -> None:
        server = self.bounded()
        flood = [str(rl_net.HOME_NETWORKS[2].network_address + n) for n in (1, 2, 3)]
        started = mock.patch.object(socketserver.ThreadingMixIn, "process_request")
        with started as handed, mock.patch.object(server, "shutdown_request") as shut:
            for peer in flood:
                server.process_request(mock.Mock(), (peer, 0))
            self.assertEqual((handed.call_count, shut.call_count), (2, 1))
            server.process_request(mock.Mock(), (fx.LOOPBACK, 0))
            self.assertEqual((handed.call_count, shut.call_count), (3, 1))
            server.process_request(mock.Mock(), ("::1", 0, 0, 0))
            self.assertEqual((handed.call_count, shut.call_count), (3, 2))
        self.assertEqual(server.active, 3)

    def test_a_reserve_as_big_as_the_bound_is_refused(self) -> None:
        with (
            mock.patch.object(rl_serving, "LOOPBACK_SLOTS", 2),
            mock.patch.object(rl_server, "MAX_CONNECTIONS", 2),
            self.assertRaises(ValueError),
        ):
            rl_server.make_server(
                port=0, bind=fx.LOOPBACK, token=self.token, relay=self.relay,
                local_name=fx.LOCAL, static=self.static, log=io.StringIO(),
            )  # fmt: skip


#: How long the drip test lets a client send its headers; far under the read timeout.
SHORT_DEADLINE_S = 0.3
#: The gap between two dripped bytes, well under the deadline so each read succeeds.
DRIP_S = 0.05
#: How long the late-closing server waits, a few drips, so bytes arrive it never reads.
LATE_CLOSE_S = 0.12


class HeaderDeadlineTest(LimitCase):
    """The request line and headers must all arrive within one deadline."""

    def test_the_default_deadline_is_under_the_read_timeout(self) -> None:
        self.assertLess(store_deadline.HEADER_DEADLINE_S, rl_server.REQUEST_TIMEOUT_S)

    def drip_until_closed(self) -> None:
        """Drip a header a byte at a time; pass once the server closes it, unanswered."""
        self.as_peer(fx.HOME_PEER)
        with (
            mock.patch.object(store_deadline, "HEADER_DEADLINE_S", SHORT_DEADLINE_S),
            socket.create_connection((fx.LOOPBACK, self.port), timeout=QUICK_S) as sock,
        ):
            sock.sendall(b"GET / HTTP/1.0\r\nX-Drip: ")
            started, closed = time.monotonic(), False
            while not closed and time.monotonic() - started < QUICK_S:
                if select.select([sock], [], [], DRIP_S)[0]:
                    closed = closed_by_server(sock)
                else:
                    closed = not send_or_closed(sock, b"a")
            self.assertTrue(closed, "a dripping client held its slot past the deadline")
            self.assertLess(time.monotonic() - started, QUICK_S)

    def test_a_client_dripping_its_headers_is_closed_at_the_deadline(self) -> None:
        # Regression: each byte reset the per-read timeout, so a drip held its slot.
        self.drip_until_closed()

    def test_a_drip_closed_with_bytes_unread_still_reads_as_closed(self) -> None:
        # Regression: bytes dripped after the server's last read are unread when it
        # closes, and the kernel answers that close with a reset rather than an end of
        # stream. Closing late makes that certain; either is a close.
        close = rl_server.RelayServer.shutdown_request

        def close_late(server: rl_server.RelayServer, request: socket.socket) -> None:
            time.sleep(LATE_CLOSE_S)
            close(server, request)

        with mock.patch.object(rl_server.RelayServer, "shutdown_request", close_late):
            self.drip_until_closed()

    def test_a_prompt_request_is_answered_and_its_body_still_read(self) -> None:
        with mock.patch.object(store_deadline, "HEADER_DEADLINE_S", SHORT_DEADLINE_S):
            self.assertEqual(self.read("/").status, 200)
            self.assertEqual(self.submit(self.body(self.track())).status, 200)

    def test_the_deadline_is_lifted_once_the_headers_are_in(self) -> None:
        # A stream outlives the deadline: its writes keep the full timeout.
        with mock.patch.object(store_deadline, "HEADER_DEADLINE_S", SHORT_DEADLINE_S):
            stream = self.open_stream()
            self.assertEqual(stream.status, 200)
            self.assertEqual(stream.readline(), b"event: build\n")
            for _ in range(5):
                stream.readline()  # the build frame's rest, then the first view's frame
            # Past the deadline the stream is neither closed nor sent anything.
            quiet = select.select([stream.fp], [], [], SHORT_DEADLINE_S * 2)[0]
            self.assertEqual(quiet, [])
            self.assertEqual(self.submit(self.body(self.track())).status, 200)
            self.assertEqual(stream.readline(), b"event: now\n")
            stream.close()


class HeaderParseFailureTest(unittest.TestCase):
    """A header parse that raises still lifts the deadline, as one that returns does."""

    def test_a_header_read_that_raises_still_lifts_the_deadline(self) -> None:
        # Regression (listensmith 19): the lift ran only after a parse that returned, so
        # a header read past the deadline left it set on the connection.
        handler = object.__new__(rl_server.RelayHandler)
        handler.reader = mock.Mock()
        vars(handler)["raw_requestline"] = b"GET / HTTP/1.1\r\n"  # typeshed omits it
        failure = TimeoutError("the request's headers took too long")
        with (
            mock.patch.object(
                http.server.BaseHTTPRequestHandler, "parse_request", side_effect=failure
            ),
            self.assertRaises(TimeoutError),
        ):
            handler.parse_request()
        handler.reader.lift.assert_called_once_with()


class RefusalReadsNothingTest(LimitCase):
    def head(self, *, host: str) -> bytes:
        """A submit whose 100-byte body is promised and never sent."""
        return (
            f"POST {rl_server.SUBMIT_PATH} HTTP/1.1\r\nHost: {host}\r\n"
            f"Authorization: Token {self.token}\r\nContent-Length: 100\r\n\r\n"
        ).encode("ascii")

    def test_a_peer_refusal_answers_without_waiting_for_the_body(self) -> None:
        self.as_peer(fx.HOME_PEER)
        answer = self.raw(self.head(host=f"{fx.LOOPBACK}:{self.port}"), timeout=QUICK_S)
        self.assertIn(b" 403 ", self.status_line(answer))

    def test_a_host_refusal_still_reads_the_body_first(self) -> None:
        self.as_peer(fx.LOOPBACK)
        request = self.head(host=f"{fx.LOCAL}:{self.port}") + b" " * 100
        answer = self.raw(request)
        self.assertIn(b" 403 ", self.status_line(answer))
        self.assertIn(b"loopback origin", answer)


class RequestShapeTest(LimitCase):
    def test_http_0_9_is_400_with_the_headers(self) -> None:
        for request in (b"GET /\r\n", b"POST /\r\n"):
            with self.subTest(request=request):
                answer = self.raw(request)
                self.assertIn(b" 400 ", self.status_line(answer))
                self.assertIn(b"X-Content-Type-Options: nosniff", answer)
                self.assertIn(b"Content-Security-Policy: default-src 'self'", answer)
                self.assertNotIn(b"<!doctype", answer.lower())

    def test_an_error_left_at_http_0_9_still_carries_the_headers(self) -> None:
        # Driven directly: 3.14's own parse clears the version first, so only this
        # reaches the branch on Python 3.14.
        handler = rl_server.RelayHandler.__new__(rl_server.RelayHandler)
        handler.server = self.server
        handler.client_address = (fx.LOOPBACK, 0)
        handler.command = ""
        handler.wfile = io.BytesIO()
        handler.request_version = "HTTP/0.9"
        handler.send_error(505)
        answer = handler.wfile.getvalue()
        self.assertTrue(answer.startswith(b"HTTP/1.0 505 "), answer)
        self.assertIn(b"X-Content-Type-Options: nosniff", answer)

    def test_a_read_with_no_host_is_403(self) -> None:
        self.as_peer(fx.HOME_PEER)
        answer = self.raw(b"GET / HTTP/1.0\r\n\r\n")
        self.assertIn(b" 403 ", self.status_line(answer))

    def test_a_read_with_two_hosts_is_403_as_an_unknown_host(self) -> None:
        self.as_peer(fx.HOME_PEER)
        host = f"{fx.LOCAL}:{self.port}"
        answer = self.raw(
            f"GET / HTTP/1.1\r\nHost: {host}\r\nHost: {host}\r\n\r\n".encode("ascii")
        )
        self.assertIn(b" 403 ", self.status_line(answer))
        self.assertIn(rl_net.UNKNOWN_HOST.encode("ascii"), answer)

    def test_a_write_with_two_hosts_is_403_as_a_read_is(self) -> None:
        # The write once checked only the first `Host`, so a second could disagree.
        self.as_peer(fx.LOOPBACK)
        body = self.body(self.track())
        good, other = f"{fx.LOOPBACK}:{self.port}", f"{fx.LOCAL}:{self.port}"
        for hosts in ((good, good), (good, other)):
            with self.subTest(hosts=hosts):
                head = (
                    f"POST {rl_server.SUBMIT_PATH} HTTP/1.0\r\nHost: {hosts[0]}\r\n"
                    f"Host: {hosts[1]}\r\nAuthorization: Token {self.token}\r\n"
                    f"Content-Length: {len(body)}\r\n\r\n"
                )
                answer = self.raw(head.encode("ascii") + body)
                self.assertIn(b" 403 ", self.status_line(answer))
                self.assertIn(b"loopback origin", answer)

    def test_localhost_reads_from_the_mac_only(self) -> None:
        self.as_peer(fx.LOOPBACK)
        host = f"localhost:{self.port}"
        self.assertEqual(self.call("GET", "/", host=host).status, 200)
        self.as_peer(fx.HOME_PEER)
        answer = self.call("GET", "/", host=host)
        self.assertEqual(answer.status, 403)
        self.assertEqual(answer.json()["error"], rl_net.UNKNOWN_HOST)

    def test_a_mapped_public_peer_is_403(self) -> None:
        self.assertEqual(self.read("/", peer="::ffff:" + fx.OUTSIDE_PEER).status, 403)


class TokenTest(LimitCase):
    def test_an_empty_or_non_ascii_token_is_refused(self) -> None:
        for token in ("", "été"):
            with self.subTest(token=token), self.assertRaises(ValueError):
                rl_server.make_server(
                    port=0, bind=fx.LOOPBACK, token=token, relay=self.relay,
                    local_name=fx.LOCAL, static=self.static, log=io.StringIO(),
                )  # fmt: skip


class SlowPageTest(LimitCase):
    def test_an_unread_stream_holds_up_no_other(self) -> None:
        stalled = self.open_stream()
        self.assertEqual(stalled.status, 200)  # its frames are never read
        live = self.open_stream()
        for _ in range(6):
            live.readline()  # the build frame, then the first view, each three lines
        self.assertEqual(self.submit(self.body(self.track())).status, 200)
        self.assertEqual(live.readline(), b"event: now\n")
        self.assertIn(b'"state":"playing"', live.readline())


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
