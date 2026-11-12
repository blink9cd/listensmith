"""Tests for rl_fetch: the one background artist fetch, against a fake `fetch_now`.

`ln_read.fetch_now` is patched for every test, so nothing here takes linernotes' lock or
reaches a network; the socket tripwire `_rl_fixtures` installs backs that up.
"""

from __future__ import annotations

import threading
import time
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest import mock

import _rl_fixtures
import ln_read
import rl_fetch
from ln_types import ArtistSeed, Outcome

ARTIST = _rl_fixtures.ARTIST
OTHER = "The Invented Tide"
#: How long a test waits for the worker before it fails.
WAIT_S = 5.0


def seed(name: str = ARTIST) -> ArtistSeed:
    return ArtistSeed(name, frozenset({_rl_fixtures.ALBUM}))


def wait_for(condition: Callable[[], bool]) -> bool:
    """Poll `condition` until it holds or `WAIT_S` passes; whether it held."""
    deadline = time.monotonic() + WAIT_S
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return condition()


class FakeFetchNow:
    """Stands in for `ln_read.fetch_now`: records each call, then answers `state`.

    While `gate` is clear a call waits on it (bounded), so a test can hold the worker
    busy; `started` is set when a call begins.
    """

    def __init__(self, state: str = "sure") -> None:
        self.state = state
        self.calls: list[tuple[Path, str, object]] = []
        self.gate = threading.Event()
        self.gate.set()
        self.started = threading.Event()
        self.error: Exception | None = None

    def __call__(self, home: Path, seed: ArtistSeed, *, fetch: object) -> Outcome:
        self.calls.append((home, seed.name, fetch))
        self.started.set()
        self.gate.wait(timeout=WAIT_S)
        if self.error is not None:
            raise self.error
        return Outcome(seed.name.lower(), seed.name, self.state, "invented detail")


def fake_fetcher(url: str, timeout: float) -> bytes:  # pragma: no cover - never called
    raise AssertionError("the fake fetch_now never fetches")


