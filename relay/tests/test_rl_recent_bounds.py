"""Tests for rl_recent's bounds: the shared `/recent` answer and each peer's cover read."""

from __future__ import annotations

import sqlite3
import sys
import threading
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

import _rl_fixtures  # noqa: F401 - puts src/ on sys.path before rl_recent
import rl_recent
import rl_tags
from ln_store_read import RecentAlbum
from rl_types import Art
from test_rl_recent import AGO_S, JPEG, RecentCase, album

if sys.platform == "win32":
    # POSIX only, as the relay is.
    raise unittest.SkipTest("the relay runs on POSIX only")  # pragma: only-on win32

#: The bound on every wait for a test thread, so a broken bound fails rather than hangs.
_WAIT_S = 5.0
#: How long a held store read stays in flight while other requests arrive.
_HOLD_S = 0.2
#: How many requests ask for `/recent` while one read is in flight.
_CONCURRENT = 8
#: Invented home-network peers, from the RFC 5737 documentation block.
NETWORK = tuple(f"192.0.2.{index}" for index in range(1, 9))
LOOPBACK = "127.0.0.1"


class SharedAnswerTest(RecentCase):
    """`answer` reads the store at most once per `RECENT_TTL_S`, however many ask."""

    def setUp(self) -> None:
        super().setUp()
        self.albums = (album(0), album(1))

    def test_a_second_answer_within_the_ttl_reads_nothing(self) -> None:
        first = self.table.answer()
        self.clock.advance(rl_recent.RECENT_TTL_S - 1)
        second = self.table.answer()
        self.assertEqual(self.limits, [rl_recent.RECENT_MAX])
        self.assertEqual(second["albums"], first["albums"])

    def test_the_last_listen_s_age_runs_on_while_shared(self) -> None:
        self.table.answer()
        self.clock.advance(2)
        self.assertEqual(self.table.answer()["last"]["ago_seconds"], AGO_S + 2)

    def test_an_expired_answer_reads_again(self) -> None:
        self.table.answer()
        self.clock.advance(rl_recent.RECENT_TTL_S)
        self.albums = (album(2), album(0), album(1))
        keys = [entry["key"] for entry in self.table.answer()["albums"]]
        self.assertEqual(len(self.limits), 2)
        self.assertEqual(len(keys), 3)

    def test_a_clock_set_back_reads_again(self) -> None:
        self.table.answer()
        self.clock.advance(-1)
        self.table.answer()
        self.assertEqual(len(self.limits), 2)

    def test_a_shared_answer_s_keys_stay_valid(self) -> None:
        (key, _) = [entry["key"] for entry in self.table.answer()["albums"]]
        self.clock.advance(rl_recent.RECENT_TTL_S - 1)
        self.table.answer()
        self.assertEqual(self.table.get(key), self.albums[0])

    def test_a_refused_read_is_shared_for_the_ttl_then_read_again(self) -> None:
        # The refusal is as cheap to share as an answer, and a store locked past
        # linernotes' wait must not make every request wait again.
        self.error = sqlite3.OperationalError("database is locked")
        self.assertEqual(self.table.answer(), {"albums": []})
        self.assertEqual(self.table.answer(), {"albums": []})
        self.assertEqual(self.problems, ["OperationalError"])
        self.error = None
        self.clock.advance(rl_recent.RECENT_TTL_S)
        self.assertEqual(len(self.table.answer()["albums"]), 2)
        self.assertEqual(len(self.limits), 2)

    def test_concurrent_requests_share_one_read(self) -> None:
        started, release = threading.Event(), threading.Event()
        real_read = self.read

        def held_read(limit: int) -> Sequence[RecentAlbum]:
            started.set()
            release.wait(timeout=_WAIT_S)
            return real_read(limit)

        self.table.read = held_read
        answers: list[object] = []
        threads = [
            threading.Thread(target=lambda: answers.append(self.table.answer()))
            for _ in range(_CONCURRENT)
        ]
        threads[0].start()
        self.assertTrue(started.wait(timeout=_WAIT_S))
        for thread in threads[1:]:
            thread.start()
        timer = threading.Timer(_HOLD_S, release.set)
        timer.start()
        timer.join(timeout=_WAIT_S)
        for thread in threads:
            thread.join(timeout=_WAIT_S)
        self.assertEqual(self.limits, [rl_recent.RECENT_MAX])
        self.assertEqual(len(answers), _CONCURRENT)
        self.assertEqual(len({str(answer) for answer in answers}), 1)

    def test_refresh_still_reads_every_time(self) -> None:
        self.table.answer()
        self.table.refresh()
        self.assertEqual(len(self.limits), 2)


