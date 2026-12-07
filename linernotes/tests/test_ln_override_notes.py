"""Tests that an artist identity ruling clears that artist's album and song notes too."""

from __future__ import annotations

import sqlite3
import unittest

import _ln_fixtures  # noqa: F401 - the tripwire, and src/ on sys.path
import ln_album
import ln_album_cache
import ln_song
import ln_song_cache
from _ln_cases import ARTIST, CliCase
from _ln_fixtures import MBID_1, MBID_2
from _ln_host_fixtures import NOW_EPOCH

#: Another invented artist, whose notes no ruling on `ARTIST` may touch.
OTHER = "Glass Orchards"


def hold_notes(conn: sqlite3.Connection, artist: str, album: str, title: str) -> None:
    """A sure album row and a sure song row for `artist`, looked up under `MBID_1`."""
    request = ln_album.album_request(artist, album)
    ln_album_cache.put_album(
        conn, key=request.key, artist=artist, album=album, state="sure",
        now=NOW_EPOCH, artist_mbid=MBID_1, summary="An invented album.",
    )  # fmt: skip
    song = ln_song.song_request(artist, title, album)
    ln_song_cache.put_song(
        conn, key=song.key, artist=artist, title=title, album=album, state="sure",
        now=NOW_EPOCH, artist_mbid=MBID_1,
    )  # fmt: skip


class IdentityRulingClearsNotesTest(CliCase):
    def setUp(self) -> None:
        super().setUp()
        conn = self.cache()
        hold_notes(conn, ARTIST, "Low Tide", "Quiet Engines")
        # The key folds case and spacing, so this is the same artist.
        hold_notes(conn, ARTIST.upper(), "Night Ferry", "Lamplight")
        hold_notes(conn, OTHER, "Harbor Lights", "Low Water")

    def artists_held(self) -> tuple[list[str], list[str]]:
        conn = self.cache()
        albums = [r[0] for r in conn.execute("SELECT artist FROM albums ORDER BY 1")]
        songs = [r[0] for r in conn.execute("SELECT artist FROM songs ORDER BY 1")]
        return albums, songs

    def test_an_mbid_ruling_clears_the_artist_s_albums_and_songs(self) -> None:
        self.assertEqual(self.main("override", "--artist", ARTIST, "--mbid", MBID_2), 0)
        self.assertEqual(self.artists_held(), ([OTHER], [OTHER]))

    def test_a_no_match_ruling_clears_them_too(self) -> None:
        self.assertEqual(self.main("override", "--artist", ARTIST, "--no-match"), 0)
        self.assertEqual(self.artists_held(), ([OTHER], [OTHER]))

    def test_a_summary_ruling_keeps_them(self) -> None:
        summary = self.kit.home / "summary.txt"
        summary.write_bytes(b"The owner's words.\n")
        self.main("override", "--artist", ARTIST, "--summary-file", str(summary))
        albums, songs = self.artists_held()
        self.assertEqual((len(albums), len(songs)), (3, 3))


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
