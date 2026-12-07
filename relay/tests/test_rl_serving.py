"""Tests for rl_serving: the bind (dual-stack, its IPv4 fallback, no name lookup) and the slots.

No test binds anything but loopback: the dual-stack bind is driven through a fake socket
and an injected server builder, so no test depends on the host's interfaces.
"""

from __future__ import annotations

import errno
import io
import socket
import threading
import unittest
from http.server import BaseHTTPRequestHandler
from typing import Any
from unittest import mock

import _rl_fixtures  # noqa: F401 - the tripwire, and src/ on sys.path
import rl_net
import rl_serving

#: A peer off this Mac (RFC 5737).
NETWORK_PEER = "203.0.113.9"
#: How long a test waits on the tick thread before failing; bounds a hang only.
TIMEOUT_S = 10.0


class FakeSocket:
    """A socket that records its options and its bind, and is bound where it is told."""

    def __init__(self) -> None:
        self.options: list[tuple[int, int, int]] = []
        self.bound: Any = None

    def setsockopt(self, level: int, name: int, value: int) -> None:
        self.options.append((level, name, value))

    def bind(self, address: Any) -> None:
        self.bound = address

    def getsockname(self) -> Any:
        return self.bound


def fake_bound(address: tuple[str, int]) -> tuple[rl_serving.BoundedServer, FakeSocket]:
    """A server for `address` whose bind runs on a fake socket, never the host's."""
    server = rl_serving.BoundedServer.__new__(rl_serving.BoundedServer)
    server.address_family = rl_serving.family_of(address[0])
    server.server_address = address
    fake = FakeSocket()
    server.socket = fake  # type: ignore[assignment]  # the fake stands in for the socket
    server.server_bind()
    return server, fake


def lookup_refused(_name: str = "") -> str:
    raise AssertionError("server_bind looked the host name up")


class FamilyTest(unittest.TestCase):
    def test_an_ipv6_literal_is_ipv6_and_anything_else_ipv4(self) -> None:
        self.assertEqual(rl_serving.family_of("::"), socket.AF_INET6)
        self.assertEqual(rl_serving.family_of("::1"), socket.AF_INET6)
        self.assertEqual(rl_serving.family_of("127.0.0.1"), socket.AF_INET)
        self.assertEqual(rl_serving.family_of(""), socket.AF_INET)


class ServerBindTest(unittest.TestCase):
    def test_an_ipv6_bind_takes_ipv4_peers_too(self) -> None:
        with mock.patch.object(socket, "getfqdn", lookup_refused):
            server, fake = fake_bound(("::", 47901))
        self.assertIn((socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0), fake.options)
        self.assertEqual(fake.bound, ("::", 47901))
        self.assertEqual((server.server_name, server.server_port), ("::", 47901))

    def test_an_ipv4_bind_sets_no_ipv6_option(self) -> None:
        with mock.patch.object(socket, "getfqdn", lookup_refused):
            server, fake = fake_bound(("127.0.0.1", 47902))
        self.assertNotIn(socket.IPPROTO_IPV6, [level for level, _, _ in fake.options])
        self.assertEqual(server.server_port, 47902)

    def test_a_real_loopback_bind_never_looks_the_name_up(self) -> None:
        with mock.patch.object(socket, "getfqdn", lookup_refused):
            server = rl_serving.BoundedServer(
                ("127.0.0.1", 0),
                BaseHTTPRequestHandler,
                max_connections=rl_serving.LOOPBACK_SLOTS + 1,
            )
        self.addCleanup(server.server_close)
        self.assertEqual(server.server_name, "127.0.0.1")
        self.assertEqual(server.server_port, server.server_address[1])
        self.assertEqual(server.address_family, socket.AF_INET)


