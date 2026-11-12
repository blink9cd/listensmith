"""What runs beside the relay's server: its log line writer, the tick thread, the stop signal.

`write_line` puts one whole line on the log stream under one process-wide lock, so a
request thread, the tick thread and the fetch worker never interleave. `problem_logger`
is the `on_problem` the `serve` command hands the track table and the fetch worker: each
problem is logged as `problem <class>`, never with a path or a name.
`BoundedServer` caps how many connections are handled at once and how many one peer
holds, keeps `LOOPBACK_SLOTS` of them for this Mac, takes its address family from its bind
address, and binds without `HTTPServer`'s name lookup. `DeadlineHandler` gives a request
line and its headers one deadline in all, so a client dripping bytes cannot hold a slot.
`open_server` turns the every-interface bind into one dual-stack IPv6 socket that also
takes IPv4 peers, falling back to IPv4 alone on a host without IPv6. `start_ticks`
runs the relay's once-a-second `tick`, and `stop_on_signal` turns SIGTERM or SIGINT into a
clean shutdown.

Entry point assumptions: imported only; no side effects until a function is called.
"""

from __future__ import annotations

import errno
import io
import socket
import socketserver
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import BaseServer
from types import FrameType
from typing import Any, Final, Protocol, TextIO, TypeVar

import rl_net

#: One lock for every log line, whichever thread or module writes it.
_LOG_LOCK: Final = threading.Lock()
#: The bind that means every interface: IPv4's, and the one `open_server` makes dual-stack.
EVERY_INTERFACE: Final = ""
#: IPv6's every-interface address; with IPV6_V6ONLY off it takes IPv4 peers too, as
#: `::ffff:a.b.c.d`, which `rl_net` judges as the IPv4 address it wraps.
DUAL_STACK_BIND: Final = "::"
#: The failures that mean this host cannot bind IPv6, so IPv4 alone is bound.
NO_IPV6_ERRNOS: Final = frozenset({errno.EAFNOSUPPORT, errno.EADDRNOTAVAIL})
#: The most connections one peer address holds at once, so one device cannot take
#: every slot; read when a server is built, so a test can change it.
MAX_PER_PEER: Final = 8
#: How many of a server's connections only a loopback peer may take, so a flood from the
#: home network cannot block the scrobbler's write; read when a server is built.
LOOPBACK_SLOTS: Final = 4
#: The most seconds a request line and its headers may take in all. Each read alone
#: waits at most the handler's timeout, so without this one byte per timeout would hold
#: a slot for good; read as each request starts, so a test can change it.
HEADER_DEADLINE_S: Final = 10.0

_Server = TypeVar("_Server")


def family_of(bind: str) -> socket.AddressFamily:
    """IPv6 for an address holding a colon (only an IPv6 literal does), else IPv4."""
    return socket.AF_INET6 if ":" in bind else socket.AF_INET


class Ticking(Protocol):
    """Anything with the relay's `tick`."""

    def tick(self) -> None:
        """Settle the feed and push when the view changed."""


