"""`store_server` against hostile request shapes: targets, lengths, stalls, and log text.

Each test drives a real server through `test_store_server.ServerCase`, mostly over a raw
socket, because the shapes under test are ones `http.client` refuses to send. Its
`tearDown` still proves no token, listen content, or finding message reached the log.
"""

from __future__ import annotations

import io
import socket
import socketserver
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_fixtures as fixtures  # noqa: E402, F401 - the suite's bootstrap
import store_server  # noqa: E402 - on sys.path once fixtures is imported
from test_store_server import SAMPLE, ServerCase  # noqa: E402 - the shared server

#: The shortest stall the timeout test waits out.
SHORT_TIMEOUT_S = 0.2
#: The longest wait for stalled handlers to give their slots back once closed.
FREED_WAIT_S = 10.0
#: The terminal escape a client could try to plant in the launchd log.
ESCAPE = "\x1b[2J"


class RawCase(ServerCase):
    """A running server, spoken to in raw bytes."""

    def raw(self, request: bytes, *, end: bool = True) -> bytes:
        """Send `request`, optionally half-close, and answer every byte the server sends."""
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as sock:
            sock.sendall(request)
            if end:
                sock.shutdown(socket.SHUT_WR)
            return sock.makefile("rb").read()

    def request(self, method: str, target: str, *headers: str) -> bytes:
        """A request line, this server's Host, the `headers` given, and a blank line."""
        lines = [f"{method} {target} HTTP/1.1", f"Host: 127.0.0.1:{self.port}"]
        return ("\r\n".join([*lines, *headers]) + "\r\n\r\n").encode("latin-1")

    def status_of(self, answer: bytes) -> int:
        """The status code on an answer's first line."""
        return int(answer.split(b" ", 2)[1])


class TargetTest(RawCase):
    """Only an origin-form target (one leading `/`) is routed; nothing makes it raise."""

    def test_an_unparseable_target_is_400_not_a_dropped_connection(self) -> None:
        answer = self.raw(self.request("GET", "//[abc"))
        self.assertEqual(self.status_of(answer), 400)
        self.assertIn("GET", self.log.getvalue())

    def test_a_network_path_target_is_400(self) -> None:
        token = f"Authorization: Token {self.token}"
        answer = self.raw(self.request("POST", "//evil/1/submit-listens", token))
        self.assertEqual(self.status_of(answer), 400)

    def test_an_absolute_target_is_400(self) -> None:
        answer = self.raw(self.request("GET", "http://127.0.0.1/1/validate-token"))
        self.assertEqual(self.status_of(answer), 400)

    def test_a_fragment_is_not_routed(self) -> None:
        token = f"Authorization: Token {self.token}"
        answer = self.raw(self.request("GET", "/1/validate-token#x", token))
        self.assertEqual(self.status_of(answer), 200)


class LengthTest(RawCase):
    """A length past any number the cap allows is 413, however many digits it has."""

    def test_a_five_thousand_digit_length_is_413(self) -> None:
        length = "Content-Length: " + "9" * 5000
        answer = self.raw(self.request("POST", store_server.SUBMIT_PATH, length))
        self.assertEqual(self.status_of(answer), 413)

    def test_a_413_closes_the_connection(self) -> None:
        length = f"Content-Length: {store_server.MAX_BODY_BYTES + 1}"
        head = self.request("POST", store_server.SUBMIT_PATH, length)
        # No half-close: the answer ends only because the server closes the socket.
        answer = self.raw(head + b"x" * 64, end=False)
        self.assertEqual(self.status_of(answer), 413)
        self.assertIn(b"Connection: close", answer)

    def test_a_short_body_400_closes_the_connection(self) -> None:
        token = f"Authorization: Token {self.token}"
        length = "Content-Length: 100"
        head = self.request("POST", store_server.SUBMIT_PATH, token, length)
        answer = self.raw(head + b"{}")
        self.assertEqual(self.status_of(answer), 400)
        self.assertIn(b"Connection: close", answer)

    def test_a_bad_length_400_closes_the_connection(self) -> None:
        chunked = "Transfer-Encoding: chunked"
        answer = self.raw(self.request("POST", store_server.SUBMIT_PATH, chunked))
        self.assertEqual(self.status_of(answer), 400)
        self.assertIn(b"Connection: close", answer)