class PeerSlotsTest(unittest.TestCase):
    """A peer off this Mac stops at `MAX_PER_PEER`; loopback at `LOOPBACK_MAX`."""

    def bounded(self, slots: int) -> rl_serving.BoundedServer:
        with mock.patch.object(socket, "getfqdn", lookup_refused):
            server = rl_serving.BoundedServer(
                ("127.0.0.1", 0), BaseHTTPRequestHandler, max_connections=slots
            )
        self.addCleanup(server.server_close)
        return server

    def test_the_default_bound(self) -> None:
        self.assertEqual(rl_serving.MAX_PER_PEER, 8)
        self.assertEqual(rl_serving.LOOPBACK_MAX, 32)
        self.assertLess(rl_serving.LOOPBACK_MAX, 64)

    def test_a_network_peer_stops_at_its_own_bound(self) -> None:
        bound = rl_serving.MAX_PER_PEER
        server = self.bounded(rl_serving.LOOPBACK_SLOTS + bound + 1)
        taken = [server.take(NETWORK_PEER) for _ in range(bound + 1)]
        self.assertEqual(taken, [True] * bound + [False])
        self.assertEqual(server.active, bound)

    def test_loopback_stops_at_its_own_ceiling_leaving_the_network_the_rest(
        self,
    ) -> None:
        # A hostile page in a browser on this Mac reaches the relay from loopback too, so
        # loopback must not take the slots every other device needs.
        with mock.patch.object(rl_serving, "LOOPBACK_MAX", 3):
            server = self.bounded(rl_serving.LOOPBACK_SLOTS + 4)
        taken = [server.take("127.0.0.1") for _ in range(4)]
        self.assertEqual(taken, [True, True, True, False])
        self.assertTrue(server.take(NETWORK_PEER))

    def test_loopback_passes_the_network_s_per_peer_bound(self) -> None:
        # This Mac's page loads its modules in parallel beside two held streams (its own
        # and the Monitor's), all from one loopback peer, so a per-peer cap reset them.
        slots = 2 * rl_serving.MAX_PER_PEER
        server = self.bounded(slots)
        taken = [server.take("::1") for _ in range(slots + 1)]
        self.assertEqual(taken, [True] * slots + [False])
        self.assertEqual(server.peers, {rl_net.LOOPBACK_KEY: slots})
        server.give("127.0.0.1")
        self.assertEqual(server.peers, {rl_net.LOOPBACK_KEY: slots - 1})


class Answers(BaseHTTPRequestHandler):
    """Answers every GET 200, logging nothing."""

    def do_GET(self) -> None:  # noqa: N802 - the name http.server dispatches to
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        """Log nothing."""


class BacklogTest(unittest.TestCase):
    """Connections that arrive at once wait to be accepted rather than being reset."""

    def test_the_backlog_holds_every_slot(self) -> None:
        # Regression: socketserver's backlog of 5 reset a page's parallel module reads
        # before the server could accept them, whatever the slot caps allowed.
        with mock.patch.object(socket, "getfqdn", lookup_refused):
            server = rl_serving.BoundedServer(
                ("127.0.0.1", 0),
                Answers,
                max_connections=rl_serving.LOOPBACK_SLOTS + 16,
            )
        self.addCleanup(server.server_close)
        self.assertEqual(server.request_queue_size, server.max_connections)
        # Nothing accepts yet, so every connection waits in the backlog at once.
        waiting = [
            socket.create_connection(("127.0.0.1", server.server_port), timeout=1.0)
            for _ in range(16)
        ]
        for sock in waiting:
            self.addCleanup(sock.close)
        serving = threading.Thread(target=server.serve_forever, daemon=True)
        serving.start()
        self.addCleanup(serving.join, 5.0)
        self.addCleanup(server.shutdown)
        for sock in waiting:
            sock.sendall(b"GET / HTTP/1.0\r\n\r\n")
            self.assertTrue(sock.recv(64).startswith(b"HTTP/1.0 200"))


class OpenServerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.log = io.StringIO()
        self.binds: list[str] = []

    def builder(self, refuse: OSError | None = None) -> Any:
        def build(bind: str) -> str:
            self.binds.append(bind)
            if refuse is not None and bind == rl_serving.DUAL_STACK_BIND:
                raise refuse
            return f"server on {bind!r}"

        return build

    def test_every_interface_binds_dual_stack(self) -> None:
        got = rl_serving.open_server(self.builder(), "", self.log, has_ipv6=True)
        self.assertEqual(got, "server on '::'")
        self.assertEqual(self.log.getvalue(), "")

    def test_a_named_bind_is_bound_as_given(self) -> None:
        got = rl_serving.open_server(
            self.builder(), "127.0.0.1", self.log, has_ipv6=True
        )
        self.assertEqual(self.binds, ["127.0.0.1"])
        self.assertEqual(got, "server on '127.0.0.1'")

    def test_no_ipv6_on_the_host_binds_ipv4_and_logs_it(self) -> None:
        got = rl_serving.open_server(self.builder(), "", self.log, has_ipv6=False)
        self.assertEqual(self.binds, [""])
        self.assertEqual(got, "server on ''")
        self.assertEqual(self.log.getvalue(), "bind ipv4 only: no IPv6\n")

    def test_an_ipv6_bind_the_host_refuses_falls_back_by_class(self) -> None:
        for number in (errno.EAFNOSUPPORT, errno.EADDRNOTAVAIL):
            with self.subTest(errno=number):
                self.binds.clear()
                self.log = io.StringIO()
                refuse = OSError(number, "invented refusal")
                got = rl_serving.open_server(
                    self.builder(refuse), "", self.log, has_ipv6=True
                )
                self.assertEqual(self.binds, ["::", ""])
                self.assertEqual(got, "server on ''")
                self.assertEqual(self.log.getvalue(), "bind ipv4 only: OSError\n")

    def test_any_other_bind_failure_propagates(self) -> None:
        refuse = OSError(errno.EADDRINUSE, "invented refusal")
        with self.assertRaises(OSError):
            rl_serving.open_server(self.builder(refuse), "", self.log, has_ipv6=True)
        self.assertEqual(self.binds, ["::"])


