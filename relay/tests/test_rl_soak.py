"""The relay server's on-demand soak: the network held at its cap while this Mac is served.

`RelaySoakTest` runs only with `LISTENSMITH_SOAK=1`: it starts `RelaySoakChild` in a child
interpreter under a memory bound (`_store_soak.run_soak_child`, from the store's tests),
and fails when the child fails or its resident footprint passes `RELAY_MEMORY_LIMIT`.

The child holds every slot the network may take, and a few connections past it, with slow
clients that drip their headers from invented home-network peers, each closed at the
header deadline or at the cap, and connecting again. Every connection really comes from
127.0.0.1, so `MappedPeerServer` counts each slow client's port as the peer it stands for
before the connection is accepted. Meanwhile this Mac keeps one page stream open, reads
the page, and submits a listen throughout, each answered 200 on its first try: the
network's slots stop short of `MAX_CONNECTIONS` by `LOOPBACK_SLOTS`, more than this Mac
holds, so no request from here ever meets a full server. It also reads a large cover,
alternately slowly to its end and not at all until it gives up. Once every client has
gone, the threads and open descriptors must return to where they started, and the server
must count no connection.

Entry point assumptions: run with the rest of the relay's suites, or alone. Every artist,
title, path, image, and token is invented, the home is temporary, and every connection is
to 127.0.0.1.
"""

from __future__ import annotations

import http.client
import math
import os
import socket
import sys
import time
import unittest
from contextlib import closing
from typing import Any, Final
from unittest import mock

import _rl_fixtures  # noqa: F401 - the tripwire, first

sys.path.append(str(_rl_fixtures.PROJECT / "store" / "tests"))

import _rl_server_fixtures as fx  # noqa: E402 - after the tripwire
import _store_soak as soak  # noqa: E402 - the store's tests, on sys.path above
import bounded_run  # noqa: E402 - on sys.path through rl_libs
import rl_net  # noqa: E402 - on sys.path through _rl_fixtures
import rl_server  # noqa: E402 - same
import rl_serving  # noqa: E402 - same
from rl_types import Art  # noqa: E402 - same

#: The child's resident footprint may not pass this; see `RelaySoakTest` for its sizing.
RELAY_MEMORY_LIMIT: Final = 256 * 1024 * 1024
#: The cover read throughout: large, as a phone's photo of a sleeve is, under the cap.
LARGE_ART_BYTES: Final = 8 * 1024 * 1024
#: How much of the cover a slow read takes on each pass of the loop.
READ_CHUNK: Final = 64 * 1024
#: How long a stalled read holds its connection, reading nothing, before it gives up.
STALL_S: Final = 5.0
#: The slots the network may take, and the peers it takes to fill them at `MAX_PER_PEER`.
NETWORK_SLOTS: Final = rl_server.MAX_CONNECTIONS - rl_serving.LOOPBACK_SLOTS
NETWORK_PEERS: Final = math.ceil(NETWORK_SLOTS / rl_serving.MAX_PER_PEER)
#: Slow clients past the network's slots, refused at the cap and trying again.
PAST_THE_CAP: Final = 4
#: Every slow client, spread over the peers so no peer passes `MAX_PER_PEER`.
HELD: Final = NETWORK_SLOTS + PAST_THE_CAP
#: This Mac's own connections at most: the page stream, the cover read, one request.
#: Server-side the worst case is 4 at once (the stream, an abandoned cover's lingering
#: handler, the next cover read, and one request), which equals LOOPBACK_SLOTS (4).
LOOPBACK_CLIENTS: Final = 3
#: How long each pass of the soak's loop waits on the slow clients.
LOOP_WAIT_S: Final = 0.02
#: One submit for every this many page reads.
SUBMIT_EVERY: Final = 5
#: Descriptors beyond the connections that the relay's own reads may hold at once.
READ_MARGIN: Final = 16
#: The child test the parent runs, by its unittest name.
CHILD_TEST: Final = (
    "test_rl_soak.RelaySoakChild.test_held_at_the_cap_it_serves_and_recovers"
)


def network_peer(index: int) -> str:
    """The invented home-network peer slow client `index` stands for."""
    base = rl_net.HOME_NETWORKS[2].network_address + 100
    return str(base + index % NETWORK_PEERS)


