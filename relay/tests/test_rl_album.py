"""Tests for the `album` flag and `/album/<key>`: linernotes' album notes, read per track.

`ln_read.album_info` answers None until linernotes holds album notes, so each test that
needs notes patches it to answer an invented `AlbumInfo`. Every artist, album, title, and
summary here is invented.
"""

from __future__ import annotations

import sqlite3
import unittest
from dataclasses import replace
from typing import Any
from unittest import mock

import _rl_fixtures
import _rl_server_fixtures as fx
import ln_paths
import ln_read
import rl_answers
import rl_notes
import rl_tracks
import rl_types
from ln_read import AlbumInfo

ARTIST, TITLE, ALBUM = _rl_fixtures.ARTIST, _rl_fixtures.TITLE, _rl_fixtures.ALBUM
SUMMARY = "An invented record made in an invented harbor town."
PAGE = "https://en.wikipedia.org/wiki/Saltwater_Almanac_(invented)"
TRACKS = ("Tidewater", TITLE, "Lanterns Low")


def notes(**changes: Any) -> AlbumInfo:
    """Invented album notes for the fixtures' album, with `changes`."""
    fields: dict[str, Any] = {
        "artist": ARTIST,
        "album": ALBUM,
        "state": "sure",
        "mbid": "00000000-0000-4000-8000-000000000001",
        "year": 1987,
        "summary": SUMMARY,
        "page_url": PAGE,
        "tracks": TRACKS,
        **changes,
    }
    return AlbumInfo(**fields)


#: Notes held for an album with nothing a page can show.
EMPTY = notes(state="no_match", mbid=None, year=None, summary=None, page_url=None,
              tracks=())  # fmt: skip


class AlbumFlagTest(unittest.TestCase):
    def setUp(self) -> None:
        self.home = _rl_fixtures.temp_home(self)
        self.paths = ln_paths.paths_for(self.home)
        self.problems: list[str] = []
        self.tracks = rl_tracks.Tracks(
            roots=[self.home / "Music"], ln_paths=self.paths,
            on_problem=self.problems.append,
        )  # fmt: skip

    def resolve(self, answer: object, **record: Any) -> tuple[Any, mock.MagicMock]:
        stream = _rl_fixtures.now_record(file_path=None, **record)
        patch = mock.patch.object(ln_read, "album_info", side_effect=[answer])
        with patch as album_info:
            resolved = self.tracks.resolve(stream)
        return resolved, album_info

    def test_held_notes_are_read_for_the_track_and_flag_it(self) -> None:
        resolved, album_info = self.resolve(notes())
        album_info.assert_called_once_with(self.paths, ARTIST, ALBUM)
        self.assertEqual(resolved.album, notes())
        self.assertTrue(self.tracks.info(resolved).album)

    def test_no_notes_is_no_flag(self) -> None:
        resolved, _ = self.resolve(None)
        self.assertIsNone(resolved.album)
        self.assertFalse(self.tracks.info(resolved).album)

    def test_notes_with_nothing_to_show_are_no_flag(self) -> None:
        resolved, _ = self.resolve(EMPTY)
        self.assertEqual(resolved.album, EMPTY)
        self.assertFalse(self.tracks.info(resolved).album)

    def test_each_part_alone_is_something_to_show(self) -> None:
        for part in ({"year": 1987}, {"summary": SUMMARY}, {"page_url": PAGE},
                     {"tracks": TRACKS}):  # fmt: skip
            with self.subTest(part=part):
                self.assertTrue(rl_notes.has_album_notes(replace(EMPTY, **part)))
        self.assertFalse(rl_notes.has_album_notes(EMPTY))
        self.assertFalse(rl_notes.has_album_notes(None))

    def test_a_track_with_no_album_asks_nothing(self) -> None:
        for album in (None, ""):
            with self.subTest(album=album):
                resolved, album_info = self.resolve(
                    notes(), album=album, title=f"{TITLE} {album!r}"
                )
                album_info.assert_not_called()
                self.assertIsNone(resolved.album)

    def test_a_refusing_linernotes_is_named_and_no_flag(self) -> None:
        resolved, _ = self.resolve(sqlite3.OperationalError("locked"))
        self.assertIsNone(resolved.album)
        self.assertEqual(self.problems, ["OperationalError"])

    def test_the_names_are_held_by_key(self) -> None:
        resolved, _ = self.resolve(None, album=None)
        self.assertEqual(
            self.tracks.names(resolved.key), rl_types.TrackNames(ARTIST, None, TITLE)
        )
        self.assertIsNone(self.tracks.names("k_unknown"))


class AlbumFrameTest(unittest.TestCase):
    def view(self, info: rl_types.TrackInfo) -> dict[str, object]:
        record = _rl_fixtures.now_record()
        return rl_types.view_json(
            rl_types.View("playing", 1.0, 1.0, record, info, False)
        )

    def test_the_flag_is_sent_only_when_true(self) -> None:
        held = rl_types.TrackInfo("k_01", "none", True, False, False, album=True)
        self.assertIs(self.view(held)["album"], True)
        none = rl_types.TrackInfo("k_01", "none", True, False, False)
        self.assertNotIn("album", self.view(none))


class AlbumJsonTest(unittest.TestCase):
    def test_every_part_is_carried(self) -> None:
        self.assertEqual(
            rl_answers.album_json(notes()),
            {"format": 1, "artist": ARTIST, "album": ALBUM, "year": 1987,
             "summary": SUMMARY, "page_url": PAGE, "tracks": list(TRACKS)},
        )  # fmt: skip

    def test_absent_parts_are_left_out_and_tracks_stay(self) -> None:
        self.assertEqual(
            rl_answers.album_json(notes(year=None, summary=None, page_url=None)),
            {"format": 1, "artist": ARTIST, "album": ALBUM, "tracks": list(TRACKS)},
        )


class AlbumRouteTest(fx.ServerCase):
    def shown(self, answer: AlbumInfo | None) -> str:
        with mock.patch.object(ln_read, "album_info", return_value=answer):
            return self.shown_key(self.track())

    def test_held_notes_are_answered(self) -> None:
        key = self.shown(notes())
        answer = self.read(f"/album/{key}")
        self.assertEqual(answer.status, 200)
        self.assertEqual(answer.headers["cache-control"], "no-store")
        self.assertEqual(answer.json(), rl_answers.album_json(notes()))
        track = self.relay.current_view().track
        assert track is not None
        self.assertTrue(track.album)
        self.assertEqual(self.log.getvalue().splitlines()[-1], "GET album 200")

    def test_no_notes_is_404(self) -> None:
        key = self.shown(None)
        self.assertEqual(self.read(f"/album/{key}").status, 404)

    def test_notes_with_nothing_to_show_are_404(self) -> None:
        key = self.shown(EMPTY)
        self.assertEqual(self.read(f"/album/{key}").status, 404)

    def test_an_unknown_key_is_404(self) -> None:
        self.assertEqual(self.read("/album/k_0000000000000099").status, 404)

    def test_album_is_refused_off_the_home_network(self) -> None:
        key = self.shown(notes())
        self.assertEqual(self.read(f"/album/{key}", peer=fx.OUTSIDE_PEER).status, 403)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
