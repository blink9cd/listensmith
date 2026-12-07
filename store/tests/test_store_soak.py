"""The store server's on-demand soak, and the soak support every role's soak shares.

`StoreSoakTest` runs only with `LISTENSMITH_SOAK=1`: it starts `StoreSoakChild` in a child
interpreter under a memory bound (`_store_soak.run_soak_child`), and fails when the
child fails or its resident footprint passes `STORE_MEMORY_LIMIT`. The child holds the
server one slot under `MAX_HANDLERS` with slow clients that drip their headers, each
closed at the header deadline and connecting again, pushes past the cap in bursts whose
extra connections must be answered 503 at once, and keeps submitting a listen and
checking the token throughout; every one of those must be answered 200. Once every client
has gone, the threads and open descriptors must return to where they started.

The store's answers are all small JSON bodies, so it has no large response to read
slowly; the relay's soak (`relay/tests/test_rl_soak.py`) reads one.

The support tests below run in the gate loop; they need no switch and take well under a
second. Every listen is invented, the store is a temporary file, and every connection is
to 127.0.0.1.
"""

from __future__ import annotations

import http.client
import os
import secrets
import socket
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from typing import Final

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_fixtures as fixtures  # noqa: E402 - the suite's bootstrap
import _store_soak as soak  # noqa: E402 - beside this file, on sys.path above
import bounded_run  # noqa: E402 - on sys.path once fixtures is imported
import store_server  # noqa: E402 - on sys.path once fixtures is imported

HERE: Final = Path(__file__).resolve().parent
#: The child's resident footprint may not pass this. A two-minute soak peaked at about
#: 30 MiB when measured (2026-11-23), the interpreter and the contract's registry most of
#: it, so this is about twice that: room for churn, none for a leak that grows with every
#: request, which over a two-minute soak's requests breaches at roughly 10 KiB each.
STORE_MEMORY_LIMIT: Final = 64 * 1024 * 1024
#: The slow clients held: one under the cap, so the one real client always finds a slot.
HELD: Final = store_server.MAX_HANDLERS - 1
#: How many connections a burst opens at once, past the one free slot.
BURST: Final = 4
#: How often a burst pushes past the cap.
BURST_EVERY_S: Final = 5.0
#: How long a connection past the cap may wait for its 503.
QUICK_S: Final = 2.0
#: How long a real request may keep meeting a full server, once a burst has just left.
RETRY_WINDOW_S: Final = 3.0
#: The status of a request past the cap: the busy answer, or a connection closed under it.
BUSY: Final = 503
#: The pause between two tries of a real request that met a full server.
RETRY_S: Final = 0.05
#: How long each pass of the soak's loop waits on the slow clients.
LOOP_WAIT_S: Final = 0.05
#: Descriptors beyond the connections that the store's own reads may hold at once.
DB_MARGIN: Final = 8
#: The invented artist of the one listen submitted throughout.
ARTIST: Final = "The Quiet Semaphores"
SAMPLE: Final = fixtures.record(fixtures.listen(play_id=fixtures.PLAY_A, artist=ARTIST))
#: The child test the parent runs, by its unittest name.
CHILD_TEST: Final = (
    "test_store_soak.StoreSoakChild.test_held_at_the_cap_it_serves_and_recovers"
)


class StoreSoakTest(unittest.TestCase):
    """The soak, run in a child under the memory bound."""

    def test_the_soak_stays_under_its_memory_bound(self) -> None:
        if not soak.soak_requested(os.environ) or soak.in_soak_child(os.environ):
            self.skipTest(f"set {soak.SOAK_VAR}=1 to run the soak")
        limit = soak.memory_bound(STORE_MEMORY_LIMIT)
        if limit is None:
            self.skipTest("bounded_run reads no memory on this platform")
        try:
            run = soak.run_soak_child(
                CHILD_TEST,
                cwd=HERE,
                seconds=soak.soak_seconds(os.environ),
                memory_limit=limit,
            )
        except bounded_run.MemoryLimitExceeded as error:
            self.fail(f"the store's resident footprint passed the bound: {error}")
        self.assertEqual(run.returncode, 0, run.stderr[-4000:])
        self.assertRegex(run.stderr, r"(?m)\.\.\. ok$", "the child ran no soak")
        print(run.stdout.strip())


