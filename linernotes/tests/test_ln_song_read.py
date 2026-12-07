"""Tests for ln_song_read: the song notes the relay reads (item 28's round-two contract)."""

from __future__ import annotations

import unittest

import _ln_fixtures
import ln_cache
import ln_names
import ln_paths
import ln_song_cache
import ln_song_read
from _ln_fixtures import ARTIST, MBID_2

NOW = 1_800_000_000
TITLE = "Low Water"
ALBUM = "Harbor Lights"


class SongInfoContractCase(unittest.TestCase):
    def setUp(self) -> None:
        self.paths = ln_paths.paths_for(_ln_fixtures.temp_home(self))

    def test_song_info_answers_none_when_no_song_notes_are_held(self) -> None:
        self.assertIsNone(
            ln_song_read.song_info(
                self.paths, ARTIST, "An Invented Song", "An Invented Album"
            )
        )
        self.assertFalse(self.paths.cache_db.exists())

    def put(self, state: str, album: str | None = ALBUM, **fields: object) -> None:
        conn = ln_cache.open_cache(self.paths.cache_db)
        self.addCleanup(conn.close)
        ln_song_cache.put_song(
            conn, key=ln_names.song_key(ARTIST, TITLE, album), artist=ARTIST,
            title=TITLE, album=album, state=state, now=NOW, **fields,
        )  # fmt: skip

    def test_a_sure_song_carries_its_credits_and_summary(self) -> None:
        names = ln_song_cache.names_text
        self.put(
            "sure", mbid=MBID_2, writers=names(("Ana Vale", "Theo Marsh")),
            producers=names(("Jun Okafor",)), featuring=names(("Lise Brandt",)),
            summary="An invented song.", page_url="https://en.wikipedia.org/wiki/Invented",
        )  # fmt: skip
        self.assertEqual(
            ln_song_read.song_info(self.paths, ARTIST.upper(), TITLE, ALBUM),
            ln_song_read.SongInfo(
                artist=ARTIST, title=TITLE, album=ALBUM, state="sure", mbid=MBID_2,
                writers=("Ana Vale", "Theo Marsh"), producers=("Jun Okafor",),
                featuring=("Lise Brandt",), summary="An invented song.",
                page_url="https://en.wikipedia.org/wiki/Invented",
            ),
        )  # fmt: skip

    def test_an_unsure_song_without_an_album_carries_its_state_alone(self) -> None:
        self.put("review", album=None, reason="2 recordings match", summary="x")
        self.assertEqual(
            ln_song_read.song_info(self.paths, ARTIST, TITLE, None),
            ln_song_read.SongInfo(
                ARTIST, TITLE, None, "review", None, (), (), (), None, None
            ),
        )
        self.assertIsNone(ln_song_read.song_info(self.paths, ARTIST, TITLE, ALBUM))
