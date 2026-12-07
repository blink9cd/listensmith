"""Tests for ln_album_cache: the albums table, its retry clock, and the schema-6 upgrade."""

from __future__ import annotations

import json
import sqlite3
import unittest

import _ln_fixtures
import ln_album_cache
import ln_cache
import ln_names
from _ln_fixtures import MBID_1, MBID_2
from ln_types import ReleaseTrack

NOW = 1_800_000_000
ARTIST = "The Paper Lanterns"
ALBUM = "Harbor Lights"
#: The schema before album notes, whose cache has no albums table.
PRE_ALBUM_VERSION = 5


def album_key(artist: str = ARTIST, album: str = ALBUM) -> str:
    return ln_names.album_cover_key(artist, album)


class AlbumCase(unittest.TestCase):
    def setUp(self) -> None:
        home = _ln_fixtures.temp_home(self)
        self.path = home / "linernotes" / "linernotes.sqlite3"
        self.conn = ln_cache.open_cache(self.path)
        self.addCleanup(self.conn.close)

    def put_sure(self, key: str | None = None, **fields: object) -> str:
        key = key or album_key()
        ln_album_cache.put_album(
            self.conn, key=key, artist=ARTIST, album=ALBUM, state="sure", now=NOW,
            **{"mbid": MBID_1, "artist_mbid": MBID_2, **fields},
        )  # fmt: skip
        return key


class AlbumRowTest(AlbumCase):
    def test_a_fresh_cache_has_the_albums_table(self) -> None:
        self.assertTrue(ln_album_cache.has_albums(self.conn))

    def test_put_and_read_back_with_the_tracks_as_json(self) -> None:
        key = self.put_sure(year=2019, tracks=ln_album_cache.tracks_text(("A", "B")))
        row = ln_album_cache.album_row(self.conn, key)
        assert row is not None
        self.assertEqual(
            (row["artist"], row["album"], row["state"], row["year"]),
            (ARTIST, ALBUM, "sure", 2019),
        )
        self.assertEqual(ln_album_cache.tracks_of(row["tracks"]), ("A", "B"))

    def test_a_replacing_put_clears_a_field_not_given(self) -> None:
        key = self.put_sure(year=2019)
        self.put_sure(key)
        row = ln_album_cache.album_row(self.conn, key)
        assert row is not None
        self.assertIsNone(row["year"])

    def test_an_unknown_field_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            self.put_sure(shade="x")

    def test_absent_is_none(self) -> None:
        self.assertIsNone(ln_album_cache.album_row(self.conn, album_key()))

    def test_damaged_tracks_read_as_none(self) -> None:
        for stored in (None, "not json", '{"a": 1}', '["ok", 3]'):
            with self.subTest(stored=stored):
                expected = ("ok",) if stored == '["ok", 3]' else ()
                self.assertEqual(ln_album_cache.tracks_of(stored), expected)

    def test_damaged_recordings_are_dropped(self) -> None:
        stored = json.dumps(
            [["One", MBID_1], ["Two", None], "odd", ["Three"], [4, MBID_2], ["Five", 5]]
        )
        self.assertEqual(
            ln_album_cache.recordings_of(stored),
            (ReleaseTrack("One", MBID_1), ReleaseTrack("Two", None)),
        )


class AlbumRetryTest(AlbumCase):
    def fail_album(self, now: int = NOW) -> None:
        ln_album_cache.mark_album_failed(
            self.conn, key=album_key(), artist=ARTIST, album=ALBUM,
            reason="musicbrainz.org timed out", now=now,
        )  # fmt: skip

    def test_a_failure_counts_attempts_and_doubles_its_wait(self) -> None:
        self.fail_album()
        self.fail_album()
        row = ln_album_cache.album_row(self.conn, album_key())
        assert row is not None
        self.assertEqual(row["attempts"], 2)
        self.assertEqual(row["retry_at"], ln_cache.retry_at(NOW, 2))

    def test_due_rules(self) -> None:
        key = album_key()
        self.assertTrue(
            ln_album_cache.album_due(self.conn, key, NOW, retry_failed=False)
        )
        self.fail_album()
        self.assertFalse(
            ln_album_cache.album_due(self.conn, key, NOW, retry_failed=False)
        )
        self.assertTrue(
            ln_album_cache.album_due(self.conn, key, NOW, retry_failed=True)
        )
        later = NOW + ln_cache.RETRY_FIRST_S
        self.assertTrue(
            ln_album_cache.album_due(self.conn, key, later, retry_failed=False)
        )
        self.put_sure()
        self.assertFalse(
            ln_album_cache.album_due(self.conn, key, later, retry_failed=True)
        )

    def test_due_failures_are_the_albums_past_their_retry_time(self) -> None:
        self.fail_album(NOW - 2 * ln_cache.RETRY_FIRST_S)
        other = album_key(ARTIST, "Night Ferry")
        ln_album_cache.mark_album_failed(
            self.conn,
            key=other,
            artist=ARTIST,
            album="Night Ferry",
            reason="x",
            now=NOW,
        )
        self.assertEqual(
            ln_album_cache.due_failures(self.conn, NOW),
            [ln_cache.DueFailure("album", album_key(), ARTIST, ALBUM, None)],
        )

    def test_state_counts(self) -> None:
        self.put_sure()
        self.fail_album()  # replaces the same key
        self.put_sure(album_key(ARTIST, "Night Ferry"))
        self.assertEqual(
            ln_album_cache.state_counts(self.conn), {"failed": 1, "sure": 1}
        )


