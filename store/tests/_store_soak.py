"""What the store's and the relay's on-demand soak tests share: switches, readings, clients.

A soak holds many slow clients at a server's connection cap for minutes while real
requests keep being served, then checks that the server's threads and open descriptors
return to where they started. Each soak runs in a child interpreter under
`bounded_run.run_bounded`'s `memory_limit=`, whose watchdog reads the whole child's
resident footprint throughout, so a resident size that climbs past the bound fails the
soak (`run_soak_child`). That watchdog is the only memory reading: this module reads
threads and descriptors, never memory.

Nothing here runs in the gate loop. A soak runs only with `LISTENSMITH_SOAK=1`
(`soak_requested`), for `LISTENSMITH_SOAK_SECONDS` seconds (`soak_seconds`); the child
classes run only inside the child `run_soak_child` starts (`in_soak_child`). Each skip
is taken per test, never for a whole class, so a suite file run alone still runs its
tests, as skips.

Entry point assumptions: imported only, by `test_store_soak` and the relay's
`test_rl_soak`, after each suite's own fixtures; `bounded_run` is already on `sys.path`
through the role's library bootstrap. Every client connects to 127.0.0.1 only.
"""

from __future__ import annotations

import os
import selectors
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Final, NamedTuple

import bounded_run

#: The switch that runs the soak tests; any other value, or none, skips them.
SOAK_VAR: Final = "LISTENSMITH_SOAK"
#: How long each server's soak lasts, in seconds; unset means `DEFAULT_SOAK_S`.
SECONDS_VAR: Final = "LISTENSMITH_SOAK_SECONDS"
#: Set only in the child `run_soak_child` starts, where the soak itself runs.
CHILD_VAR: Final = "LISTENSMITH_SOAK_CHILD"
#: Minutes, as the soak is meant to last: long enough for many header deadlines to pass.
DEFAULT_SOAK_S: Final = 120.0
#: How long the child may take beyond the soak: its setup, then the settle below.
CHILD_SLACK_S: Final = 120.0
#: How long the threads and descriptors may take to return once every client has gone.
SETTLE_S: Final = 40.0
#: How often a settle reads them again.
SETTLE_POLL_S: Final = 0.1
#: The gap between two dripped header bytes: far under the header deadline, so every
#: read succeeds and only the deadline closes the connection.
DRIP_S: Final = 0.5
#: How long a slow client waits before connecting again after the server closed it.
RECONNECT_S: Final = 0.2
#: How long any one client socket operation may block.
CLIENT_TIMEOUT_S: Final = 10.0
#: What a slow client sends first: a request line and the start of a header it never ends.
DRIP_HEAD: Final = b"GET / HTTP/1.1\r\nX-Drip: "
#: Where `open_descriptors` lists this process's descriptors, by platform.
_FD_DIRS: Final = (Path("/dev/fd"), Path("/proc/self/fd"))


def soak_requested(environ: Mapping[str, str]) -> bool:
    """Whether `environ` asks for the soak tests."""
    return environ.get(SOAK_VAR) == "1"


def in_soak_child(environ: Mapping[str, str]) -> bool:
    """Whether this process is the child `run_soak_child` started."""
    return environ.get(CHILD_VAR) == "1"


def soak_seconds(environ: Mapping[str, str]) -> float:
    """The soak's length from `environ`; ValueError for one that is not a positive number."""
    text = environ.get(SECONDS_VAR)
    if text is None:
        return DEFAULT_SOAK_S
    seconds = float(text)
    if not seconds > 0:  # also refuses NaN
        raise ValueError(f"{SECONDS_VAR} must be a positive number of seconds")
    return seconds


#: The platforms `bounded_run` has a memory reader for; it refuses a bound on any other.
_BOUNDED_PLATFORMS: Final = frozenset({"darwin", "linux"})


def memory_bound(limit: int, platform: str = sys.platform) -> int | None:
    """`limit` where `bounded_run` can enforce it; None elsewhere, Windows included."""
    return limit if platform in _BOUNDED_PLATFORMS else None


class Usage(NamedTuple):
    """What a soak counts in its own process: live threads and open descriptors."""

    threads: int
    descriptors: int


def open_descriptors() -> int:
    """How many descriptors this process holds open, from the platform's own listing."""
    for folder in _FD_DIRS:
        if folder.is_dir():
            return len(os.listdir(folder))
    raise OSError("no descriptor listing on this platform")


def usage_now() -> Usage:
    """This process's threads and open descriptors, read now."""
    return Usage(threading.active_count(), open_descriptors())


def peak_of(peak: Usage, now: Usage) -> Usage:
    """The larger of each count in `peak` and `now`."""
    return Usage(max(peak.threads, now.threads), max(peak.descriptors, now.descriptors))


