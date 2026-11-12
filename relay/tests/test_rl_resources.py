"""Tests for rl_resources: the JSON of a shown track's lyrics and artist panel."""

from __future__ import annotations

import unittest
from pathlib import Path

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


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