class PreAlbumCacheTest(AlbumCase):
    """A schema-5 cache: no albums table until it is opened for writing."""

    def schema_5(self) -> sqlite3.Connection:
        raw = sqlite3.connect(self.path, isolation_level=None)
        raw.row_factory = sqlite3.Row
        raw.execute("DROP TABLE albums")
        raw.execute(
            "UPDATE meta SET value=? WHERE key='schema_version'",
            (str(PRE_ALBUM_VERSION),),
        )
        self.addCleanup(raw.close)
        return raw

    def test_reads_answer_nothing_without_the_table(self) -> None:
        raw = self.schema_5()
        self.assertFalse(ln_album_cache.has_albums(raw))
        self.assertEqual(ln_album_cache.due_failures(raw, NOW), [])
        self.assertEqual(ln_album_cache.state_counts(raw), {})
        self.assertIsNone(ln_album_cache.album_row(raw, album_key()))

    def test_opening_adds_the_table_and_keeps_every_artist(self) -> None:
        raw = self.schema_5()
        key = ln_names.artist_key(ARTIST)
        ln_cache.put_artist(raw, key=key, name=ARTIST, state="sure", now=NOW)
        conn = ln_cache.open_cache(self.path)
        self.addCleanup(conn.close)
        self.assertTrue(ln_album_cache.has_albums(conn))
        self.assertIsNotNone(ln_cache.artist_row(conn, key))
        self.assertEqual(
            ln_cache.get_meta(conn, "schema_version"), str(ln_cache.SCHEMA_VERSION)
        )
        self.assertGreater(ln_cache.SCHEMA_VERSION, PRE_ALBUM_VERSION)


class AlbumKeyUpgradeTest(AlbumCase):
    """An album row moves to the key its names give now, as a cover row does."""

    def old(self) -> sqlite3.Connection:
        raw = sqlite3.connect(self.path, isolation_level=None)
        raw.row_factory = sqlite3.Row
        raw.execute(
            "UPDATE meta SET value=? WHERE key='schema_version'",
            (str(PRE_ALBUM_VERSION),),
        )
        self.addCleanup(raw.close)
        return raw

    def reopen(self) -> sqlite3.Connection:
        conn = ln_cache.open_cache(self.path)
        self.addCleanup(conn.close)
        return conn

    def test_a_stale_key_moves_to_the_current_one(self) -> None:
        raw = self.old()
        ln_album_cache.put_album(
            raw, key="album-stale", artist=ARTIST, album=ALBUM, state="sure", now=NOW
        )
        conn = self.reopen()
        self.assertIsNone(ln_album_cache.album_row(conn, "album-stale"))
        self.assertIsNotNone(ln_album_cache.album_row(conn, album_key()))

    def test_a_stale_key_whose_new_one_is_taken_is_dropped(self) -> None:
        raw = self.old()
        for key in ("album-stale", album_key()):
            ln_album_cache.put_album(
                raw, key=key, artist=ARTIST, album=ALBUM, state="sure", now=NOW
            )
        conn = self.reopen()
        keys = [r["key"] for r in conn.execute("SELECT key FROM albums")]
        self.assertEqual(keys, [album_key()])

    def test_a_row_without_its_names_is_dropped(self) -> None:
        raw = self.old()
        ln_album_cache.put_album(
            raw, key="album-stale", artist="", album=ALBUM, state="sure", now=NOW
        )
        conn = self.reopen()
        self.assertEqual(conn.execute("SELECT count(*) FROM albums").fetchone()[0], 0)


class ClearArtistRowsTest(AlbumCase):
    def test_only_a_notes_table_is_ever_named(self) -> None:
        with self.assertRaises(ValueError):
            ln_album_cache.clear_artist_rows(self.conn, "artists", "x")


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
