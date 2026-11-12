"""Tests for rl_tracks' `/lyrics` bodies: encoded once, counted against the held budget.

A body is encoded the first time a page asks for it and kept on its track, so the table
counts its bytes with the art's: crafted large bodies across many tracks keep the held
total within the budget by dropping the oldest. A cached body answers without a lock,
and one track's encode never holds up another's. Every lyric is invented.
"""

from __future__ import annotations

import sys
import threading
import unittest
from typing import Any
from unittest import mock

import _rl_fixtures
import ln_cache
import ln_names
import ln_paths
import rl_tracks
from rl_types import Lyrics, NowRecord, UntimedLyrics

if sys.platform == "win32":
    # POSIX only, as the relay is.
    raise unittest.SkipTest("the relay runs on POSIX only")  # pragma: only-on win32

ARTIST, TITLE = _rl_fixtures.ARTIST, _rl_fixtures.TITLE
#: The characters of each crafted lyric: its body is a little longer once encoded.
LYRIC_CHARS = 1000
#: How many crafted tracks a budget-test page asks for, far past what the budget holds.
TRACK_COUNT = 10
#: How many crafted bodies the patched budget holds at once.
BODIES_HELD = 3
#: The longest a test waits on another thread before calling it stuck, in seconds.
WAIT_SECONDS = 10.0


def stream(index: int) -> NowRecord:
    """An invented stream record, distinct per `index`."""
    return _rl_fixtures.now_record(file_path=None, title=f"{TITLE} {index}")


def lyric(index: int) -> UntimedLyrics:
    """An invented lyric of `LYRIC_CHARS` characters, distinct per `index`."""
    return UntimedLyrics(f"{index:04d}" + "x" * (LYRIC_CHARS - 4))


class BodyCase(unittest.TestCase):
    def setUp(self) -> None:
        home = _rl_fixtures.temp_home(self)
        self.paths = ln_paths.paths_for(home)
        self.tracks = rl_tracks.Tracks(roots=[], ln_paths=self.paths)

    def resolve(self, index: int, lyrics: Lyrics = None) -> rl_tracks.Resolved:
        """Track `index` resolved as if its file held `lyrics`."""
        read = (lyrics if lyrics is not None else lyric(index), None)
        with mock.patch.object(self.tracks, "_read", return_value=read):
            return self.tracks.resolve(stream(index))

    def held_body_bytes(self, keys: list[str]) -> int:
        """The bytes of every held track's cached body among `keys`."""
        held = [self.tracks.get(key) for key in keys]
        return sum(len(r.held_body() or b"") for r in held if r is not None)


class LyricsBodyTest(BodyCase):
    def test_the_body_is_encoded_once_and_kept(self) -> None:
        resolved = self.resolve(0, UntimedLyrics("Harbor lights"))
        with mock.patch.object(
            rl_tracks, "lyrics_json", wraps=rl_tracks.lyrics_json
        ) as encode:
            first = self.tracks.lyrics_body(resolved)
            self.assertIs(self.tracks.lyrics_body(resolved), first)
        self.assertEqual(encode.call_count, 1)
        self.assertEqual(first, b'{"kind": "untimed", "text": "Harbor lights"}')
        self.assertEqual(self.tracks.held_bytes, len(first))

    def test_large_bodies_across_many_tracks_stay_within_the_budget(self) -> None:
        # Regression: only art counted, so 64 tracks could each keep a body of tens of
        # megabytes. Each body counts now, and past the budget the oldest tracks drop.
        probe = self.resolve(TRACK_COUNT)  # a body of the same size, held first
        body_bytes = len(self.tracks.lyrics_body(probe))
        budget = BODIES_HELD * body_bytes + body_bytes // 2
        keys = [probe.key]
        with mock.patch.object(rl_tracks, "HELD_BUDGET_BYTES", budget):
            for index in range(TRACK_COUNT):
                resolved = self.resolve(index)
                keys.append(resolved.key)
                self.tracks.lyrics_body(resolved)
                self.assertLessEqual(self.tracks.held_bytes, budget)
                self.assertEqual(self.tracks.held_bytes, self.held_body_bytes(keys))
        held = [key for key in keys if self.tracks.get(key) is not None]
        self.assertEqual(held, keys[-BODIES_HELD:])

    def test_a_body_for_a_dropped_track_answers_uncounted(self) -> None:
        old = self.resolve(0)
        with mock.patch.object(rl_tracks, "CAPACITY", 1):
            self.resolve(1)
        self.assertIsNone(self.tracks.get(old.key))
        self.assertTrue(self.tracks.lyrics_body(old).startswith(b'{"kind": "untimed"'))
        self.assertEqual(self.tracks.held_bytes, 0)

    def test_a_refreshed_track_s_old_body_stops_counting(self) -> None:
        with mock.patch.object(self.tracks, "_read", return_value=(None, None)):
            resolved = self.tracks.resolve(stream(0))
        self.tracks.lyrics_body(resolved)
        self.assertGreater(self.tracks.held_bytes, 0)
        self.hold_artist()
        self.assertEqual(self.tracks.refresh_artist(ARTIST), [resolved.key])
        self.assertEqual(self.tracks.held_bytes, 0)

    def hold_artist(self) -> None:
        """A sure artist with a summary in linernotes' cache."""
        conn = ln_cache.open_cache(self.paths.cache_db)
        try:
            ln_cache.put_artist(
                conn,
                key=ln_names.artist_key(ARTIST),
                name=ARTIST,
                state="sure",
                now=1793000000,
                summary="An invented band.",
            )
        finally:
            conn.close()


class BodyLockTest(BodyCase):
    def test_a_body_kept_while_waiting_on_the_lock_is_not_encoded_again(self) -> None:
        # Two first requests at once: the second finds the first's body under the lock.
        resolved = self.resolve(0)
        with (
            mock.patch.object(
                rl_tracks.Resolved, "held_body", side_effect=[None, b"kept"]
            ),
            mock.patch.object(rl_tracks, "lyrics_json") as encode,
        ):
            self.assertEqual(self.tracks.lyrics_body(resolved), b"kept")
        encode.assert_not_called()

    def test_one_track_s_encode_holds_up_no_other_track(self) -> None:
        cached, slow, other = self.resolve(0), self.resolve(1), self.resolve(2)
        self.tracks.lyrics_body(cached)
        started, release = threading.Event(), threading.Event()
        real = rl_tracks.lyrics_json

        def blocking(lyrics: Lyrics) -> Any:
            if lyrics == slow.lyrics:
                started.set()
                release.wait(WAIT_SECONDS)
            return real(lyrics)

        with mock.patch.object(rl_tracks, "lyrics_json", blocking):
            encoding = threading.Thread(target=self.tracks.lyrics_body, args=(slow,))
            encoding.start()
            self.addCleanup(encoding.join, WAIT_SECONDS)
            self.addCleanup(release.set)
            self.assertTrue(started.wait(WAIT_SECONDS))
            askers = [
                threading.Thread(target=self.tracks.lyrics_body, args=(resolved,))
                for resolved in (cached, other)
            ]
            for asker in askers:
                asker.start()
            for asker in askers:
                asker.join(WAIT_SECONDS / 4)
            stuck = [asker.is_alive() for asker in askers]
            release.set()
            for asker in askers:
                asker.join(WAIT_SECONDS)
            self.assertEqual(stuck, [False, False])


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
