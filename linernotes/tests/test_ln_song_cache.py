"""Tests for ln_song_cache: the songs table, its retry clock, and its key upgrade."""

from __future__ import annotations

import sqlite3
import unittest

import _ln_fixtures
import ln_cache
import ln_names
import ln_song_cache
from _ln_fixtures import MBID_1

NOW = 1_800_000_000
ARTIST = "The Paper Lanterns"
TITLE = "Low Water"
ALBUM = "Harbor Lights"


def key(album: str | None = ALBUM) -> str:
    return ln_names.song_key(ARTIST, TITLE, album)


class SongCase(unittest.TestCase):
    def setUp(self) -> None:
        home = _ln_fixtures.temp_home(self)
        self.path = home / "linernotes" / "linernotes.sqlite3"
        self.conn = ln_cache.open_cache(self.path)
        self.addCleanup(self.conn.close)

    def put(
        self, state: str = "sure", album: str | None = ALBUM, **fields: object
    ) -> None:
        ln_song_cache.put_song(
            self.conn, key=key(album), artist=ARTIST, title=TITLE, album=album,
            state=state, now=NOW, **fields,
        )  # fmt: skip

    def fail_song(self, now: int = NOW) -> None:
        ln_song_cache.mark_song_failed(
            self.conn, key=key(), artist=ARTIST, title=TITLE, album=ALBUM,
            reason="musicbrainz.org timed out", now=now,
        )  # fmt: skip


class SongKeyTest(unittest.TestCase):
    def test_the_key_reads_all_three_names_by_their_keys(self) -> None:
        self.assertTrue(key().startswith("song-"))
        self.assertEqual(key(), ln_names.song_key(ARTIST.upper(), "low  water", ALBUM))
        self.assertNotEqual(key(), key(None))
        self.assertNotEqual(key(), ln_names.song_key(ARTIST, "Lamplight", ALBUM))


class SongRowTest(SongCase):
    def test_put_and_read_back_with_the_names_as_json(self) -> None:
        writers = ln_song_cache.names_text(("Ana Vale", "Theo Marsh"))
        self.put(mbid=MBID_1, writers=writers)
        row = ln_song_cache.song_row(self.conn, key())
        assert row is not None
        self.assertEqual(
            (row["title"], row["album"], row["mbid"]), (TITLE, ALBUM, MBID_1)
        )
        self.assertEqual(
            ln_song_cache.names_of(row["writers"]), ("Ana Vale", "Theo Marsh")
        )

    def test_an_unknown_album_is_null(self) -> None:
        self.put(album=None)
        row = ln_song_cache.song_row(self.conn, key(None))
        assert row is not None
        self.assertIsNone(row["album"])

    def test_an_unknown_field_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            self.put(shade="x")

    def test_damaged_names_read_as_none(self) -> None:
        self.assertEqual(ln_song_cache.names_of("not json"), ())
        self.assertEqual(ln_song_cache.names_of(None), ())

    def test_a_failure_counts_attempts_and_waits(self) -> None:
        self.fail_song()
        self.fail_song()
        row = ln_song_cache.song_row(self.conn, key())
        assert row is not None
        self.assertEqual(
            (row["attempts"], row["retry_at"]), (2, ln_cache.retry_at(NOW, 2))
        )
        self.assertEqual(row["title"], TITLE)

    def test_due_rules_and_clear(self) -> None:
        self.assertTrue(
            ln_song_cache.song_due(self.conn, key(), NOW, retry_failed=False)
        )
        self.fail_song()
        self.assertFalse(
            ln_song_cache.song_due(self.conn, key(), NOW, retry_failed=False)
        )
        self.assertTrue(
            ln_song_cache.song_due(self.conn, key(), NOW, retry_failed=True)
        )
        ln_song_cache.clear_song(self.conn, key())
        self.assertIsNone(ln_song_cache.song_row(self.conn, key()))

    def test_due_failures_carry_the_title_and_the_album(self) -> None:
        self.fail_song(NOW - 2 * ln_cache.RETRY_FIRST_S)
        self.assertEqual(
            ln_song_cache.due_failures(self.conn, NOW),
            [ln_cache.DueFailure("song", key(), ARTIST, ALBUM, None, TITLE)],
        )
        self.assertEqual(len(ln_song_cache.due_rows(self.conn, NOW)), 1)

    def test_state_counts(self) -> None:
        self.put()
        self.put("review", album=None)
        self.assertEqual(
            ln_song_cache.state_counts(self.conn), {"review": 1, "sure": 1}
        )


class NoSongsTableTest(SongCase):
    def test_reads_answer_nothing_without_the_table(self) -> None:
        self.conn.execute("DROP TABLE songs")
        self.assertIsNone(ln_song_cache.song_row(self.conn, key()))
        self.assertEqual(ln_song_cache.due_failures(self.conn, NOW), [])
        self.assertEqual(ln_song_cache.due_rows(self.conn, NOW), [])
        self.assertEqual(ln_song_cache.state_counts(self.conn), {})


class SongKeyUpgradeTest(SongCase):
    def old(self) -> sqlite3.Connection:
        raw = sqlite3.connect(self.path, isolation_level=None)
        raw.row_factory = sqlite3.Row
        raw.execute("UPDATE meta SET value='5' WHERE key='schema_version'")
        self.addCleanup(raw.close)
        return raw

    def put_stale(
        self, raw: sqlite3.Connection, artist: str, album: str | None
    ) -> None:
        ln_song_cache.put_song(
            raw, key="song-stale", artist=artist, title=TITLE, album=album,
            state="sure", now=NOW,
        )  # fmt: skip

    def reopen(self) -> sqlite3.Connection:
        conn = ln_cache.open_cache(self.path)
        self.addCleanup(conn.close)
        return conn

    def test_a_stale_key_moves_with_or_without_an_album(self) -> None:
        for album in (ALBUM, None):
            with self.subTest(album=album):
                self.put_stale(self.old(), ARTIST, album)
                conn = self.reopen()
                self.assertIsNone(ln_song_cache.song_row(conn, "song-stale"))
                self.assertIsNotNone(ln_song_cache.song_row(conn, key(album)))

    def test_a_row_without_its_artist_is_dropped(self) -> None:
        self.put_stale(self.old(), "", ALBUM)
        conn = self.reopen()
        self.assertEqual(conn.execute("SELECT count(*) FROM songs").fetchone()[0], 0)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