class HostCountTest(RawCase):
    """Exactly one Host is routed, as in the relay; a second, or none, is 403."""

    def test_a_second_host_after_this_servers_is_403_on_a_read_and_a_write(
        self,
    ) -> None:
        # Each request is one this server answers 200 with its own Host alone; the second
        # is foreign, or this server's own again, which the relay refuses as well.
        token = f"Authorization: Token {self.token}"
        length = f"Content-Length: {len(SAMPLE)}"
        for second in ("Host: example.invalid", f"Host: 127.0.0.1:{self.port}"):
            for method, path, extra, body in (
                ("GET", store_server.VALIDATE_PATH, (), b""),
                ("POST", store_server.SUBMIT_PATH, (length,), SAMPLE),
            ):
                with self.subTest(method=method, second=second):
                    head = self.request(method, path, second, token, *extra)
                    self.assertEqual(self.status_of(self.raw(head + body)), 403)

    def test_no_host_is_403_on_either_version(self) -> None:
        token = f"Authorization: Token {self.token}"
        for version in ("HTTP/1.0", "HTTP/1.1"):
            with self.subTest(version=version):
                head = f"GET {store_server.VALIDATE_PATH} {version}\r\n{token}\r\n\r\n"
                answer = self.raw(head.encode("latin-1"))
                self.assertEqual(self.status_of(answer), 403)


class TokenShapeTest(RawCase):
    """A body is read before the token check only under a token-shaped `Authorization`."""

    def short_body(self, authorization: str) -> bytes:
        """A submit declaring 100 bytes and sending 2, under `authorization`."""
        head = self.request(
            "POST",
            store_server.SUBMIT_PATH,
            f"Authorization: {authorization}",
            "Content-Length: 100",
        )
        return self.raw(head + b"{}")

    def test_a_malformed_token_is_401_without_reading_the_body(self) -> None:
        for authorization in ("Token x", "Bearer " + "f" * 64, "Token " + "F" * 64):
            with self.subTest(authorization=authorization):
                answer = self.short_body(authorization)
                # A 400 would mean the body was read (and found short) first.
                self.assertEqual(self.status_of(answer), 401)
                self.assertIn(b"Connection: close", answer)

    def test_no_authorization_is_401_without_reading_the_body(self) -> None:
        head = self.request("POST", store_server.SUBMIT_PATH, "Content-Length: 100")
        answer = self.raw(head + b"{}")
        self.assertEqual(self.status_of(answer), 401)
        self.assertIn(b"Connection: close", answer)

    def test_a_well_shaped_wrong_token_reads_the_body_first(self) -> None:
        # Read first so a client holding a stale token reliably sees its 401 rather
        # than a reset over unread bytes; here the read finds the body short.
        answer = self.short_body("Token " + "f" * 64)
        self.assertEqual(self.status_of(answer), 400)

    def test_both_token_checks_state_one_whitespace_rule(self) -> None:
        # Regression: the validate path stripped the token and the submit path's shape
        # gate did not, so one header was valid on one path and refused on the other.
        valid = {f"Token {self.token} ": True, f"Token  {self.token}": False}
        for authorization, accepted in valid.items():
            with self.subTest(authorization=authorization):
                header = {"Authorization": authorization}
                _, _, answer = self.call(
                    "GET", store_server.VALIDATE_PATH, None, header
                )
                self.assertIs(answer["valid"], accepted)
                status, _ = self.submit(SAMPLE, token=authorization[len("Token ") :])
                self.assertEqual(status, 200 if accepted else 401)


class CountingSlots(threading.BoundedSemaphore):
    """A semaphore that sets `all_back` once as many slots came back as it holds.

    Handler threads release concurrently, so the count is kept under its own lock: a
    lost update would leave `all_back` unset and fail the test for no fault of the server.
    """

    def __init__(self, value: int) -> None:
        super().__init__(value)
        self.size, self.returned = value, 0
        self.all_back = threading.Event()
        self.count_lock = threading.Lock()

    def release(self, n: int = 1) -> None:
        """Give `n` slots back, counting them."""
        super().release(n)
        with self.count_lock:
            self.returned += n
            if self.returned >= self.size:
                self.all_back.set()