def settled(
    read: Callable[[], Usage],
    baseline: Usage,
    *,
    timeout: float = SETTLE_S,
    poll: float = SETTLE_POLL_S,
    clock: Callable[[], float] = time.monotonic,
) -> Usage:
    """Read until both counts are back at or under `baseline`, or `timeout` passes.

    Returns the last reading, so a caller asserting it is at or under `baseline` sees the
    counts that stayed when it is not.
    """
    deadline = clock() + timeout
    now = read()
    while (
        now.threads > baseline.threads or now.descriptors > baseline.descriptors
    ) and (clock() < deadline):
        # The poll interval of a settle with no ready-signal to wait on.
        time.sleep(poll)
        now = read()
    return now


def child_env(environ: Mapping[str, str], home: Path, seconds: float) -> dict[str, str]:
    """The child's environment: `environ`, marked as the child, with `home` as its HOME.

    A HOME of its own keeps anything that falls back to the home folder off the real one.
    """
    env = dict(environ)
    env.update({CHILD_VAR: "1", SECONDS_VAR: repr(seconds), "HOME": str(home)})
    return env


def run_soak_child(
    test_id: str, *, cwd: Path, seconds: float, memory_limit: int
) -> subprocess.CompletedProcess[str]:
    """Run one child soak test under `memory_limit` bytes; its completed run.

    Raises `bounded_run.MemoryLimitExceeded` once the child's resident footprint passes
    the bound, and `subprocess.TimeoutExpired` past the soak plus `CHILD_SLACK_S`.
    """
    argv = [sys.executable, "-m", "unittest", "-v", test_id]
    with tempfile.TemporaryDirectory() as home:
        return bounded_run.run_bounded(
            argv,
            timeout=seconds + CHILD_SLACK_S,
            cwd=cwd,
            env=child_env(os.environ, Path(home), seconds),
            memory_limit=memory_limit,
        )


class DripPool:
    """`size` slow clients, each dripping a header and connecting again once closed.

    Each client binds its local port before it connects and hands that port to `claim`, so
    a server under test can tell which peer it stands for before the connection is
    accepted; `release` gets the port back once the client is closed. `closes` counts the
    connections the server ended, at its header deadline or at its cap.
    """

    def __init__(
        self,
        port: int,
        size: int,
        *,
        claim: Callable[[int, int], None] = lambda _index, _port: None,
        release: Callable[[int], None] = lambda _port: None,
    ) -> None:
        """Hold `size` clients of the server on 127.0.0.1:`port`, none connected yet."""
        self.port = port
        self.claim = claim
        self.release = release
        self.sockets: list[socket.socket | None] = [None] * size
        self.next_at = [0.0] * size
        self.closes = 0

    def open(self, index: int, now: float) -> None:
        """Connect client `index` and send its unfinished head."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(CLIENT_TIMEOUT_S)
        sock.bind(("127.0.0.1", 0))
        local = int(sock.getsockname()[1])
        self.claim(index, local)
        try:
            sock.connect(("127.0.0.1", self.port))
            sock.sendall(DRIP_HEAD)
        except OSError:
            self.drop_socket(sock)
            self.next_at[index] = now + RECONNECT_S
            return
        self.sockets[index] = sock
        self.next_at[index] = now + DRIP_S

    def drop_socket(self, sock: socket.socket) -> None:
        """Close `sock` and give its port back."""
        self.release(int(sock.getsockname()[1]))
        sock.close()

    def drop(self, index: int, now: float) -> None:
        """Close client `index`, counted as a server close, and wait before reconnecting."""
        sock = self.sockets[index]
        if sock is not None:
            self.drop_socket(sock)
        self.sockets[index] = None
        self.closes += 1
        self.next_at[index] = now + RECONNECT_S

    def tick(self, wait: float) -> None:
        """Wait up to `wait` for a close, then drop the closed, drip, and reconnect."""
        ready = readable([sock for sock in self.sockets if sock is not None], wait)
        now = time.monotonic()
        for index, sock in enumerate(self.sockets):
            due = now >= self.next_at[index]
            if sock is None:
                if due:
                    self.open(index, now)
            elif sock in ready:
                # An unfinished head is never answered, so readable means the server is
                # closing it: at its deadline, unanswered, or past its cap, with a refusal.
                self.drop(index, now)
            elif due:
                if drip(sock):
                    self.next_at[index] = now + DRIP_S
                else:
                    self.drop(index, now)

    def close(self) -> None:
        """Close every client."""
        for index, sock in enumerate(self.sockets):
            if sock is not None:
                self.drop_socket(sock)
                self.sockets[index] = None


def readable(socks: Sequence[socket.socket], wait: float) -> set[socket.socket]:
    """Which of `socks` have something to read, or have closed, within `wait` seconds.

    Through `selectors`, not `select.select`, which refuses a descriptor past
    `FD_SETSIZE`: a soak that leaks descriptors must fail on its own check, not on that.
    """
    if not socks:
        time.sleep(wait)  # nothing to wait on, so the wait is the loop's pace
        return set()
    with selectors.DefaultSelector() as selector:
        for sock in socks:
            selector.register(sock, selectors.EVENT_READ, sock)
        ready: set[socket.socket] = {key.data for key, _ in selector.select(wait)}
    return ready


def drip(sock: socket.socket) -> bool:
    """Send one more header byte; False when the server already closed the connection."""
    try:
        sock.sendall(b"a")
    except OSError:
        return False
    return True
