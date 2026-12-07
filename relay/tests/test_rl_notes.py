"""Tests for rl_notes, and the recheck that reads a held track's late notes again.

linernotes' watch fetches album and song notes about a minute after a play is stored, so a
track resolved before then holds none. `Tracks.resolve` re-reads a held track's missing
album, song, and artist notes once they are `NOTES_RECHECK_S` old, and the relay's next
submit pushes the changed flags. `ln_read` and `ln_song_read` are patched to answer None
and then invented notes. Every name, title, and summary here is invented.
"""

from __future__ import annotations

import json
import unittest
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any, cast
from unittest import mock

import _rl_fixtures
import ln_paths
import ln_read
import ln_song_read
import rl_events
import rl_feed
import rl_notes
import rl_relay
import rl_tracks
import test_rl_album
import test_rl_song
from ln_read import ArtistInfo
from rl_types import NowRecord

ARTIST = _rl_fixtures.ARTIST
RECHECK_S = rl_tracks.NOTES_RECHECK_S
ARTIST_INFO = ArtistInfo(ARTIST, "sure", None, "An invented band.", None, None, None)


class Reads:
    """Patched linernotes reads, each answering its queue in turn and counting calls."""

    def __init__(self) -> None:
        self.album: list[object] = [None, test_rl_album.notes()]
        self.song: list[object] = [None, test_rl_song.notes()]
        self.artist: list[object] = [None, ARTIST_INFO]
        self.mocks: dict[str, mock.MagicMock] = {}

    @contextmanager
    def patched(self) -> Iterator[None]:
        with ExitStack() as stack:
            for module, name, queue in (
                (ln_read, "album_info", self.album),
                (ln_song_read, "song_info", self.song),
                (ln_read, "artist_info", self.artist),
            ):
                self.mocks[name] = stack.enter_context(
                    mock.patch.object(module, name, side_effect=self.answer(queue))
                )
            yield

    @staticmethod
    def answer(queue: list[object]) -> Any:
        def next_answer(*_args: object) -> object:
            return queue.pop(0) if len(queue) > 1 else queue[0]

        return next_answer

    def calls(self) -> tuple[int, int, int]:
        """How many times album, song, and artist notes were read."""
        counts = [self.mocks[name].call_count
                  for name in ("album_info", "song_info", "artist_info")]  # fmt: skip
        return counts[0], counts[1], counts[2]


class HasPanelTest(unittest.TestCase):
    def artist(self, **parts: Any) -> ArtistInfo:
        fields: dict[str, Any] = {
            "summary": None, "page_url": None, "photo": None, **parts,
        }  # fmt: skip
        return ArtistInfo(ARTIST, "sure", None, credit=None, **fields)

    def test_each_part_alone_makes_a_panel(self) -> None:
        for parts in (
            {"summary": "An invented band."},
            {"page_url": "https://en.wikipedia.org/wiki/Invented"},
            {"photo": Path("/invented/photos/a.jpg")},
        ):
            with self.subTest(parts=parts):
                self.assertTrue(rl_notes.has_panel(self.artist(**parts)))

    def test_nothing_held_is_no_panel(self) -> None:
        self.assertFalse(rl_notes.has_panel(self.artist()))
        self.assertFalse(rl_notes.has_panel(None))


