"""What runs beside the relay's server: its problem logger, the tick thread, the binding.

Every log line is written by the store's `store_serving.write_line`, under one
process-wide lock, so a request thread, the tick thread, and the fetch worker never
interleave. `problem_logger` is the `on_problem` the `serve` command hands the track table
and the fetch worker: each problem is logged as `problem <class>`, never with a path or a
name.
`BoundedServer` caps how many connections are handled at once, how many one peer
off this Mac holds and how many this Mac holds, lets as many wait to be accepted, keeps `LOOPBACK_SLOTS` of them for this Mac, takes its address family from its bind
address, and binds without `HTTPServer`'s name lookup. The header deadline a request
handler needs is the store's `store_deadline.DeadlineHandler`, which `rl_server` subclasses.
`open_server` turns the every-interface bind into one dual-stack IPv6 socket that also
takes IPv4 peers, falling back to IPv4 alone on a host without IPv6. `start_ticks`
runs the relay's `tick` once a second, or sooner when the shown track ends sooner.

Entry point assumptions: imported only; no side effects until a function is called.
"""

from __future__ import annotations

import errno
import socket
import socketserver
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Final, Protocol, TextIO, TypeVar

import rl_libs  # noqa: F401 - puts the store on sys.path
import rl_net
import store_serving

#: The bind that means every interface: IPv4's, and the one `open_server` makes dual-stack.
EVERY_INTERFACE: Final = ""
#: IPv6's every-interface address; with IPV6_V6ONLY off it takes IPv4 peers too, as
#: `::ffff:a.b.c.d`, which `rl_net` judges as the IPv4 address it wraps.
DUAL_STACK_BIND: Final = "::"
#: The failures that mean this host cannot bind IPv6, so IPv4 alone is bound.
NO_IPV6_ERRNOS: Final = frozenset({errno.EAFNOSUPPORT, errno.EADDRNOTAVAIL})
#: The most connections one peer off this Mac holds at once, so one device cannot take
#: every slot; read when a server is built, so a test can change it.
MAX_PER_PEER: Final = 8
#: The most connections this Mac's every loopback address holds at once, together. Its
#: page loads its modules in parallel beside two held streams (its own and the
#: Monitor's), past `MAX_PER_PEER`; yet a hostile page in a browser here reaches the relay
#: from loopback too, so the network keeps the rest of the slots.
LOOPBACK_MAX: Final = 32
#: How many of a server's connections only a loopback peer may take, so a flood from the
#: home network cannot block the scrobbler's write; read when a server is built.
LOOPBACK_SLOTS: Final = 4

_Server = TypeVar("_Server")


def family_of(bind: str) -> socket.AddressFamily:
    """IPv6 for an address holding a colon (only an IPv6 literal does), else IPv4."""
    return socket.AF_INET6 if ":" in bind else socket.AF_INET


class Ticking(Protocol):
    """Anything with the relay's `tick`."""

    def tick(self) -> None:
        """Settle the feed and push when the view changed."""

    def next_wait(self, interval_s: float) -> float:
        """How long to wait for the next tick: `interval_s`, or less for an end due sooner."""


class BoundedServer(ThreadingHTTPServer):
    """A threading HTTP server handling at most `max_connections` connections at once.

    Each held `/events` stream keeps a thread, so without a bound a flood of connections
    from the home network could exhaust the process. Past the bound, or past
    `MAX_PER_PEER` from one peer off loopback, or past `LOOPBACK_MAX` from loopback, a
    connection is closed unanswered, and each slot is given back when its thread ends. A
    peer off loopback may take all but `LOOPBACK_SLOTS` of the slots. The per-peer count keys on `rl_net.peer_key`, so a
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
        #: The listen backlog, read by `server_activate`: socketserver's 5 reset a page's
        #: parallel reads before they were accepted, whatever the caps allowed.
        self.request_queue_size = max_connections
        self.network_slots = max_connections - LOOPBACK_SLOTS
        #: The connections handled now, every peer's together.
        self.active = 0
        self.max_per_peer = MAX_PER_PEER
        self.loopback_max = LOOPBACK_MAX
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
        peer's own bound: `loopback_max` for loopback, `max_per_peer` for any other.
        """
        loopback = rl_net.peer_is_loopback(address)
        peer = rl_net.peer_key(address)
        limit = self.max_connections if loopback else self.network_slots
        own = self.loopback_max if loopback else self.max_per_peer
        with self._peers_lock:
            held = self.peers.get(peer, 0)
            if self.active >= limit or held >= own:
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
        store_serving.write_line(log, "bind ipv4 only: no IPv6")
        return build(EVERY_INTERFACE)
    try:
        return build(DUAL_STACK_BIND)
    except OSError as error:
        if error.errno not in NO_IPV6_ERRNOS:
            raise
        store_serving.write_line(log, f"bind ipv4 only: {type(error).__name__}")
    return build(EVERY_INTERFACE)


def problem_logger(log: TextIO) -> Callable[[str], None]:
    """An `on_problem` for `Tracks` and `FetchWorker` that logs each class on `log`."""
    return lambda name: store_serving.write_line(log, f"problem {name}")


def start_ticks(
    relay: Ticking, stop: threading.Event, log: TextIO, *, interval_s: float
) -> threading.Thread:
    """A daemon thread calling `relay.tick()` until `stop` is set.

    Each wait is `relay.next_wait(interval_s)`: the interval, or less when the shown track
    ends sooner, so the ended view is pushed at its moment rather than up to a tick late.
    After a tick that raised, the next wait is the whole interval without asking, so a
    failure that keeps an end due now cannot spin the thread and flood the log.
    """

    def wait_for_next() -> float:
        try:
            return relay.next_wait(interval_s)
        except Exception as error:  # noqa: BLE001 - one bad read must not end the ticks
            store_serving.write_line(log, f"error {type(error).__name__}")
            return interval_s

    def run() -> None:
        wait = wait_for_next()
        while not stop.wait(wait):
            try:
                relay.tick()
            except Exception as error:  # noqa: BLE001 - one bad tick must not end the ticks
                # An escape would end the thread, and every page would freeze on its last
                # view; the class is logged as every other failure is.
                store_serving.write_line(log, f"error {type(error).__name__}")
                wait = interval_s
            else:
                wait = wait_for_next()

    thread = threading.Thread(target=run, name="listensmith-relay-tick", daemon=True)
    thread.start()
    return thread