class BoundedServer(ThreadingHTTPServer):
    """A threading HTTP server handling at most `max_connections` connections at once.

    Each held `/events` stream keeps a thread, so without a bound a flood of connections
    from the home network could exhaust the process. Past the bound, or past
    `MAX_PER_PEER` from one peer, a connection is closed unanswered, and each slot is
    given back when its thread ends. A peer off loopback may take all but
    `LOOPBACK_SLOTS` of the slots. The per-peer count keys on `rl_net.peer_key`, so a
    mapped IPv4 peer and the same plain one count as one, as do one IPv6 address under
    any zone and every loopback address.
    """

    def __init__(
        self,
        address: tuple[str, int],
        handler: type[BaseHTTPRequestHandler],
        *,
        max_connections: int,
    ) -> None:
        """Bind `address` for `handler`, with `max_connections` slots.

        Raises ValueError when `LOOPBACK_SLOTS` leaves no slot for the home network.
        """
        if LOOPBACK_SLOTS >= max_connections:
            raise ValueError("the loopback reserve must leave the network a slot")
        self.max_connections = max_connections
        self.network_slots = max_connections - LOOPBACK_SLOTS
        #: The connections handled now, every peer's together.
        self.active = 0
        self.max_per_peer = MAX_PER_PEER
        #: Each peer key's open connections; a key at zero is removed.
        self.peers: dict[str, int] = {}
        self._peers_lock = threading.Lock()
        self.address_family = family_of(address[0])
        super().__init__(address, handler)

    def server_bind(self) -> None:
        """Bind, taking IPv4 peers on an IPv6 socket too, and look no name up.

        `HTTPServer.server_bind` calls `socket.getfqdn` on the bound address, a lookup with
        no timeout that can stall the start, for a name nothing here reads. So the plain
        TCP bind runs, and the name is the bound address itself.
        """
        if self.address_family == socket.AF_INET6:
            self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        socketserver.TCPServer.server_bind(self)
        self.server_name = str(self.server_address[0])
        self.server_port = int(self.server_address[1])

    def take(self, address: str) -> bool:
        """Count one more connection from `address`; False, counting nothing, when full.

        Full is the server's slots (all but `LOOPBACK_SLOTS` of them off loopback) or the
        peer's own `max_per_peer`.
        """
        loopback = rl_net.peer_is_loopback(address)
        peer = rl_net.peer_key(address)
        limit = self.max_connections if loopback else self.network_slots
        with self._peers_lock:
            held = self.peers.get(peer, 0)
            if self.active >= limit or held >= self.max_per_peer:
                return False
            self.active += 1
            self.peers[peer] = held + 1
            return True

    def give(self, address: str) -> None:
        """Count one fewer connection from `address`, forgetting its peer at zero."""
        peer = rl_net.peer_key(address)
        with self._peers_lock:
            self.active -= 1
            held = self.peers.pop(peer) - 1
            if held:
                self.peers[peer] = held

    def process_request(self, request: Any, client_address: Any) -> None:
        """Hand the connection to a thread while the caps allow; else close it unanswered."""
        address = str(client_address[0])
        if not self.take(address):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            # No thread started, so none will give the slot back.
            self.give(address)
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        """Handle one connection on its thread, then give its slot back."""
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.give(str(client_address[0]))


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
        """Drop the deadline, and give the connection back its full timeout for writes."""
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
        """The base class's parse, then the deadline lifted: the headers are in."""
        parsed = super().parse_request()
        self.reader.lift()
        return parsed


def open_server(
    build: Callable[[str], _Server], bind: str, log: TextIO, *, has_ipv6: bool
) -> _Server:
    """`build(bind)`, with every interface bound dual-stack where the host has IPv6.

    A host without IPv6 (`has_ipv6` false, or an IPv6 bind refused as unsupported or
    unavailable) binds IPv4's every interface instead, and says so on `log` by class. Any
    other failure propagates, as a named bind's does.
    """
    if bind != EVERY_INTERFACE:
        return build(bind)
    if not has_ipv6:
        write_line(log, "bind ipv4 only: no IPv6")
        return build(EVERY_INTERFACE)
    try:
        return build(DUAL_STACK_BIND)
    except OSError as error:
        if error.errno not in NO_IPV6_ERRNOS:
            raise
        write_line(log, f"bind ipv4 only: {type(error).__name__}")
    return build(EVERY_INTERFACE)


def write_line(log: TextIO, line: str) -> None:
    """One whole line on `log`, whichever thread writes it."""
    with _LOG_LOCK:
        log.write(line + "\n")
        log.flush()


def error_line(error: BaseException | None) -> str:
    """The log line for an exception a request met: its type name only.

    Its message may carry content, so it is never written. A client that went away (a
    reset, a broken pipe, an abort) is an expected event, not a fault, so it reads
    `client gone <type>`, apart from every other `error <type>`. The store's
    `store_server.error_line` is a copy of this one: change both together;
    `test_rl_serving.ErrorLineTest` holds the two equal.
    """
    kind = "client gone" if isinstance(error, ConnectionError) else "error"
    return f"{kind} {type(error).__name__}"


def problem_logger(log: TextIO) -> Callable[[str], None]:
    """An `on_problem` for `Tracks` and `FetchWorker` that logs each class on `log`."""
    return lambda name: write_line(log, f"problem {name}")


def start_ticks(
    relay: Ticking, stop: threading.Event, log: TextIO, *, interval_s: float
) -> threading.Thread:
    """A daemon thread calling `relay.tick()` every `interval_s` until `stop` is set."""

    def run() -> None:
        while not stop.wait(interval_s):
            try:
                relay.tick()
            except Exception as error:  # noqa: BLE001 - one bad tick must not end the ticks
                # An escape would end the thread, and every page would freeze on its last
                # view; the class is logged as every other failure is.
                write_line(log, f"error {type(error).__name__}")

    thread = threading.Thread(target=run, name="listensmith-relay-tick", daemon=True)
    thread.start()
    return thread


def stop_on_signal(server: BaseServer) -> Callable[[int, FrameType | None], None]:
    """A signal handler that shuts `server` down from a helper thread.

    `shutdown` waits for `serve_forever` to return, and the handler runs on the thread
    serving, so calling it there would wait forever.
    """

    def handler(_signum: int, _frame: FrameType | None) -> None:
        threading.Thread(target=server.shutdown, daemon=True).start()

    return handler
