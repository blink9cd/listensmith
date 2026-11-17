"""A whole-request deadline on the store's request line and headers.

Each socket read times out on its own, so without a deadline across them a peer sending
one byte per timeout would hold one of the server's `MAX_HANDLERS` slots for good.
`DeadlineHandler` starts `HEADER_DEADLINE_S` as a request starts and lifts it once the
headers are parsed, so the body read keeps the full per-read timeout.

This is the one copy: the relay's `rl_server.RelayHandler` subclasses `DeadlineHandler`,
reaching this folder through the import path its `rl_libs` sets up, so a change here
changes both servers.

Entry point assumptions: imported only.
"""

from __future__ import annotations

import io
import socket
import time
from http.server import BaseHTTPRequestHandler
from typing import Any, Final

#: The most seconds a request line and its headers may take in all; read as each
#: request starts, so a test can change it. Far above what the one local client needs.
HEADER_DEADLINE_S: Final = 10.0


class DeadlineReader(io.RawIOBase):
    """A connection's reads, each bounded by its timeout and, while set, by a deadline.

    `BufferedReader` makes several reads for one line, and each would wait the full
    timeout anew; with `deadline` set (a `time.monotonic` value) each waits only what is
    left of it, and one past it raises `TimeoutError` unread, which the base handler
    answers by closing the connection.
    """

    def __init__(self, connection: socket.socket, timeout: float | None) -> None:
        """Read from `connection`, each read waiting at most `timeout` seconds."""
        super().__init__()
        self._connection = connection
        self._timeout = timeout
        self.deadline: float | None = None

    def readable(self) -> bool:
        """Always: this is the reading half of a connection."""
        return True

    def readinto(self, buffer: Any) -> int:
        """Fill `buffer` from one receive, waiting no longer than the deadline allows."""
        wait = self._timeout
        if self.deadline is not None:
            left = self.deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError("the request's headers took too long")
            wait = left if wait is None else min(wait, left)
        self._connection.settimeout(wait)
        return self._connection.recv_into(buffer)

    def lift(self) -> None:
        """Drop the deadline, and give the connection back its full timeout."""
        self.deadline = None
        self._connection.settimeout(self._timeout)


class DeadlineHandler(BaseHTTPRequestHandler):
    """A request handler whose request line and headers share `HEADER_DEADLINE_S`.

    The deadline starts as each request on the connection does, so on a kept connection
    it also bounds the wait for the next request, and lifts once the headers are parsed,
    so a body read or a long stream keeps the full per-read timeout.
    """

    def setup(self) -> None:
        """The base setup, with `rfile` read through a `DeadlineReader`."""
        super().setup()
        # The base made its own file over the socket; closing it drops its hold on the
        # socket, which would otherwise keep the connection open past its close.
        self.rfile.close()
        self.reader = DeadlineReader(self.connection, self.timeout)
        self.rfile = io.BufferedReader(self.reader)

    def handle_one_request(self) -> None:
        """Start the header deadline, then handle one request as the base class does."""
        self.reader.deadline = time.monotonic() + HEADER_DEADLINE_S
        super().handle_one_request()

    def parse_request(self) -> bool:
        """The base class's parse, then the deadline lifted, even when the parse raised."""
        try:
            return super().parse_request()
        finally:
            self.reader.lift()