class WorkerCase(unittest.TestCase):
    def setUp(self) -> None:
        self.home = _rl_fixtures.temp_home(self)
        self.fake = FakeFetchNow()
        patcher = mock.patch.object(ln_read, "fetch_now", self.fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.done: list[str] = []
        self.problems: list[str] = []
        self.worker = rl_fetch.FetchWorker(
            self.home, fake_fetcher, self.done.append, on_problem=self.problems.append
        )
        self.addCleanup(self.worker.stop)
        self.addCleanup(self.fake.gate.set)

    def hold_busy(self) -> None:
        """Submit one artist and wait until the worker is inside its fetch."""
        self.fake.gate.clear()
        self.assertTrue(self.worker.submit(seed("Busy Harbor")))
        self.assertTrue(self.fake.started.wait(timeout=WAIT_S))


class SubmitTest(WorkerCase):
    def test_a_submitted_artist_is_fetched_with_the_home_and_fetcher(self) -> None:
        self.assertTrue(self.worker.submit(seed()))
        self.assertTrue(wait_for(lambda: self.done == [ARTIST]))
        self.assertEqual(self.fake.calls, [(self.home, ARTIST, fake_fetcher)])

    def test_an_artist_queued_or_in_flight_is_not_submitted_again(self) -> None:
        self.hold_busy()
        self.assertFalse(self.worker.submit(seed("Busy Harbor")))
        self.assertTrue(self.worker.submit(seed()))
        self.assertFalse(self.worker.submit(seed()))
        self.fake.gate.set()
        self.assertTrue(wait_for(lambda: len(self.done) == 2))
        self.assertEqual(
            [name for _, name, _ in self.fake.calls], ["Busy Harbor", ARTIST]
        )

    def test_after_its_fetch_an_artist_may_be_submitted_again(self) -> None:
        self.worker.submit(seed())
        self.assertTrue(wait_for(lambda: self.done == [ARTIST]))
        self.assertTrue(wait_for(lambda: self.worker.submit(seed())))
        self.assertTrue(wait_for(lambda: self.done == [ARTIST, ARTIST]))

    def test_a_full_queue_drops_the_artist(self) -> None:
        self.hold_busy()
        for index in range(rl_fetch.QUEUE_LIMIT):
            self.assertTrue(self.worker.submit(seed(f"Invented {index}")))
        self.assertFalse(self.worker.submit(seed()))
        self.fake.gate.set()
        self.assertTrue(wait_for(lambda: len(self.done) == rl_fetch.QUEUE_LIMIT + 1))
        self.assertNotIn(ARTIST, self.done)
        self.assertTrue(self.worker.submit(seed()))


class OutcomeTest(WorkerCase):
    def test_failed_is_named_and_not_done(self) -> None:
        self.fake.state = "failed"
        self.worker.submit(seed())
        self.assertTrue(wait_for(lambda: self.problems == ["fetch_failed"]))
        self.assertTrue(wait_for(lambda: not self.worker.busy))
        self.assertEqual(self.done, [])

    def test_every_other_outcome_is_done_skipped_included(self) -> None:
        # A skipped fetch may mean a concurrent linernotes run fetched the artist.
        for state in ("sure", "review", "no_match", "skipped"):
            with self.subTest(state=state):
                self.fake.state = state
                self.worker.submit(seed(state))
                self.assertTrue(wait_for(lambda: state in self.done))
        self.assertEqual(self.problems, [])

    def test_a_raising_on_problem_does_not_end_the_worker(self) -> None:
        def fail(_cls: str) -> None:
            raise ValueError("invented")

        worker = rl_fetch.FetchWorker(
            self.home, fake_fetcher, self.done.append, on_problem=fail
        )
        self.addCleanup(worker.stop)
        self.fake.state = "failed"
        worker.submit(seed(OTHER))
        self.assertTrue(wait_for(lambda: len(self.fake.calls) == 1))
        self.assertTrue(wait_for(lambda: not worker.busy))
        self.assertTrue(worker.running)
        self.fake.state = "sure"
        worker.submit(seed())
        self.assertTrue(wait_for(lambda: self.done == [ARTIST]))

    def test_an_error_is_named_by_class_and_the_worker_goes_on(self) -> None:
        self.fake.error = RuntimeError("invented")
        self.worker.submit(seed(OTHER))
        self.assertTrue(wait_for(lambda: self.problems == ["RuntimeError"]))
        self.fake.error = None
        self.worker.submit(seed())
        self.assertTrue(wait_for(lambda: self.done == [ARTIST]))
        self.assertTrue(self.worker.running)

    def test_an_on_done_error_does_not_end_the_worker(self) -> None:
        def fail(_artist: str) -> None:
            raise ValueError("invented")

        worker = rl_fetch.FetchWorker(
            self.home, fake_fetcher, fail, on_problem=self.problems.append
        )
        self.addCleanup(worker.stop)
        worker.submit(seed())
        self.assertTrue(wait_for(lambda: self.problems == ["ValueError"]))
        self.assertTrue(worker.running)

    def test_no_problem_carries_a_name_or_detail(self) -> None:
        self.fake.state = "failed"
        self.worker.submit(seed())
        self.assertTrue(wait_for(lambda: bool(self.problems)))
        for problem in self.problems:
            for leak in (ARTIST, "invented", str(self.home)):
                self.assertNotIn(leak, problem)

    def test_the_default_on_problem_is_silent(self) -> None:
        self.fake.state = "failed"
        worker = rl_fetch.FetchWorker(self.home, fake_fetcher, self.done.append)
        self.addCleanup(worker.stop)
        worker.submit(seed())
        self.assertTrue(wait_for(lambda: len(self.fake.calls) == 1))
        self.assertTrue(wait_for(lambda: not worker.busy))
        self.assertEqual(self.done, [])


class StopTest(WorkerCase):
    def test_an_idle_worker_stops_within_its_timeout(self) -> None:
        started = time.monotonic()
        self.worker.stop(timeout_s=WAIT_S)
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertFalse(self.worker.running)

    def test_a_busy_worker_is_waited_for_no_longer_than_the_timeout(self) -> None:
        self.hold_busy()
        started = time.monotonic()
        self.worker.stop(timeout_s=0.2)
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertTrue(self.worker.running)
        self.fake.gate.set()
        self.assertTrue(wait_for(lambda: not self.worker.running))
        self.assertEqual(self.done, [])  # a fetch that ends after stop reports nothing

    def test_a_stopped_worker_takes_nothing_and_stops_again_quietly(self) -> None:
        self.worker.stop()
        self.assertFalse(self.worker.submit(seed()))
        self.worker.stop()
        self.assertEqual(self.fake.calls, [])

    def test_the_thread_is_a_daemon(self) -> None:
        self.assertTrue(self.worker.daemon)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