class StoreSoakChild(unittest.TestCase):
    """The soak itself, which runs only in the child the parent starts."""

    def setUp(self) -> None:
        if not soak.in_soak_child(os.environ):
            self.skipTest("runs only in the child StoreSoakTest starts")
        self.token = secrets.token_hex(32)
        sink = open(os.devnull, "w", encoding="utf-8", newline="\n")  # noqa: SIM115 - closed by cleanup
        self.addCleanup(sink.close)
        self.server = store_server.make_server(
            port=0,
            token=self.token,
            database=fixtures.store_path(self),
            log=sink,
            clock=lambda: fixtures.NOW,
        )
        self.port = self.server.server_address[1]
        thread = threading.Thread(
            target=self.server.serve_forever, args=(0.02,), daemon=True
        )
        thread.start()
        self.addCleanup(thread.join, soak.CLIENT_TIMEOUT_S)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.busy = 0

    def status(self, method: str, path: str, body: bytes | None = None) -> int:
        """One request with the token; its status, `BUSY` for one the server refused.

        Past the cap the server answers 503 before it reads a byte and closes, so a body
        still being sent then meets a closed connection rather than the answer.
        """
        try:
            return self.sent(method, path, body)
        except ConnectionError:
            return BUSY

    def sent(self, method: str, path: str, body: bytes | None) -> int:
        """One request with the token, sent whole; its status."""
        connection = http.client.HTTPConnection(
            "127.0.0.1", self.port, timeout=soak.CLIENT_TIMEOUT_S
        )
        with closing(connection):
            connection.putrequest(
                method, path, skip_host=True, skip_accept_encoding=True
            )
            connection.putheader("Host", f"127.0.0.1:{self.port}")
            connection.putheader("Authorization", f"Token {self.token}")
            if body is not None:
                connection.putheader("Content-Length", str(len(body)))
            connection.endheaders(body)
            response = connection.getresponse()
            response.read()
            return response.status

    def served(self, method: str, path: str, body: bytes | None = None) -> int:
        """`status`, tried again while the server is full for at most `RETRY_WINDOW_S`."""
        deadline = time.monotonic() + RETRY_WINDOW_S
        code = self.status(method, path, body)
        while code == BUSY and time.monotonic() < deadline:
            # The retry interval of a request that met a full server.
            time.sleep(RETRY_S)
            code = self.status(method, path, body)
        return code

    def burst(self) -> None:
        """Open `BURST` connections at once; each past the cap must be answered 503 at once."""
        socks = [
            socket.create_connection(("127.0.0.1", self.port), timeout=QUICK_S)
            for _ in range(BURST)
        ]
        try:
            for sock in socks:
                answer = first_line(sock)
                if answer is not None:
                    self.assertIn(b" 503 ", answer)
                    self.busy += 1
        finally:
            for sock in socks:
                sock.close()

    def test_held_at_the_cap_it_serves_and_recovers(self) -> None:
        self.assertEqual(self.served("POST", store_server.SUBMIT_PATH, SAMPLE), 200)
        baseline = soak.usage_now()
        peak = baseline
        held = soak.DripPool(self.port, HELD)
        ends = time.monotonic() + soak.soak_seconds(os.environ)
        next_burst = time.monotonic() + BURST_EVERY_S
        served = 0
        try:
            while time.monotonic() < ends:
                held.tick(LOOP_WAIT_S)
                if time.monotonic() >= next_burst:
                    self.burst()
                    next_burst = time.monotonic() + BURST_EVERY_S
                self.assertEqual(
                    self.served("POST", store_server.SUBMIT_PATH, SAMPLE), 200
                )
                self.assertEqual(self.served("GET", store_server.VALIDATE_PATH), 200)
                served += 2
                peak = soak.peak_of(peak, soak.usage_now())
        finally:
            held.close()
        clients = HELD + BURST + 1
        self.assertLessEqual(peak.threads, baseline.threads + store_server.MAX_HANDLERS)
        self.assertLessEqual(
            peak.descriptors,
            baseline.descriptors + store_server.MAX_HANDLERS + clients + DB_MARGIN,
        )
        self.assertGreater(held.closes, 0, "no slow client was ever closed")
        self.assertGreater(self.busy, 0, "no burst ever met the cap")
        after = soak.settled(soak.usage_now, baseline)
        self.assertLessEqual(after.threads, baseline.threads, "threads stayed")
        self.assertLessEqual(
            after.descriptors, baseline.descriptors, "descriptors stayed"
        )
        self.assertEqual(self.served("GET", store_server.VALIDATE_PATH), 200)
        print(
            f"served {served}, closed {held.closes} slow, {self.busy} busy, peak {peak}"
        )


