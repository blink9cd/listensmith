"""Tests for `status`'s album and song rows: their counts, and their failures past retry time."""

from __future__ import annotations

import sqlite3
import unittest

import _ln_fixtures  # noqa: F401 - the tripwire, and src/ on sys.path
import _ln_host_fixtures
import ln_agents
import ln_album_cache
import ln_cache
import ln_names
import ln_paths
import ln_song_cache
import ln_status
import store_report
from _ln_host_fixtures import NOW_EPOCH, Kit

ARTIST = "Velvet Orchard"


class AlbumStatusCase(unittest.TestCase):
    def setUp(self) -> None:
        self.kit: Kit = _ln_host_fixtures.make_kit(self)
        self.paths = ln_paths.paths_for(self.kit.home)
        albums = self.kit.home / "Albums"
        albums.mkdir()
        ln_agents.install(self.kit.host, albums=albums, daily=False)
        self.conn = ln_cache.open_cache(self.paths.cache_db)
        self.addCleanup(self.conn.close)

    def put(self, album: str, state: str) -> None:
        key = ln_names.album_cover_key(ARTIST, album)
        ln_album_cache.put_album(
            self.conn, key=key, artist=ARTIST, album=album, state=state, now=NOW_EPOCH
        )

    def fail_album(self, album: str, reason: str) -> None:
        key = ln_names.album_cover_key(ARTIST, album)
        ln_album_cache.mark_album_failed(
            self.conn, key=key, artist=ARTIST, album=album, reason=reason,
            now=NOW_EPOCH - 3 * ln_cache.RETRY_FIRST_S,
        )  # fmt: skip

    def gather(self) -> store_report.StatusReport:
        return ln_status.gather(self.kit.host)


class AlbumRowsTest(AlbumStatusCase):
    def test_the_albums_row_counts_each_state(self) -> None:
        for album, state in (
            ("A", "sure"),
            ("B", "sure"),
            ("C", "review"),
            ("D", "no_match"),
        ):
            self.put(album, state)
        rows = dict(self.gather().rows)
        self.assertEqual(rows["albums"], "2 sure, 1 review, 1 no match, 0 failed")
        self.assertEqual(self.gather().exit_code, 0)

    def test_an_album_past_its_retry_time_needs_attention(self) -> None:
        self.fail_album("Low Tide", "musicbrainz.org/ws/2/release-group timed out")
        report = self.gather()
        self.assertEqual(report.exit_code, 1)
        self.assertEqual(dict(report.rows)["failures past their retry time"], "1")
        self.assertEqual(
            [r.text for r in report.reasons],
            [
                "1 failed lookup is past its retry time; newest: "
                "musicbrainz.org/ws/2/release-group timed out"
            ],
        )

    def test_a_cache_from_before_album_notes_reads_as_no_albums(self) -> None:
        self.conn.close()
        raw = sqlite3.connect(self.paths.cache_db, isolation_level=None)
        self.addCleanup(raw.close)
        raw.execute("DROP TABLE albums")
        raw.execute("DROP TABLE songs")
        report = self.gather()
        self.assertEqual(report.exit_code, 0, report.reasons)
        rows = dict(report.rows)
        self.assertEqual(rows["albums"], "0 sure, 0 review, 0 no match, 0 failed")
        self.assertEqual(rows["songs"], "0 sure, 0 review, 0 no match, 0 failed")


class SongRowsTest(AlbumStatusCase):
    def test_the_songs_row_counts_each_state_and_a_due_song_needs_attention(
        self,
    ) -> None:
        key = ln_names.song_key(ARTIST, "Low Water", None)
        ln_song_cache.put_song(
            self.conn, key=key, artist=ARTIST, title="Low Water", album=None,
            state="sure", now=NOW_EPOCH,
        )  # fmt: skip
        other = ln_names.song_key(ARTIST, "Lamplight", None)
        ln_song_cache.mark_song_failed(
            self.conn, key=other, artist=ARTIST, title="Lamplight", album=None,
            reason="invented", now=NOW_EPOCH - 3 * ln_cache.RETRY_FIRST_S,
        )  # fmt: skip
        report = self.gather()
        rows = dict(report.rows)
        self.assertEqual(rows["songs"], "1 sure, 0 review, 0 no match, 1 failed")
        self.assertEqual(report.exit_code, 1)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