class PeerCoverTest(RecentCase):
    """One cover read in flight per peer; loopback keeps a slot the network cannot take."""

    def setUp(self) -> None:
        super().setUp()
        self.albums = (album(file_path=str(self.mp3(art=JPEG))),)
        (self.key,) = self.keys()
        self.started = threading.Semaphore(0)
        self.release = threading.Event()
        self.real_read = rl_tags.read_tags
        self.threads: list[threading.Thread] = []
        patch = mock.patch.object(rl_tags, "read_tags", side_effect=self.held_read)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.finish_held_reads)

    def held_read(self, path: Path) -> rl_tags.FileTags:
        """A held thread's tag read signals it started, then waits for the release.

        The test's own thread reads at once, so its read never frees a held slot.
        """
        if threading.current_thread() is not threading.main_thread():
            self.started.release()
            self.release.wait(timeout=_WAIT_S)
        return self.real_read(path)

    def hold(self, *peers: str) -> None:
        """One cover read per peer in `peers`, each started and held inside its slot."""
        for peer in peers:
            thread = threading.Thread(
                target=self.table.cover, args=(self.key,), kwargs={"peer": peer}
            )
            thread.start()
            self.threads.append(thread)
            self.assertTrue(self.started.acquire(timeout=_WAIT_S))

    def finish_held_reads(self) -> None:
        self.release.set()
        for thread in self.threads:
            thread.join(timeout=_WAIT_S)

    def cover_now(self, peer: str) -> Art | None:
        """A cover read that finds its slot at once or is busy, never waiting long."""
        with mock.patch.object(rl_recent, "COVER_WAIT_S", 0.05):
            return self.table.cover(self.key, peer=peer)

    def test_a_peer_with_a_read_in_flight_waits_for_it(self) -> None:
        self.hold(NETWORK[0])
        with (
            mock.patch.object(rl_recent, "COVER_WAIT_S", 0.05),
            self.assertRaises(rl_recent.CoversBusy),
        ):
            self.table.cover(self.key, peer=NETWORK[0])

    def test_another_peer_reads_beside_a_looping_one(self) -> None:
        self.hold(NETWORK[0])
        self.assertEqual(self.cover_now(NETWORK[1]), JPEG)

    def test_a_mapped_address_is_the_same_peer(self) -> None:
        self.hold(NETWORK[0])
        with (
            mock.patch.object(rl_recent, "COVER_WAIT_S", 0.05),
            self.assertRaises(rl_recent.CoversBusy),
        ):
            self.table.cover(self.key, peer=f"::ffff:{NETWORK[0]}")

    def test_the_network_shares_cover_reads_max(self) -> None:
        self.hold(*NETWORK[: rl_recent.COVER_READS_MAX])
        with (
            mock.patch.object(rl_recent, "COVER_WAIT_S", 0.05),
            self.assertRaises(rl_recent.CoversBusy),
        ):
            self.table.cover(self.key, peer=NETWORK[rl_recent.COVER_READS_MAX])

    def test_loopback_reads_while_the_network_holds_every_slot(self) -> None:
        self.hold(*NETWORK[: rl_recent.COVER_READS_MAX])
        self.assertEqual(self.cover_now(LOOPBACK), JPEG)

    def test_loopback_addresses_are_one_peer(self) -> None:
        self.hold(LOOPBACK)
        with (
            mock.patch.object(rl_recent, "COVER_WAIT_S", 0.05),
            self.assertRaises(rl_recent.CoversBusy),
        ):
            self.table.cover(self.key, peer="::1")

    def test_a_read_that_raises_frees_its_turn(self) -> None:
        with (
            mock.patch.object(
                self.table, "_read_cover", side_effect=RuntimeError("invented")
            ),
            self.assertRaises(RuntimeError),
        ):
            self.table.cover(self.key, peer=NETWORK[0])
        self.assertEqual(self.cover_now(NETWORK[0]), JPEG)

    def test_a_finished_read_frees_its_peer(self) -> None:
        for _ in range(3):
            self.assertEqual(self.table.cover(self.key, peer=NETWORK[0]), JPEG)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
