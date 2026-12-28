"""Tests for rl_recent's chronological recent tracks, cover keys, and eviction bounds."""

from __future__ import annotations

import sqlite3
import unittest
from collections.abc import Sequence

import _rl_fixtures  # noqa: F401 - puts src/ on sys.path before rl_recent
import ln_paths
import rl_recent
from ln_recent_tracks import RecentTrack
from test_rl_recent import (
    ALBUM,
    ARTIST,
    CATALOG_ID,
    JPEG,
    PEER,
    TITLE,
    RecentCase,
    album,
)


class RecentTracksTest(RecentCase):
    def setUp(self) -> None:
        super().setUp()
        self.tracks: Sequence[RecentTrack] = ()
        self.track_error: Exception | None = None
        self.table = rl_recent.RecentTable(
            read=self.read,
            read_tracks=self.read_tracks,
            roots=[self.root],
            ln_paths=self.paths,
            clock=self.clock,
            mint=self.mint,
            on_problem=self.problems.append,
        )

    def read_tracks(self, _limit: int) -> Sequence[RecentTrack]:
        if self.track_error is not None:
            raise self.track_error
        return self.tracks

    def test_answer_includes_tracks_live_ago_and_cover_keys(self) -> None:
        audio = self.mp3(art=JPEG)
        self.albums = (album(0, file_path=str(audio)),)
        now = int(self.clock())
        self.tracks = (
            RecentTrack(
                f"{TITLE} 0", ARTIST, f"{ALBUM} 0", now - 90, file_path=str(audio)
            ),
            RecentTrack("Solo", ARTIST, None, now + 30),
            RecentTrack(
                "Spotify No Album",
                ARTIST,
                None,
                now - 120,
                catalog_id="sp123",
                catalog_provider="spotify",
            ),
            RecentTrack("Extra", ARTIST, "Unlisted", now - 200, catalog_id=CATALOG_ID),
        )
        body = self.table.answer()
        album_key = body["albums"][0]["key"]
        tracks = body["tracks"]
        self.assertEqual(len(tracks), 4)
        self.assertEqual(
            tracks[0],
            {
                "title": f"{TITLE} 0",
                "artist": ARTIST,
                "album": f"{ALBUM} 0",
                "ago_seconds": 90,
                "cover_key": album_key,
            },
        )
        self.assertIsNone(tracks[1]["cover_key"])
        self.assertEqual(tracks[1]["ago_seconds"], 0)
        self.assertIsNone(tracks[2]["cover_key"])
        self.assertIsNotNone(tracks[3]["cover_key"])
        self.assertEqual(self.table.cover(album_key, peer=PEER), JPEG)
        self.clock.advance(3)
        cached = self.table.answer()
        self.assertEqual(cached["tracks"][0]["ago_seconds"], 93)

    def test_extra_track_cover_keys_do_not_evict_listed_albums(self) -> None:
        count = rl_recent.RECENT_MAX
        self.albums = tuple(album(index) for index in range(count))
        now = int(self.clock())
        self.tracks = (
            RecentTrack(
                "Apple Single",
                ARTIST,
                None,
                now - 10,
                catalog_id=CATALOG_ID,
                catalog_provider="apple_music",
            ),
        )
        body = self.table.answer()
        album_keys = [entry["key"] for entry in body["albums"]]
        track_key = body["tracks"][0]["cover_key"]
        self.assertEqual(len(album_keys), count)
        self.assertIsNotNone(track_key)
        assert track_key is not None
        self.assertIsNotNone(self.table.get(track_key))
        for key in album_keys:
            self.assertIsNotNone(self.table.get(key))

    def test_extra_track_cover_key_survives_multiple_refreshes_with_new_albums(
        self,
    ) -> None:
        count = rl_recent.RECENT_MAX
        now = int(self.clock())
        single = RecentTrack(
            "Apple Single",
            ARTIST,
            None,
            now - 10,
            catalog_id=CATALOG_ID,
            catalog_provider="apple_music",
        )
        self.tracks = (single,)
        for shift in range(4):
            self.albums = tuple(album(index + shift) for index in range(count))
            body = self.table.refresh()
            track_key = body["tracks"][0]["cover_key"]
            self.assertIsNotNone(track_key)
            assert track_key is not None
            self.assertIsNotNone(self.table.get(track_key))
            for entry in body["albums"]:
                self.assertIsNotNone(self.table.get(entry["key"]))

    def test_refusing_track_reader_records_problem(self) -> None:
        self.track_error = sqlite3.OperationalError("locked")
        self.assertEqual(self.table.refresh(), {"albums": []})
        self.assertEqual(self.problems, ["OperationalError"])

    def test_store_track_reader_delegates_to_linernotes(self) -> None:
        paths = ln_paths.paths_for(self.home)
        self.assertEqual(tuple(rl_recent.store_track_reader(paths)(5)), ())


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