class BusyTest(RawCase):
    """Past `MAX_HANDLERS` open requests, a new connection is answered 503 and closed."""

    def stall(self) -> socket.socket:
        """A connection that sends nothing, holding one handler until it is closed."""
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        self.addCleanup(sock.close)
        return sock

    def test_one_past_the_cap_is_503_and_a_freed_slot_serves_again(self) -> None:
        slots = CountingSlots(store_server.MAX_HANDLERS)
        self.server.handler_slots = slots
        stalled = [self.stall() for _ in range(store_server.MAX_HANDLERS)]
        answer = self.raw(b"", end=False)
        self.assertEqual(self.status_of(answer), 503)
        self.assertIn(b"Connection: close", answer)
        self.assertIn(b"X-Content-Type-Options: nosniff", answer)
        self.assertTrue(answer.endswith(b'{"code": 503, "error": "server busy"}'))
        self.assertIn("busy 503", self.log.getvalue())
        for sock in stalled:
            sock.close()
        self.assertTrue(slots.all_back.wait(FREED_WAIT_S), "the slots never came back")
        token = f"Authorization: Token {self.token}"
        answer = self.raw(self.request("GET", store_server.VALIDATE_PATH, token))
        self.assertEqual(self.status_of(answer), 200)

    def test_the_cap_is_ample_for_the_one_local_client(self) -> None:
        self.assertGreaterEqual(store_server.MAX_HANDLERS, 8)

    def test_the_listen_backlog_holds_a_burst_up_to_the_cap(self) -> None:
        # Regression: socketserver's backlog of 5 reset a burst of connections the
        # handler cap would have served, which also made the busy test flaky.
        self.assertGreater(self.server.request_queue_size, store_server.MAX_HANDLERS)

    def test_a_thread_that_cannot_start_gives_its_slot_back(self) -> None:
        start = mock.patch.object(
            socketserver.ThreadingMixIn,
            "process_request",
            side_effect=RuntimeError("invented"),
        )
        left, right = socket.socketpair()
        self.addCleanup(right.close)
        with start, self.assertRaises(RuntimeError):
            self.server.process_request(left, ("127.0.0.1", 0))
        left.close()
        slots = self.server.handler_slots
        taken = [
            slots.acquire(blocking=False) for _ in range(store_server.MAX_HANDLERS)
        ]
        self.assertTrue(all(taken), "a slot was lost")
        for _ in taken:
            slots.release()

    def test_a_busy_answer_the_client_cannot_take_logs_its_type(self) -> None:
        refused = mock.create_autospec(socket.socket, instance=True)
        refused.sendall.side_effect = BrokenPipeError("invented")
        self.server.refuse_busy(refused)
        self.assertEqual(self.log.getvalue(), "client gone BrokenPipeError\n")
        refused.close.assert_called_once_with()


class TransferEncodingTest(RawCase):
    """A `Transfer-Encoding` header is refused even beside a valid `Content-Length`."""

    def test_chunked_beside_a_length_is_400_and_closes(self) -> None:
        headers = ("Transfer-Encoding: chunked", "Content-Length: 2")
        head = self.request("POST", store_server.SUBMIT_PATH, *headers)
        answer = self.raw(head + b"{}")
        self.assertEqual(self.status_of(answer), 400)
        self.assertIn(b"Connection: close", answer)
        self.assertNotIn(b"chunked", answer.split(b"\r\n\r\n", 1)[1])


class RequestLineTest(RawCase):
    """HTTP/0.9 is refused, and a protocol error carries its headers on any Python."""

    def test_an_http_0_9_request_is_400_with_the_headers(self) -> None:
        for method in ("GET", "POST"):
            with self.subTest(method=method):
                answer = self.raw(f"{method} {store_server.VALIDATE_PATH}\r\n".encode())
                self.assertTrue(answer.startswith(b"HTTP/1.0 400 "), answer)
                self.assertIn(b"Content-Type: application/json", answer)
                self.assertIn(b"X-Content-Type-Options: nosniff", answer)

    def test_an_error_left_at_http_0_9_still_carries_the_headers(self) -> None:
        # Driven directly: 3.14's own parse clears the version first, so on 3.14 only
        # this reaches the branch.
        handler = store_server.StoreHandler.__new__(store_server.StoreHandler)
        handler.server = self.server
        handler.wfile = io.BytesIO()
        handler.request_version = "HTTP/0.9"
        handler.send_error(505)
        answer = handler.wfile.getvalue()
        self.assertTrue(answer.startswith(b"HTTP/1.0 505 "), answer)
        self.assertIn(b"Content-Type: application/json", answer)


class TimeoutTest(RawCase):
    """A client that connects and sends nothing is dropped once the timeout passes."""

    def test_a_silent_client_is_closed(self) -> None:
        original = store_server.StoreHandler.timeout
        store_server.StoreHandler.timeout = SHORT_TIMEOUT_S
        self.addCleanup(setattr, store_server.StoreHandler, "timeout", original)
        answer = self.raw(b"", end=False)
        self.assertEqual(answer, b"")
        self.assertEqual(self.log.getvalue(), "")


class ServerHeaderTest(RawCase):
    """The `Server` header names the store, never the Python version."""

    def test_the_server_header_holds_no_python_version(self) -> None:
        _, headers, _ = self.call("GET", "/nowhere")
        self.assertEqual(headers["Server"], "listensmith-store")