def first_line(sock: socket.socket) -> bytes | None:
    """The answer's first line within `QUICK_S`; None for a connection given a slot."""
    try:
        data = sock.recv(64)
    except TimeoutError:
        return None
    return data.split(b"\r\n", 1)[0]


class SwitchTest(unittest.TestCase):
    """Which processes run a soak, and for how long."""

    def test_the_soak_runs_only_when_asked(self) -> None:
        self.assertTrue(soak.soak_requested({soak.SOAK_VAR: "1"}))
        for environ in ({}, {soak.SOAK_VAR: "0"}, {soak.SOAK_VAR: "yes"}):
            with self.subTest(environ=environ):
                self.assertFalse(soak.soak_requested(environ))

    def test_only_the_marked_child_runs_the_soak_itself(self) -> None:
        self.assertTrue(soak.in_soak_child({soak.CHILD_VAR: "1"}))
        self.assertFalse(soak.in_soak_child({}))

    def test_the_length_defaults_and_may_be_set(self) -> None:
        self.assertEqual(soak.soak_seconds({}), soak.DEFAULT_SOAK_S)
        self.assertEqual(soak.soak_seconds({soak.SECONDS_VAR: "7.5"}), 7.5)

    def test_a_length_that_is_not_a_positive_number_is_refused(self) -> None:
        for text in ("0", "-3", "nan", "soon"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                soak.soak_seconds({soak.SECONDS_VAR: text})

    def test_only_a_platform_with_a_memory_reader_gets_a_bound(self) -> None:
        for platform in ("darwin", "linux"):
            self.assertEqual(soak.memory_bound(1024, platform), 1024)
        for platform in ("win32", "freebsd14"):
            with self.subTest(platform=platform):
                self.assertIsNone(soak.memory_bound(1024, platform))

    def test_the_child_is_marked_and_given_its_own_home(self) -> None:
        env = soak.child_env(
            {"PATH": "/usr/bin", "HOME": "/elsewhere"}, Path("/t"), 3.0
        )
        self.assertEqual(env["PATH"], "/usr/bin")
        self.assertEqual(env["HOME"], str(Path("/t")))
        self.assertEqual(
            (env[soak.CHILD_VAR], float(env[soak.SECONDS_VAR])), ("1", 3.0)
        )


class UsageTest(unittest.TestCase):
    """The readings, and the wait for them to settle."""

    @unittest.skipIf(
        sys.platform == "win32", "Windows has no /dev/fd descriptor listing"
    )
    def test_an_opened_file_is_one_more_descriptor(self) -> None:
        before = soak.open_descriptors()
        with open(os.devnull, "rb"):
            self.assertEqual(soak.open_descriptors(), before + 1)
        self.assertEqual(soak.open_descriptors(), before)

    def test_the_peak_keeps_each_count_s_largest(self) -> None:
        peak = soak.peak_of(soak.Usage(5, 1), soak.Usage(2, 9))
        self.assertEqual(peak, soak.Usage(5, 9))

    def test_a_settle_returns_once_both_counts_are_back(self) -> None:
        readings = iter([soak.Usage(9, 9), soak.Usage(3, 9), soak.Usage(3, 4)])
        now = soak.settled(lambda: next(readings), soak.Usage(3, 4), poll=0.0)
        self.assertEqual(now, soak.Usage(3, 4))

    def test_a_settle_that_times_out_returns_what_stayed(self) -> None:
        ticks = iter([0.0, 0.5, 2.0])
        now = soak.settled(
            lambda: soak.Usage(9, 1),
            soak.Usage(3, 4),
            timeout=1.0,
            poll=0.0,
            clock=lambda: next(ticks),
        )
        self.assertEqual(now, soak.Usage(9, 1))


class ReadableTest(unittest.TestCase):
    """Which sockets are ready to read."""

    def test_nothing_to_wait_on_is_nothing_ready(self) -> None:
        self.assertEqual(soak.readable([], 0.0), set())

    def test_only_a_socket_with_bytes_waiting_is_ready(self) -> None:
        ready, quiet = socket.socketpair()
        other, spare = socket.socketpair()
        for sock in (ready, quiet, other, spare):
            self.addCleanup(sock.close)
        quiet.sendall(b"x")  # lands on `ready`, its pair
        self.assertEqual(soak.readable([ready, other], 1.0), {ready})


class DripPoolTest(unittest.TestCase):
    """Slow clients against a bare listening socket the test accepts on."""

    def setUp(self) -> None:
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.listener.settimeout(soak.CLIENT_TIMEOUT_S)
        self.addCleanup(self.listener.close)
        self.claimed: list[tuple[int, int]] = []
        self.released: list[int] = []
        self.pool = soak.DripPool(
            self.listener.getsockname()[1],
            1,
            claim=lambda index, port: self.claimed.append((index, port)),
            release=self.released.append,
        )
        self.addCleanup(self.pool.close)

    def accept(self) -> socket.socket:
        conn = self.listener.accept()[0]
        self.addCleanup(conn.close)
        return conn

    def test_a_client_sends_its_head_then_drips(self) -> None:
        self.pool.tick(0.0)
        conn = self.accept()
        self.assertEqual(conn.recv(64), soak.DRIP_HEAD)
        self.pool.next_at[0] = 0.0
        self.pool.tick(0.0)
        self.assertEqual(conn.recv(64), b"a")
        self.assertEqual(self.claimed[0][0], 0)
        self.assertEqual(self.released, [])

    def test_a_client_the_server_closes_is_dropped_and_reconnects(self) -> None:
        self.pool.tick(0.0)
        self.accept().close()
        self.pool.tick(soak.CLIENT_TIMEOUT_S)
        self.assertEqual(self.pool.closes, 1)
        self.assertEqual(self.released, [self.claimed[0][1]])
        self.pool.next_at[0] = 0.0
        self.pool.tick(0.0)
        self.assertEqual(self.accept().recv(64), soak.DRIP_HEAD)
        self.assertEqual(len(self.claimed), 2)

    def test_a_drip_that_fails_drops_the_client(self) -> None:
        self.pool.tick(0.0)
        self.accept()
        sock = self.pool.sockets[0]
        assert sock is not None
        sock.shutdown(socket.SHUT_WR)  # any further send fails
        self.pool.next_at[0] = 0.0
        self.pool.tick(0.0)
        self.assertEqual(self.pool.closes, 1)

    def test_a_refused_connect_waits_before_trying_again(self) -> None:
        port = self.listener.getsockname()[1]
        self.listener.close()
        pool = soak.DripPool(port, 1, release=self.released.append)
        before = time.monotonic()
        pool.tick(0.0)
        self.assertIsNone(pool.sockets[0])
        self.assertEqual((pool.closes, len(self.released)), (0, 1))
        self.assertGreater(pool.next_at[0], before)


class ChildRunTest(unittest.TestCase):
    """The child run itself, on a trivial test, under a generous bound."""

    def test_a_child_runs_marked_with_its_own_home(self) -> None:
        if soak.memory_bound(1) is None:
            self.skipTest("bounded_run reads no memory on this platform")
        run = soak.run_soak_child(
            "test_store_soak.ChildProbe.test_probe",
            cwd=HERE,
            seconds=1.0,
            memory_limit=STORE_MEMORY_LIMIT,
        )
        self.assertEqual(run.returncode, 0, run.stderr[-2000:])
        self.assertIn("... ok", run.stderr)


class ChildProbe(unittest.TestCase):
    """What `ChildRunTest`'s child runs: it passes only inside a marked child."""

    def test_probe(self) -> None:
        if not soak.in_soak_child(os.environ):
            self.skipTest("runs only in the child ChildRunTest starts")
        home = Path(os.environ["HOME"]).resolve()
        self.assertTrue(
            home.is_relative_to(Path(tempfile.gettempdir()).resolve()), home
        )
        self.assertEqual(soak.soak_seconds(os.environ), 1.0)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