def large_png() -> bytes:
    """`LARGE_ART_BYTES` of an image that sniffs as a PNG: a tiny one, then filler."""
    head = _rl_fixtures.tiny_png()
    filler = bytes(range(256)) * (LARGE_ART_BYTES // 256)
    return head + filler[: LARGE_ART_BYTES - len(head)]


class MappedPeerServer(rl_server.RelayServer):
    """The relay's server, counting a connection from a mapped port as that port's peer."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Build the relay's server with no port mapped yet."""
        self.network_ports: dict[int, str] = {}
        super().__init__(*args, **kwargs)

    def process_request(self, request: Any, client_address: Any) -> None:
        """Count the connection as its mapped peer, if any, then as the relay does."""
        peer = self.network_ports.get(int(client_address[1]))
        address = client_address if peer is None else (peer, client_address[1])
        super().process_request(request, address)


class RelaySoakTest(unittest.TestCase):
    """The soak, run in a child under the memory bound.

    Soaks of half a minute and two minutes both peaked between 128 and 136 MiB when
    measured (2026-11-23): the interpreter, a large cover held and in flight, and some
    sixty handler threads. The bound is about twice that: room for churn, none for keeping
    each cover answered, thirty or so of them in two minutes, or for a leak past about
    110 KiB on each of the thousand or so submits.
    """

    def test_the_soak_stays_under_its_memory_bound(self) -> None:
        if not soak.soak_requested(os.environ) or soak.in_soak_child(os.environ):
            self.skipTest(f"set {soak.SOAK_VAR}=1 to run the soak")
        limit = soak.memory_bound(RELAY_MEMORY_LIMIT)
        if limit is None:
            self.skipTest("bounded_run reads no memory on this platform")
        try:
            run = soak.run_soak_child(
                CHILD_TEST,
                cwd=_rl_fixtures.PROJECT / "relay" / "tests",
                seconds=soak.soak_seconds(os.environ),
                memory_limit=limit,
            )
        except bounded_run.MemoryLimitExceeded as error:
            self.fail(f"the relay's resident footprint passed the bound: {error}")
        self.assertEqual(run.returncode, 0, run.stderr[-4000:])
        self.assertRegex(run.stderr, r"(?m)\.\.\. ok$", "the child ran no soak")
        print(run.stdout.strip())


class LargeRead:
    """Reads of one large answer from this Mac, alternately slow to its end and stalled."""

    def __init__(self, port: int, target: str, body: bytes) -> None:
        """Read `target` from the relay on `port`, expecting `body`."""
        self.port, self.target, self.body = port, target, body
        self.sock: socket.socket | None = None
        self.stalled = False
        self.received = bytearray()
        self.started = 0.0
        self.completed = 0
        self.abandoned = 0

    def open(self) -> None:
        """Send the next read's request."""
        sock = socket.create_connection(
            ("127.0.0.1", self.port), timeout=soak.CLIENT_TIMEOUT_S
        )
        sock.sendall(
            f"GET {self.target} HTTP/1.0\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode()
        )
        self.sock, self.received, self.started = sock, bytearray(), time.monotonic()

    def step(self) -> None:
        """Take one more chunk of a slow read, or end a stalled one once it has waited."""
        if self.sock is None:
            self.open()
        elif self.stalled:
            if time.monotonic() - self.started >= STALL_S:
                self.finish()
                self.abandoned += 1
        elif soak.readable([self.sock], 0):
            chunk = self.sock.recv(READ_CHUNK)
            self.received += chunk
            if not chunk:
                self.check_whole()

    def check_whole(self) -> None:
        """A slow read has ended: it must have been answered 200 with the whole body."""
        head, _, body = bytes(self.received).partition(b"\r\n\r\n")
        if not head.startswith(b"HTTP/1.0 200 ") or body != self.body:
            raise AssertionError(
                f"a slow read ended short: {head[:40]!r}, {len(body)} bytes"
            )
        self.completed += 1
        self.finish()

    def finish(self) -> None:
        """Close this read; the next is the other kind."""
        if self.sock is not None:
            self.sock.close()
        self.sock, self.stalled = None, not self.stalled


class RelaySoakChild(fx.ServerCase):
    """The soak itself, which runs only in the child the parent starts."""

    def setUp(self) -> None:
        if not soak.in_soak_child(os.environ):
            self.skipTest("runs only in the child RelaySoakTest starts")
        # Closed last, once the server's cleanups have stopped every handler writing to it.
        sink = open(os.devnull, "w", encoding="utf-8", newline="\n")  # noqa: SIM115 - closed by cleanup
        self.addCleanup(sink.close)
        super().setUp()
        self.server.log = sink
        self.peak_active = 0

    def start(self) -> rl_server.RelayServer:
        """The fixture's server, built as a `MappedPeerServer`."""
        with mock.patch.object(rl_server, "RelayServer", MappedPeerServer):
            return super().start()

    def ports(self) -> dict[int, str]:
        """The mapped server's port-to-peer table."""
        assert isinstance(self.server, MappedPeerServer)
        return self.server.network_ports

    def claim(self, index: int, port: int) -> None:
        """Count slow client `index`'s connections from `port` as its network peer."""
        self.ports()[port] = network_peer(index)

    def release(self, port: int) -> None:
        """Forget `port`, which a later connection from this Mac may take."""
        self.ports().pop(port, None)

    def served(self, method: str, target: str, body: bytes | None = None) -> int:
        """One request from this Mac, with the token on a submit; its status.

        Tried once, never again: the loopback reserve means this Mac never meets a full
        server, so a refusal here is the regression the soak exists to catch.
        """
        connection = http.client.HTTPConnection(
            "127.0.0.1", self.port, timeout=fx.TIMEOUT_S
        )
        with closing(connection):
            connection.putrequest(
                method, target, skip_host=True, skip_accept_encoding=True
            )
            connection.putheader("Host", f"127.0.0.1:{self.port}")
            if body is not None:
                connection.putheader("Authorization", f"Token {self.token}")
                connection.putheader("Content-Length", str(len(body)))
            connection.endheaders(body)
            response = connection.getresponse()
            response.read()
            return response.status

    def open_page_stream(self) -> socket.socket:
        """This Mac's page stream, its answer begun; read with `drain`."""
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=fx.TIMEOUT_S)
        sock.sendall(
            f"GET /events HTTP/1.0\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode()
        )
        self.assertTrue(sock.recv(64).startswith(b"HTTP/1.0 200 "))
        return sock

    def test_held_at_the_cap_it_serves_and_recovers(self) -> None:
        art = large_png()
        audio = self.track(art=Art(art, "image/png"))
        key = self.shown_key(audio)
        self.assertEqual(self.served("GET", f"/art/{key}"), 200)
        baseline = soak.usage_now()
        peak, requests = baseline, 0
        held = soak.DripPool(self.port, HELD, claim=self.claim, release=self.release)
        reader = LargeRead(self.port, f"/art/{key}", art)
        stream = self.open_page_stream()
        submit = self.body(audio)
        ends = time.monotonic() + soak.soak_seconds(os.environ)
        try:
            while time.monotonic() < ends:
                held.tick(LOOP_WAIT_S)
                reader.step()
                drain(stream)
                requests += 1
                if requests % SUBMIT_EVERY:
                    self.assertEqual(self.served("GET", "/"), 200)
                else:
                    self.assertEqual(
                        self.served("POST", rl_server.SUBMIT_PATH, submit), 200
                    )
                self.peak_active = max(self.peak_active, self.server.active)
                peak = soak.peak_of(peak, soak.usage_now())
        finally:
            held.close()
            reader.finish()
            stream.close()
        self.check_peaks(baseline, peak, held, reader)
        self.check_recovered(baseline)
        print(
            f"served {requests}, closed {held.closes} slow, {reader.completed} slow reads, "
            f"{reader.abandoned} stalled, peak {peak}, {self.peak_active} at once"
        )

    def check_peaks(
        self,
        baseline: soak.Usage,
        peak: soak.Usage,
        held: soak.DripPool,
        reader: LargeRead,
    ) -> None:
        """Under load: at the cap, but no more threads or descriptors than it allows."""
        self.assertGreaterEqual(
            self.peak_active, NETWORK_SLOTS, "the network never held its cap"
        )
        self.assertGreater(held.closes, 0, "no slow client was ever closed")
        self.assertGreater(reader.completed, 0, "no slow read of the cover ended")
        self.assertGreater(
            reader.abandoned, 0, "no stalled read of the cover was abandoned"
        )
        self.assertLessEqual(peak.threads, baseline.threads + rl_server.MAX_CONNECTIONS)
        clients = HELD + LOOPBACK_CLIENTS
        self.assertLessEqual(
            peak.descriptors,
            baseline.descriptors + rl_server.MAX_CONNECTIONS + clients + READ_MARGIN,
        )

    def check_recovered(self, baseline: soak.Usage) -> None:
        """Once every client has gone: back to the start, and still serving."""
        after = soak.settled(soak.usage_now, baseline)
        self.assertLessEqual(after.threads, baseline.threads, "threads stayed")
        self.assertLessEqual(
            after.descriptors, baseline.descriptors, "descriptors stayed"
        )
        self.assertEqual((self.server.active, self.server.peers), (0, {}))
        self.assertEqual(self.served("GET", "/"), 200)


def drain(sock: socket.socket) -> None:
    """Read whatever the page stream has sent, so its frames never back up."""
    while soak.readable([sock], 0):
        if not sock.recv(65536):
            raise AssertionError("the page stream was closed")


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
