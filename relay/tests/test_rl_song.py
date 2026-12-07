"""Tests for the `song` flag and `/song/<key>`: linernotes' song notes, read per track.

`ln_song_read.song_info` answers None until linernotes holds song notes, so each test that
needs notes patches it to answer an invented `SongInfo`. Every name, title, and summary
here is invented.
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
import ln_song_read
import rl_answers
import rl_notes
import rl_tracks
import rl_types
from ln_song_read import SongInfo

ARTIST, TITLE, ALBUM = _rl_fixtures.ARTIST, _rl_fixtures.TITLE, _rl_fixtures.ALBUM
SUMMARY = "An invented song about an invented harbor at noon."
PAGE = "https://en.wikipedia.org/wiki/Harbor_Lights_at_Noon_(invented)"


def notes(**changes: Any) -> SongInfo:
    """Invented song notes for the fixtures' track, with `changes`."""
    fields: dict[str, Any] = {
        "artist": ARTIST,
        "title": TITLE,
        "album": ALBUM,
        "state": "sure",
        "mbid": "00000000-0000-4000-8000-000000000002",
        "writers": ("Ana Vale", "Theo Marsh"),
        "producers": ("Jun Okafor",),
        "featuring": ("Lise Brandt",),
        "summary": SUMMARY,
        "page_url": PAGE,
        **changes,
    }
    return SongInfo(**fields)


#: Notes held for a song with nothing a page can show.
EMPTY = notes(state="no_match", mbid=None, writers=(), producers=(), featuring=(),
              summary=None, page_url=None)  # fmt: skip


class SongFlagTest(unittest.TestCase):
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
        patch = mock.patch.object(ln_song_read, "song_info", side_effect=[answer])
        with patch as song_info:
            resolved = self.tracks.resolve(stream)
        return resolved, song_info

    def test_held_notes_are_read_for_every_track_and_flag_it(self) -> None:
        resolved, song_info = self.resolve(notes())
        song_info.assert_called_once_with(self.paths, ARTIST, TITLE, ALBUM)
        self.assertEqual(resolved.song, notes())
        self.assertTrue(self.tracks.info(resolved).song)

    def test_a_track_with_no_album_is_asked_without_one(self) -> None:
        for album in (None, ""):
            with self.subTest(album=album):
                _, song_info = self.resolve(
                    None, album=album, title=f"{TITLE} {album!r}"
                )
                song_info.assert_called_once_with(
                    self.paths, ARTIST, f"{TITLE} {album!r}", None
                )

    def test_no_notes_or_nothing_to_show_is_no_flag(self) -> None:
        for index, answer in enumerate((None, EMPTY)):
            with self.subTest(answer=answer):
                resolved, _ = self.resolve(answer, title=f"{TITLE} {index}")
                self.assertFalse(self.tracks.info(resolved).song)

    def test_each_part_alone_is_something_to_show(self) -> None:
        for part in ({"writers": ("Ana Vale",)}, {"producers": ("Jun Okafor",)},
                     {"featuring": ("Lise Brandt",)}, {"summary": SUMMARY},
                     {"page_url": PAGE}):  # fmt: skip
            with self.subTest(part=part):
                self.assertTrue(rl_notes.has_song_notes(replace(EMPTY, **part)))
        self.assertFalse(rl_notes.has_song_notes(EMPTY))
        self.assertFalse(rl_notes.has_song_notes(None))

    def test_a_refusing_linernotes_is_named_and_no_flag(self) -> None:
        resolved, _ = self.resolve(sqlite3.OperationalError("locked"))
        self.assertIsNone(resolved.song)
        self.assertEqual(self.problems, ["OperationalError"])


class SongFrameTest(unittest.TestCase):
    def view(self, info: rl_types.TrackInfo) -> dict[str, object]:
        record = _rl_fixtures.now_record()
        return rl_types.view_json(
            rl_types.View("playing", 1.0, 1.0, record, info, False)
        )

    def test_the_flag_is_sent_only_when_true(self) -> None:
        held = rl_types.TrackInfo("k_01", "none", True, False, False, song=True)
        self.assertIs(self.view(held)["song"], True)
        none = rl_types.TrackInfo("k_01", "none", True, False, False)
        self.assertNotIn("song", self.view(none))


class SongJsonTest(unittest.TestCase):
    def test_every_part_is_carried(self) -> None:
        self.assertEqual(
            rl_answers.song_json(notes()),
            {"format": 1, "artist": ARTIST, "title": TITLE,
             "writers": ["Ana Vale", "Theo Marsh"], "producers": ["Jun Okafor"],
             "featuring": ["Lise Brandt"], "summary": SUMMARY, "page_url": PAGE},
        )  # fmt: skip

    def test_absent_parts_are_left_out_and_the_lists_stay(self) -> None:
        self.assertEqual(
            rl_answers.song_json(notes(summary=None, page_url=None, producers=())),
            {"format": 1, "artist": ARTIST, "title": TITLE,
             "writers": ["Ana Vale", "Theo Marsh"], "producers": [],
             "featuring": ["Lise Brandt"]},
        )  # fmt: skip


class SongRouteTest(fx.ServerCase):
    def shown(self, answer: SongInfo | None) -> str:
        with mock.patch.object(ln_song_read, "song_info", return_value=answer):
            return self.shown_key(self.track())

    def test_held_notes_are_answered(self) -> None:
        key = self.shown(notes())
        answer = self.read(f"/song/{key}")
        self.assertEqual(answer.status, 200)
        self.assertEqual(answer.headers["cache-control"], "no-store")
        self.assertEqual(answer.json(), rl_answers.song_json(notes()))
        track = self.relay.current_view().track
        assert track is not None
        self.assertTrue(track.song)
        self.assertEqual(self.log.getvalue().splitlines()[-1], "GET song 200")

    def test_no_notes_is_404(self) -> None:
        key = self.shown(None)
        self.assertEqual(self.read(f"/song/{key}").status, 404)

    def test_notes_with_nothing_to_show_are_404(self) -> None:
        key = self.shown(EMPTY)
        self.assertEqual(self.read(f"/song/{key}").status, 404)

    def test_an_unknown_key_is_404(self) -> None:
        self.assertEqual(self.read("/song/k_0000000000000099").status, 404)

    def test_song_is_refused_off_the_home_network(self) -> None:
        key = self.shown(notes())
        self.assertEqual(self.read(f"/song/{key}", peer=fx.OUTSIDE_PEER).status, 403)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
