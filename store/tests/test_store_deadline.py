"""`store_deadline`: the request line and headers must arrive within `HEADER_DEADLINE_S`.

The live tests drive a real server through `test_store_server_hardening.RawCase`, over a
raw socket, since a dripping client is a shape `http.client` will not send; the unit tests
drive `DeadlineReader` over a fake connection with a faked clock.
"""

from __future__ import annotations

import http.server
import select
import socket
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_fixtures as fixtures  # noqa: E402, F401 - the suite's bootstrap
import store_deadline  # noqa: E402 - on sys.path once fixtures is imported
import store_server  # noqa: E402 - on sys.path once fixtures is imported
from test_store_server import SAMPLE  # noqa: E402 - the shared listen
from test_store_server_hardening import RawCase  # noqa: E402 - the raw-socket server

#: The deadline as shipped, read before any test patches it.
DEFAULT_DEADLINE_S = store_deadline.HEADER_DEADLINE_S

#: How long the drip test lets a client send its headers; far under the read timeout.
SHORT_DEADLINE_S = 0.3
#: The gap between two dripped bytes, well under the deadline so each read succeeds.
DRIP_S = 0.05
#: How long the drip test keeps dripping before it calls the connection held.
DRIP_LIMIT_S = 5.0


#: How long the lift test waits between headers and body; well past the short deadline.
LIFT_WAIT_S = 3 * SHORT_DEADLINE_S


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
    stream, so either means the connection is gone.
    """
    try:
        return sock.recv(1) == b""
    except ConnectionResetError:
        return True


class HeaderDeadlineTest(RawCase):
    """The request line and headers must all arrive within `HEADER_DEADLINE_S`."""

    def setUp(self) -> None:
        super().setUp()
        patch = mock.patch.object(store_deadline, "HEADER_DEADLINE_S", SHORT_DEADLINE_S)
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_default_deadline_is_under_the_read_timeout(self) -> None:
        self.assertLess(DEFAULT_DEADLINE_S, store_server.REQUEST_TIMEOUT_S)

    def test_a_client_dripping_its_headers_is_closed_at_the_deadline(self) -> None:
        # Regression: each byte reset the per-read timeout, so one byte per timeout
        # held a handler slot for good.
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as sock:
            sock.sendall(b"GET / HTTP/1.0\r\nX-Drip: ")
            started, closed = time.monotonic(), False
            while not closed and time.monotonic() - started < DRIP_LIMIT_S:
                if select.select([sock], [], [], DRIP_S)[0]:
                    closed = closed_by_server(sock)
                else:
                    closed = not send_or_closed(sock, b"a")
        self.assertTrue(closed, "a dripping client held its slot past the deadline")
        self.assertEqual(self.log.getvalue(), "")

    def test_a_body_sent_after_the_deadline_is_still_read(self) -> None:
        # The deadline covers the request line and headers only: once they are in, it
        # lifts, so a body arriving later keeps the full per-read timeout.
        body = SAMPLE
        head = self.request(
            "POST",
            store_server.SUBMIT_PATH,
            f"Authorization: Token {self.token}",
            f"Content-Length: {len(body)}",
        )
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as sock:
            sock.sendall(head)
            # Waiting on the socket, not sleeping: a close inside the wait would show here.
            readable = select.select([sock], [], [], LIFT_WAIT_S)[0]
            self.assertEqual(readable, [], "the server closed before the body was sent")
            sock.sendall(body)
            sock.shutdown(socket.SHUT_WR)
            answer = sock.makefile("rb").read()
        self.assertEqual(self.status_of(answer), 200)

    def test_a_prompt_request_is_answered_and_its_body_still_read(self) -> None:
        status, _, _ = self.call("GET", store_server.VALIDATE_PATH)
        self.assertEqual(status, 200)
        self.assertEqual(self.submit(SAMPLE)[0], 200)


class FakeConnection:
    """A connection that records each timeout it is given and receives `data` once."""

    def __init__(self, data: bytes) -> None:
        self.data = data
        self.timeouts: list[float | None] = []

    def settimeout(self, timeout: float | None) -> None:
        self.timeouts.append(timeout)

    def recv_into(self, buffer: memoryview) -> int:
        size = len(self.data)
        buffer[:size] = self.data
        self.data = b""
        return size


class DeadlineReaderTest(unittest.TestCase):
    """Each read waits no longer than the deadline leaves, and lifting restores it."""

    def reader(
        self, timeout: float | None
    ) -> tuple[store_deadline.DeadlineReader, FakeConnection]:
        fake = FakeConnection(b"GET")
        reader = store_deadline.DeadlineReader(fake, timeout)  # type: ignore[arg-type]  # a fake
        return reader, fake

    def test_with_no_deadline_each_read_waits_the_timeout(self) -> None:
        reader, fake = self.reader(30.0)
        self.assertTrue(reader.readable())
        self.assertEqual(reader.read(8), b"GET")
        self.assertEqual(fake.timeouts, [30.0])

    def test_a_deadline_shortens_the_wait(self) -> None:
        reader, fake = self.reader(30.0)
        with mock.patch.object(store_deadline.time, "monotonic", return_value=100.0):
            reader.deadline = 102.5
            reader.read(8)
        self.assertEqual(fake.timeouts, [2.5])

    def test_a_deadline_bounds_a_read_with_no_timeout(self) -> None:
        reader, fake = self.reader(None)
        with mock.patch.object(store_deadline.time, "monotonic", return_value=100.0):
            reader.deadline = 101.0
            reader.read(8)
        self.assertEqual(fake.timeouts, [1.0])

    def test_a_read_past_the_deadline_raises_unread(self) -> None:
        reader, fake = self.reader(30.0)
        reader.deadline = 0.0
        with self.assertRaises(TimeoutError):
            reader.read(8)
        self.assertEqual((fake.timeouts, fake.data), ([], b"GET"))

    def test_lifting_restores_the_full_timeout(self) -> None:
        reader, fake = self.reader(30.0)
        reader.deadline = 0.0
        reader.lift()
        self.assertIsNone(reader.deadline)
        self.assertEqual(fake.timeouts, [30.0])
        self.assertEqual(reader.read(8), b"GET")


class HeaderParseFailureTest(unittest.TestCase):
    """A header parse that raises still lifts the deadline, as one that returns does."""

    def test_a_header_parse_that_raises_still_lifts_the_deadline(self) -> None:
        # The lift sits in a `finally`: a header read past the deadline raises out of
        # the base parse, and the deadline must not stay set on the connection.
        handler = object.__new__(store_deadline.DeadlineHandler)
        handler.reader = mock.Mock()
        failure = TimeoutError("the request's headers took too long")
        base_parse = mock.patch.object(
            http.server.BaseHTTPRequestHandler, "parse_request", side_effect=failure
        )
        with base_parse, self.assertRaises(TimeoutError):
            handler.parse_request()
        handler.reader.lift.assert_called_once_with()