class SoonTicking:
    """A relay stand-in whose end is always due now; records each wait it is asked."""

    def __init__(self, *, fail_wait: bool = False, fail_tick: bool = False) -> None:
        self.asked: list[float] = []
        self.ticks = threading.Semaphore(0)
        self.fail_wait = fail_wait
        self.fail_tick = fail_tick

    def tick(self) -> None:
        self.ticks.release()
        if self.fail_tick:
            raise RuntimeError("invented failure")

    def next_wait(self, interval_s: float) -> float:
        self.asked.append(interval_s)
        if self.fail_wait:
            raise RuntimeError("invented failure")
        return 0.0


class TickWaitTest(unittest.TestCase):
    """The tick thread waits only until the relay's next end, not a whole interval."""

    #: Far longer than the test may run, so only a shortened wait ticks in time.
    LONG_INTERVAL_S = 3600.0

    def run_ticks(self, relay: SoonTicking, log: io.StringIO) -> None:
        stop = threading.Event()
        thread = rl_serving.start_ticks(
            relay, stop, log, interval_s=self.LONG_INTERVAL_S
        )
        try:
            for _ in range(2):
                self.assertTrue(relay.ticks.acquire(timeout=TIMEOUT_S))
        finally:
            stop.set()
            thread.join(TIMEOUT_S)
        self.assertFalse(thread.is_alive())

    def test_a_due_end_ticks_without_waiting_the_interval(self) -> None:
        relay = SoonTicking()
        self.run_ticks(relay, io.StringIO())
        self.assertEqual(relay.asked[0], self.LONG_INTERVAL_S)

    def test_a_failed_wait_is_logged_and_waits_the_interval(self) -> None:
        relay, log = SoonTicking(fail_wait=True), io.StringIO()
        stop = threading.Event()
        thread = rl_serving.start_ticks(relay, stop, log, interval_s=0.01)
        try:
            for _ in range(2):
                self.assertTrue(relay.ticks.acquire(timeout=TIMEOUT_S))
        finally:
            stop.set()
            thread.join(TIMEOUT_S)
        self.assertFalse(thread.is_alive())
        self.assertEqual(log.getvalue().splitlines()[0], "error RuntimeError")


class CountedStop(threading.Event):
    """A stop event that records each wait's timeout and sets itself after `waits`."""

    def __init__(self, waits: int) -> None:
        super().__init__()
        self.timeouts: list[float | None] = []
        self.waits = waits

    def wait(self, timeout: float | None = None) -> bool:
        self.timeouts.append(timeout)
        if len(self.timeouts) >= self.waits:
            self.set()
        return self.is_set()


class FailedTickFloorTest(unittest.TestCase):
    """After a tick raises, the next wait is the whole interval, whatever is due."""

    def run_waits(self, relay: SoonTicking, waits: int) -> list[float | None]:
        stop, log = CountedStop(waits), io.StringIO()
        thread = rl_serving.start_ticks(relay, stop, log, interval_s=5.0)
        thread.join(TIMEOUT_S)
        self.assertFalse(thread.is_alive())
        return stop.timeouts

    def test_a_failed_tick_waits_the_interval_not_the_due_end(self) -> None:
        relay = SoonTicking(fail_tick=True)
        self.assertEqual(self.run_waits(relay, 3), [0.0, 5.0, 5.0])
        self.assertEqual(relay.asked, [5.0])

    def test_a_good_tick_asks_the_relay_again(self) -> None:
        relay = SoonTicking()
        self.assertEqual(self.run_waits(relay, 3), [0.0, 0.0, 0.0])
        self.assertEqual(relay.asked, [5.0, 5.0, 5.0])


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
