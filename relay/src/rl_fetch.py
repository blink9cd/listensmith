"""The relay's one background artist fetch: linernotes' `fetch_now`, off the relay thread.

`FetchWorker` runs one daemon thread over a queue of at most `QUEUE_LIMIT` artists. Each
is fetched with `ln_read.fetch_now` and the one fetcher the worker was built with, so
MusicBrainz's one request a second holds across calls (`linernotes.md`, "The read API").
An artist already queued or being fetched is not taken again, and a full queue drops the
artist; either way `submit` answers False, and the caller tries again on that artist's
next new play, no sooner.

After every outcome but `failed`, `on_done(artist)` runs on the worker's thread, so
the caller can refresh the tracks that show the artist and push a fresh `now` event. That
includes `skipped`: a concurrent linernotes run may have just fetched the artist, and a
refresh that finds nothing new changes nothing. A `failed` outcome is named to
`on_problem` as `fetch_failed`, and an exception from the fetch or from `on_done` by its
type name; never the artist or the outcome's detail. `on_problem` is itself guarded, so a
callback that raises cannot end the thread.

`fetch_now` is called without `retry_failed`, so linernotes' own `retry_at` backoff still
applies: an artist that failed recently answers `skipped` until its retry time, however
often the relay hands it over.

`stop` asks the thread to end and waits at most its timeout: the thread polls its queue
every `POLL_S`, so an idle worker ends within that, and a fetch in flight finishes on the
daemon thread without holding up the relay's exit. Such a fetch never runs `on_done`
after `stop`, but may still name a problem to `on_problem`.

Entry point assumptions: imported only, with `src/` on `sys.path` through `rl_libs`.
"""

from __future__ import annotations

import queue
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Final

import rl_libs  # noqa: F401 - puts linernotes' src/ on sys.path before ln_read
import ln_read
from ln_http import Fetcher
from ln_types import ArtistSeed

#: The most artists waiting to be fetched; one more is dropped.
QUEUE_LIMIT: Final = 32
#: How often the idle thread looks up from its queue to see whether it should stop.
POLL_S: Final = 0.1
#: The outcome that runs no `on_done`, so the artist is retried on its next new play.
FAILED: Final = "failed"
#: The prefix of a failed fetch's reported name, as in `fetch_failed`.
OUTCOME_PREFIX: Final = "fetch_"


class FetchWorker:
    """One daemon thread fetching the artists it is handed, one at a time."""

    def __init__(
        self,
        home: Path,
        fetch: Fetcher,
        on_done: Callable[[str], None],
        *,
        on_problem: Callable[[str], None] = lambda _cls: None,
    ) -> None:
        """Start the thread; it fetches into linernotes' data under `home` with `fetch`."""
        self._home = home
        self._fetch = fetch
        self._on_done = on_done
        self._on_problem = on_problem
        self._queue: queue.Queue[tuple[str, Callable[[], None]]] = queue.Queue(
            maxsize=QUEUE_LIMIT
        )
        self._pending: set[str] = set()
        self._lock = threading.Lock()
        self._stopping = threading.Event()
        self._thread = threading.Thread(
            target=self._run, name="listensmith-artist-fetch", daemon=True
        )
        self._thread.start()

    @property
    def running(self) -> bool:
        """Whether the worker's thread is still alive."""
        return self._thread.is_alive()

    @property
    def busy(self) -> bool:
        """Whether an artist is queued or being fetched."""
        with self._lock:
            return bool(self._pending)

    @property
    def daemon(self) -> bool:
        """Whether the worker's thread is a daemon, so it never holds up the exit."""
        return self._thread.daemon

    def submit(self, seed: ArtistSeed) -> bool:
        """Queue `seed` for a fetch; False when stopped, already queued or in flight, or full."""
        return self.submit_task(seed.name, lambda: self._fetch_one(seed))

    def submit_task(self, key: str, work: Callable[[], None]) -> bool:
        """Queue one background `work` callable keyed by `key`; False if duplicate, stopped, or full."""
        with self._lock:
            if self._stopping.is_set() or key in self._pending:
                return False
            try:
                self._queue.put_nowait((key, work))
            except queue.Full:
                return False
            self._pending.add(key)
            return True

    def stop(self, timeout_s: float = 5.0) -> None:
        """Ask the thread to end and wait at most `timeout_s` for it; queued artists drop."""
        self._stopping.set()
        self._thread.join(timeout=timeout_s)

    def _run(self) -> None:
        """The thread: take the next queued job, run it, until asked to stop."""
        while not self._stopping.is_set():
            try:
                key, work = self._queue.get(timeout=POLL_S)
            except queue.Empty:
                continue
            try:
                work()
            except Exception as error:  # noqa: BLE001 - the one worker must outlive any one job
                self._report(type(error).__name__)
            finally:
                with self._lock:
                    self._pending.discard(key)

    def _fetch_one(self, seed: ArtistSeed) -> None:
        """Fetch `seed`, then report the outcome by class or run `on_done`."""
        try:
            outcome = ln_read.fetch_now(self._home, seed, fetch=self._fetch)
            if outcome.state == FAILED:
                self._report(OUTCOME_PREFIX + outcome.state)
            elif not self._stopping.is_set():
                self._on_done(seed.name)
        except Exception as error:  # noqa: BLE001 - the one worker must outlive any one artist
            # An escape would end the thread silently and every later fetch with it; the
            # class is named so the caller logs it, as every other failure is.
            self._report(type(error).__name__)

    def _report(self, problem: str) -> None:
        """Name `problem` to `on_problem`; a callback that raises is the one thing dropped."""
        try:
            self._on_problem(problem)
        except Exception:  # noqa: BLE001 - the reporting channel itself failed
            # There is nowhere left to report to, and the one worker must go on.
            return
