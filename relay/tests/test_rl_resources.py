"""Tests for rl_resources: the page files' build id, and a shown track's lyrics and artist."""

from __future__ import annotations

import unittest
from pathlib import Path
from typing import Final

import _rl_fixtures
import ln_read
import rl_resources
from ln_types import Credit
from rl_types import Line, TimedLyrics, UntimedLyrics, Word

ARTIST = _rl_fixtures.ARTIST


class LyricsJsonTest(unittest.TestCase):
    def test_each_kind(self) -> None:
        timed = TimedLyrics(
            (
                Line(
                    12000, "Lanterns low", (Word(12000, "Lanterns"), Word(12600, "low"))
                ),
                Line(15500, "Harbor lights", ()),
            )
        )
        self.assertEqual(
            rl_resources.lyrics_json(timed),
            {
                "kind": "timed",
                "lines": [
                    {"ms": 12000, "text": "Lanterns low",
                     "words": [{"ms": 12000, "text": "Lanterns"},
                               {"ms": 12600, "text": "low"}]},
                    {"ms": 15500, "text": "Harbor lights", "words": []},
                ],
            },
        )  # fmt: skip
        self.assertEqual(
            rl_resources.lyrics_json(UntimedLyrics("Lanterns low")),
            {"kind": "untimed", "text": "Lanterns low"},
        )
        self.assertEqual(rl_resources.lyrics_json(None), {"kind": "none"})


class ArtistJsonTest(unittest.TestCase):
    def test_an_override_photo_credit_has_no_license_or_source(self) -> None:
        credit = Credit(
            license="", author="An invented owner's note", source_url="",
            nonfree=False, image_url="",
        )  # fmt: skip
        info = ln_read.ArtistInfo(
            ARTIST, "sure", None, None, None, Path("/invented/overrides/a.jpg"), credit
        )
        self.assertEqual(
            rl_resources.artist_json(info),
            {"name": ARTIST, "summary": None, "page_url": None, "photo": True,
             "credit": {"author": "An invented owner's note", "license": "",
                        "source_url": ""}},
        )  # fmt: skip

    def test_nothing_held_is_all_null(self) -> None:
        info = ln_read.ArtistInfo(ARTIST, "review", None, None, None, None, None)
        self.assertEqual(
            rl_resources.artist_json(info),
            {"name": ARTIST, "summary": None, "page_url": None, "photo": False,
             "credit": None},
        )  # fmt: skip


JS: Final = "text/javascript; charset=utf-8"


class BuildIdTest(unittest.TestCase):
    """The id names the page's files, so a page can tell a new build from its own."""

    def test_the_same_files_give_the_same_short_hex_id(self) -> None:
        files = {"page/a.js": (b"one", JS), "page/b.js": (b"two", JS)}
        build = rl_resources.build_id(files)
        self.assertEqual(build, rl_resources.build_id(dict(reversed(files.items()))))
        self.assertEqual(len(build), rl_resources.BUILD_ID_LENGTH)
        self.assertEqual(build, build.lower())
        int(build, 16)  # raises unless it is hex

    def test_a_changed_byte_changes_the_id(self) -> None:
        before = rl_resources.build_id({"page/a.js": (b"one", JS)})
        self.assertNotEqual(before, rl_resources.build_id({"page/a.js": (b"onf", JS)}))

    def test_a_name_and_its_bytes_cannot_trade_characters(self) -> None:
        # Length prefixes keep "ab" + "c" apart from "a" + "bc".
        self.assertNotEqual(
            rl_resources.build_id({"ab": (b"c", JS)}),
            rl_resources.build_id({"a": (b"bc", JS)}),
        )

    def test_a_renamed_file_changes_the_id(self) -> None:
        self.assertNotEqual(
            rl_resources.build_id({"page/a.js": (b"one", JS)}),
            rl_resources.build_id({"page/b.js": (b"one", JS)}),
        )


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