class RecheckTest(unittest.TestCase):
    def setUp(self) -> None:
        self.home = _rl_fixtures.temp_home(self)
        self.clock = _rl_fixtures.FakeClock()
        self.tracks = rl_tracks.Tracks(
            roots=[self.home / "Music"], ln_paths=ln_paths.paths_for(self.home),
            clock=self.clock,
        )  # fmt: skip
        self.reads = Reads()
        patched = self.reads.patched()
        patched.__enter__()
        self.addCleanup(patched.__exit__, None, None, None)
        self.record = _rl_fixtures.now_record(file_path=None)

    def test_notes_held_later_are_read_once_the_recheck_is_due(self) -> None:
        first = self.tracks.resolve(self.record)
        self.assertEqual((first.album, first.song, first.artist), (None, None, None))
        self.clock.advance(RECHECK_S)
        later = self.tracks.resolve(self.record)
        self.assertEqual(later.key, first.key)
        self.assertEqual(later.album, test_rl_album.notes())
        self.assertEqual(later.song, test_rl_song.notes())
        self.assertEqual(later.artist, ARTIST_INFO)
        self.assertIs(self.tracks.get(first.key), later)
        info = self.tracks.info(later)
        self.assertTrue(info.album and info.song and info.artist)
        self.assertEqual(self.reads.calls(), (2, 2, 2))

    def test_within_the_interval_nothing_is_read_again(self) -> None:
        first = self.tracks.resolve(self.record)
        self.clock.advance(RECHECK_S - 1)
        self.assertIs(self.tracks.resolve(self.record), first)
        self.assertEqual(self.reads.calls(), (1, 1, 1))

    def test_a_recheck_finding_nothing_restamps_and_keeps_the_copy(self) -> None:
        self.reads.album[:] = self.reads.song[:] = self.reads.artist[:] = [None]
        first = self.tracks.resolve(self.record)
        self.clock.advance(RECHECK_S)
        self.assertIs(self.tracks.resolve(self.record), first)
        self.clock.advance(RECHECK_S - 1)
        self.tracks.resolve(self.record)
        self.assertEqual(self.reads.calls(), (2, 2, 2))

    def test_only_the_missing_notes_are_read_again(self) -> None:
        self.reads.album[:] = [test_rl_album.notes()]
        self.reads.artist[:] = [ARTIST_INFO]
        self.tracks.resolve(self.record)
        self.clock.advance(RECHECK_S)
        later = self.tracks.resolve(self.record)
        self.assertEqual(later.song, test_rl_song.notes())
        # The held notes survive the recheck that read only the missing song.
        self.assertEqual(later.album, test_rl_album.notes())
        self.assertEqual(later.artist, ARTIST_INFO)
        self.assertTrue(self.tracks.info(later).album)
        self.assertEqual(self.reads.calls(), (1, 2, 1))

    def test_an_artist_written_while_the_recheck_reads_is_kept(self) -> None:
        first = self.tracks.resolve(self.record)
        self.clock.advance(RECHECK_S)
        newer = replace(ARTIST_INFO, summary="A newer invented summary.")

        def refresh_then_answer(*_args: object) -> object:
            # `refresh_artist` lands its newer read while the recheck's reads are out.
            self.reads.mocks["artist_info"].side_effect = [newer]
            self.tracks.refresh_artist(ARTIST)
            return test_rl_song.notes()

        self.reads.mocks["song_info"].side_effect = refresh_then_answer
        later = self.tracks.resolve(self.record)
        self.assertEqual(later.artist, newer)
        self.assertEqual(later.song, test_rl_song.notes())
        self.assertIs(self.tracks.get(first.key), later)

    def test_a_track_with_every_note_reads_nothing_again(self) -> None:
        for queue, held in ((self.reads.album, test_rl_album.notes()),
                            (self.reads.song, test_rl_song.notes()),
                            (self.reads.artist, ARTIST_INFO)):  # fmt: skip
            queue[:] = [held]
        first = self.tracks.resolve(self.record)
        self.clock.advance(RECHECK_S)
        self.assertIs(self.tracks.resolve(self.record), first)
        self.assertEqual(self.reads.calls(), (1, 1, 1))

    def test_a_track_naming_no_album_never_asks_for_album_notes(self) -> None:
        record = _rl_fixtures.now_record(file_path=None, album=None)
        self.reads.song[:] = [test_rl_song.notes()]
        self.reads.artist[:] = [ARTIST_INFO]
        first = self.tracks.resolve(record)
        self.clock.advance(RECHECK_S)
        self.assertIs(self.tracks.resolve(record), first)
        self.assertEqual(self.reads.calls(), (0, 1, 1))

    def test_a_track_dropped_while_its_notes_are_read_is_left_dropped(self) -> None:
        first = self.tracks.resolve(self.record)
        self.clock.advance(RECHECK_S)
        other = _rl_fixtures.now_record(file_path=None, title="Tidewater")

        def drop_then_answer(*_args: object) -> object:
            # Answers the other track's own read with None, so it drops ours just once.
            self.reads.mocks["song_info"].side_effect = [None, test_rl_song.notes()]
            with mock.patch.object(rl_tracks, "CAPACITY", 1):
                self.tracks.resolve(other)
            return test_rl_song.notes()

        self.reads.mocks["song_info"].side_effect = drop_then_answer
        self.assertIs(self.tracks.resolve(self.record), first)
        self.assertIsNone(self.tracks.get(first.key))

    def test_a_replaced_copy_drops_its_kept_body_from_the_count(self) -> None:
        first = self.tracks.resolve(self.record)
        self.tracks.lyrics_body(first)
        self.assertGreater(self.tracks.held_bytes, 0)
        self.clock.advance(RECHECK_S)
        later = self.tracks.resolve(self.record)
        self.assertIsNot(later, first)
        self.assertEqual(self.tracks.held_bytes, rl_tracks.held_size(later))


class RecheckPushTest(unittest.TestCase):
    def setUp(self) -> None:
        self.home = _rl_fixtures.temp_home(self)
        self.clock = _rl_fixtures.FakeClock()
        tracks = rl_tracks.Tracks(
            roots=[self.home / "Music"], ln_paths=ln_paths.paths_for(self.home),
            clock=self.clock,
        )  # fmt: skip
        hub = rl_events.Hub()
        self.inbox = hub.subscribe()
        self.relay = rl_relay.Relay(
            feed=rl_feed.Feed(stale_after_s=75.0, idle_after_s=300.0),
            tracks=tracks, hub=hub, worker=None, clock=self.clock, end_tolerance_s=1.0,
        )  # fmt: skip
        self.reads = Reads()

    def record(self) -> NowRecord:
        return _rl_fixtures.now_record(file_path=None, measured_at=self.clock())

    def pushed(self) -> dict[str, object] | None:
        assert self.inbox is not None
        frame = self.inbox.next_frame(0)
        if frame is None:
            return None
        data = frame.decode("utf-8").split("\n")[1]
        return cast(dict[str, object], json.loads(data[len("data: ") :]))

    def test_a_heartbeat_past_the_interval_pushes_the_late_notes(self) -> None:
        with self.reads.patched():
            self.relay.submit(self.record())
            first = self.pushed()
            assert first is not None
            self.assertNotIn("album", first)
            self.assertNotIn("song", first)
            self.clock.advance(RECHECK_S)
            self.relay.submit(self.record())
        later = self.pushed()
        assert later is not None
        self.assertEqual((later["album"], later["song"]), (True, True))
        self.assertEqual(later["key"], first["key"])


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