class LogLineTest(RawCase):
    """The log line names a known route or `<other>`, and a fixed word for the method."""

    def test_an_unknown_path_is_logged_as_other(self) -> None:
        self.raw(self.request("GET", "/x" + ESCAPE))
        (line,) = self.log.getvalue().splitlines()
        self.assertEqual(line, "GET <other> 404")

    def test_an_over_long_path_is_not_logged(self) -> None:
        self.raw(self.request("GET", "/" + "a" * 60_000))
        (line,) = self.log.getvalue().splitlines()
        self.assertNotIn("aaa", line)

    def test_a_known_route_is_logged_without_its_query(self) -> None:
        token = f"Authorization: Token {self.token}"
        self.raw(self.request("GET", store_server.VALIDATE_PATH + "?t=1", token))
        self.assertEqual(self.log.getvalue(), "GET /1/validate-token 200\n")

    def test_a_post_is_logged_as_post(self) -> None:
        self.raw(self.request("POST", "/x", "Content-Length: 0"))
        self.assertEqual(self.log.getvalue(), "POST <other> 404\n")

    def test_an_odd_method_is_logged_as_other(self) -> None:
        self.raw(self.request("PUT", store_server.SUBMIT_PATH))
        self.assertEqual(self.log.getvalue(), "<other> /1/submit-listens 405\n")

    def test_a_lowercase_method_is_logged_as_other(self) -> None:
        self.raw(self.request("get", store_server.VALIDATE_PATH))
        self.assertEqual(self.log.getvalue(), "<other> /1/validate-token 405\n")

    def test_a_method_with_control_bytes_is_logged_as_other(self) -> None:
        self.raw(self.request("G" + ESCAPE + "ET", "/x"))
        self.assertEqual(self.log.getvalue(), "<other> <other> 404\n")

    def test_a_non_ascii_method_is_logged_as_other(self) -> None:
        self.raw(self.request("G\u00c9T", "/x"))
        self.assertEqual(self.log.getvalue(), "<other> <other> 404\n")

    def test_an_over_long_method_is_logged_as_other(self) -> None:
        self.raw(self.request("G" + "E" * 60_000, "/x"))
        self.assertEqual(self.log.getvalue(), "<other> <other> 404\n")


class OneAnswerPerConnectionTest(RawCase):
    """The store answers once per connection (HTTP/1.0), even to a keep-alive request.

    That is what keeps an unread body from parsing as a next request: `read_body` runs
    for a submit alone, so a body declared on any other route is never read. A switch to
    HTTP/1.1 must also close after any declared body it did not read.
    """

    WHY = (
        "the store must answer once per connection (HTTP/1.0) so an unread body never "
        "parses as a next request; an HTTP/1.1 switch must also close after any declared "
        "body it did not read"
    )

    def answers(self, request: bytes) -> int:
        """How many answers `request` receives on one connection, read until EOF.

        Counted by status-line prefix, since a second answer starts right after the first
        body, not after a CRLF. The half-close lets an HTTP/1.1 server end the connection
        after its last answer, so a broken pin fails on the count, not a socket timeout.
        """
        return self.raw(request).count(b"HTTP/1.")

    def keep_alive(self, target: str, *headers: str) -> bytes:
        """A request to `target` that asks for keep-alive, with this server's token."""
        token = f"Authorization: Token {self.token}"
        return self.request("GET", target, token, "Connection: keep-alive", *headers)

    def test_a_plain_get_is_answered_once(self) -> None:
        second = self.keep_alive("/second")
        count = self.answers(self.keep_alive(store_server.VALIDATE_PATH) + second)
        self.assertEqual(count, 1, self.WHY)

    def test_an_unread_body_never_parses_as_a_next_request(self) -> None:
        body = self.keep_alive("/second")
        length = f"Content-Length: {len(body)}"
        count = self.answers(self.keep_alive(store_server.VALIDATE_PATH, length) + body)
        self.assertEqual(count, 1, self.WHY)

    def test_early_errors_before_body_read_send_connection_close(self) -> None:
        # Early 400/403/404/405 replies return before reading any request body; under
        # HTTP/1.1 keep-alive, each must send Connection: close and close the socket so
        # an unread body cannot be parsed as a second request.
        smuggled = self.keep_alive(store_server.VALIDATE_PATH)
        length = f"Content-Length: {len(smuggled)}"
        cases = (
            (400, self.request("POST", "//evil/1/submit-listens", length)),
            (
                403,
                (
                    f"POST {store_server.SUBMIT_PATH} HTTP/1.1\r\n"
                    f"Host: example.invalid\r\n{length}\r\n\r\n"
                ).encode("latin-1"),
            ),
            (404, self.request("POST", "/unknown", length)),
            (405, self.request("POST", store_server.VALIDATE_PATH, length)),
            (405, self.request("PUT", store_server.SUBMIT_PATH, length)),
        )
        with mock.patch.object(
            store_server.StoreHandler, "protocol_version", "HTTP/1.1"
        ):
            for expected_status, head in cases:
                first_line = head.split(b"\r\n", 1)[0]
                with self.subTest(status=expected_status, head=first_line):
                    answer = self.raw(head + smuggled, end=False)
                    self.assertEqual(self.status_of(answer), expected_status)
                    self.assertEqual(answer.count(b"HTTP/1."), 1, self.WHY)
                    self.assertIn(b"Connection: close", answer)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
