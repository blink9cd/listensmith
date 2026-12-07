"""Tests for album and song overrides: TOML storage, validation, and read-time application."""

from __future__ import annotations

import unittest

import _ln_fixtures
import ln_album_cache
import ln_cache
import ln_names
import ln_overrides
import ln_paths
import ln_read
import ln_song_cache
import ln_song_read
from _ln_fixtures import ARTIST, MBID_1, MBID_2
from ln_types import AlbumOverride, ArtistOverride, Overrides, Paths, SongOverride

NOW = 1_800_000_000
ALBUM = "Harbor Lights"
TITLE = "Low Water"


def make_paths(test: unittest.TestCase) -> Paths:
    """Linernotes paths under a fresh temporary home."""
    return ln_paths.paths_for(_ln_fixtures.temp_home(test))


class AlbumSongTomlTest(unittest.TestCase):
    def test_album_and_song_overrides_round_trip(self) -> None:
        paths = make_paths(self)
        akey = ln_names.album_cover_key(ARTIST, ALBUM)
        skey = ln_names.song_key(ARTIST, TITLE, ALBUM)
        skey_no_album = ln_names.song_key(ARTIST, TITLE, None)
        original = Overrides(
            artists={},
            covers={},
            albums={
                akey: AlbumOverride(
                    key=akey,
                    artist=ARTIST,
                    album=ALBUM,
                    mbid=MBID_1,
                    summary="Own album note.",
                ),
                "album-0000000000000001": AlbumOverride(
                    key="album-0000000000000001", no_match=True
                ),
            },
            songs={
                skey: SongOverride(
                    key=skey, artist=ARTIST, title=TITLE, album=ALBUM, mbid=MBID_2
                ),
                skey_no_album: SongOverride(
                    key=skey_no_album,
                    artist=ARTIST,
                    title=TITLE,
                    album=None,
                    no_match=True,
                    summary="Own song note.",
                ),
                "song-0000000000000001": SongOverride(
                    key="song-0000000000000001", mbid=MBID_1
                ),
            },
        )
        ln_overrides.save(paths, original)
        self.assertEqual(ln_overrides.load(paths), original)

    def test_with_album_and_with_song_merge_and_preserve_other_sections(self) -> None:
        akey = ln_names.album_cover_key(ARTIST, ALBUM)
        skey = ln_names.song_key(ARTIST, TITLE, ALBUM)
        base = Overrides(artists={}, covers={})
        step1 = ln_overrides.with_album(
            base, AlbumOverride(key=akey, artist=ARTIST, album=ALBUM, mbid=MBID_1)
        )
        step2 = ln_overrides.with_album(
            step1,
            AlbumOverride(key=akey, artist=ARTIST, album=ALBUM, summary="Custom."),
        )
        self.assertEqual(step2.albums[akey].mbid, MBID_1)
        self.assertEqual(step2.albums[akey].summary, "Custom.")
        step3 = ln_overrides.with_album(
            step2, AlbumOverride(key=akey, artist=ARTIST, album=ALBUM, no_match=True)
        )
        self.assertIsNone(step3.albums[akey].mbid)
        self.assertTrue(step3.albums[akey].no_match)
        self.assertEqual(step3.albums[akey].summary, "Custom.")

        step4 = ln_overrides.with_song(
            step3,
            SongOverride(
                key=skey, artist=ARTIST, title=TITLE, album=ALBUM, mbid=MBID_2
            ),
        )
        step5 = ln_overrides.with_song(
            step4,
            SongOverride(
                key=skey, artist=ARTIST, title=TITLE, album=ALBUM, summary="Song."
            ),
        )
        self.assertEqual(step5.songs[skey].mbid, MBID_2)
        self.assertEqual(step5.songs[skey].summary, "Song.")
        step6 = ln_overrides.with_artist(step5, ArtistOverride(ARTIST, no_match=True))
        step7 = ln_overrides.with_cover(step6, "catalog-1700000001", "c.jpg")
        self.assertIn(akey, step7.albums)
        self.assertIn(skey, step7.songs)

    def test_invalid_album_and_song_entries_are_refused(self) -> None:
        akey = ln_names.album_cover_key(ARTIST, ALBUM)
        skey = ln_names.song_key(ARTIST, TITLE, ALBUM)
        bad_texts = [
            f'[album."{akey}"]\nmbid = "{MBID_1}"\nno_match = true\n',
            f'[album."{akey}"]\nmbid = "not-a-uuid"\n',
            f'[album."{akey}"]\nunknown = 1\n',
            '[album."../bad"]\nno_match = true\n',
            f'[album."{akey}"]\nartist = 123\n',
            'album = "not a table"\n',
            '[album]\nfoo = "not a table"\n',
            f'[song."{skey}"]\nmbid = "{MBID_2}"\nno_match = true\n',
            f'[song."{skey}"]\nmbid = "not-a-uuid"\n',
            f'[song."{skey}"]\nunknown = 1\n',
            '[song."../bad"]\nno_match = true\n',
            'song = "not a table"\n',
            '[song]\nfoo = "not a table"\n',
        ]
        for text in bad_texts:
            with self.subTest(text=text):
                with self.assertRaises(ln_overrides.OverrideError):
                    ln_overrides.parse(text)

    def test_validate_refuses_mismatched_keys_and_surrogates(self) -> None:
        akey = ln_names.album_cover_key(ARTIST, ALBUM)
        skey = ln_names.song_key(ARTIST, TITLE, ALBUM)
        cases = [
            Overrides(
                artists={},
                covers={},
                albums={"wrong": AlbumOverride(key=akey, no_match=True)},
            ),
            Overrides(
                artists={},
                covers={},
                songs={"wrong": SongOverride(key=skey, no_match=True)},
            ),
            Overrides(
                artists={},
                covers={},
                albums={akey: AlbumOverride(key=akey, summary="\ud800")},
            ),
            Overrides(
                artists={},
                covers={},
                songs={skey: SongOverride(key=skey, summary="\ud800")},
            ),
        ]
        for bad in cases:
            with self.subTest(bad=bad):
                with self.assertRaises(ln_overrides.OverrideError):
                    ln_overrides.validate(bad)


class ReadTimeAlbumSongOverrideTest(unittest.TestCase):
    def setUp(self) -> None:
        self.paths = make_paths(self)
        self.akey = ln_names.album_cover_key(ARTIST, ALBUM)
        self.skey = ln_names.song_key(ARTIST, TITLE, ALBUM)

    def put_sure_album(self) -> None:
        conn = ln_cache.open_cache(self.paths.cache_db)
        self.addCleanup(conn.close)
        ln_album_cache.put_album(
            conn,
            key=self.akey,
            artist=ARTIST,
            album=ALBUM,
            state="sure",
            now=NOW,
            mbid=MBID_1,
            year=2021,
            summary="Fetched album summary.",
            page_url="https://en.wikipedia.org/wiki/Invented",
            tracks=ln_album_cache.tracks_text(("Track One",)),
        )

    def put_sure_song(self) -> None:
        conn = ln_cache.open_cache(self.paths.cache_db)
        self.addCleanup(conn.close)
        ln_song_cache.put_song(
            conn,
            key=self.skey,
            artist=ARTIST,
            title=TITLE,
            album=ALBUM,
            state="sure",
            now=NOW,
            mbid=MBID_2,
            writers=ln_song_cache.names_text(("Ana Vale",)),
            producers=ln_song_cache.names_text(("Jun Okafor",)),
            featuring=ln_song_cache.names_text(()),
            summary="Fetched song summary.",
            page_url="https://en.wikipedia.org/wiki/Invented_Song",
        )

    def test_album_summary_override_replaces_fetched_summary_and_drops_page_url(
        self,
    ) -> None:
        self.put_sure_album()
        ln_overrides.save(
            self.paths,
            Overrides(
                artists={},
                covers={},
                albums={
                    self.akey: AlbumOverride(
                        self.akey, ARTIST, ALBUM, summary="Owner note."
                    )
                },
            ),
        )
        info = ln_read.album_info(self.paths, ARTIST, ALBUM)
        assert info is not None
        self.assertEqual(info.state, "sure")
        self.assertEqual(info.summary, "Owner note.")
        self.assertIsNone(info.page_url)
        self.assertEqual(info.year, 2021)
        self.assertEqual(info.tracks, ("Track One",))

    def test_album_no_match_override_suppresses_fetched_notes(self) -> None:
        self.put_sure_album()
        ln_overrides.save(
            self.paths,
            Overrides(
                artists={},
                covers={},
                albums={
                    self.akey: AlbumOverride(self.akey, ARTIST, ALBUM, no_match=True)
                },
            ),
        )
        info = ln_read.album_info(self.paths, ARTIST, ALBUM)
        assert info is not None
        self.assertEqual(info.state, "no_match")
        self.assertIsNone(info.mbid)
        self.assertIsNone(info.year)
        self.assertIsNone(info.summary)
        self.assertEqual(info.tracks, ())

    def test_album_summary_override_works_without_cache_row(self) -> None:
        ln_overrides.save(
            self.paths,
            Overrides(
                artists={},
                covers={},
                albums={
                    self.akey: AlbumOverride(
                        self.akey, ARTIST, ALBUM, mbid=MBID_1, summary="Pending note."
                    )
                },
            ),
        )
        info = ln_read.album_info(self.paths, ARTIST, ALBUM)
        assert info is not None
        self.assertEqual(info.state, ln_read.PENDING)
        self.assertEqual(info.mbid, MBID_1)
        self.assertEqual(info.summary, "Pending note.")
        self.assertEqual(info.artist, ARTIST)
        self.assertEqual(info.album, ALBUM)

    def test_song_summary_override_replaces_fetched_summary_and_drops_page_url(
        self,
    ) -> None:
        self.put_sure_song()
        ln_overrides.save(
            self.paths,
            Overrides(
                artists={},
                covers={},
                songs={
                    self.skey: SongOverride(
                        self.skey, ARTIST, TITLE, ALBUM, summary="Owner song note."
                    )
                },
            ),
        )
        info = ln_song_read.song_info(self.paths, ARTIST, TITLE, ALBUM)
        assert info is not None
        self.assertEqual(info.state, "sure")
        self.assertEqual(info.summary, "Owner song note.")
        self.assertIsNone(info.page_url)
        self.assertEqual(info.writers, ("Ana Vale",))

    def test_song_no_match_override_suppresses_fetched_notes(self) -> None:
        self.put_sure_song()
        ln_overrides.save(
            self.paths,
            Overrides(
                artists={},
                covers={},
                songs={
                    self.skey: SongOverride(
                        self.skey, ARTIST, TITLE, ALBUM, no_match=True
                    )
                },
            ),
        )
        info = ln_song_read.song_info(self.paths, ARTIST, TITLE, ALBUM)
        assert info is not None
        self.assertEqual(info.state, "no_match")
        self.assertIsNone(info.mbid)
        self.assertEqual(info.writers, ())
        self.assertIsNone(info.summary)

    def test_song_summary_override_works_without_cache_row(self) -> None:
        ln_overrides.save(
            self.paths,
            Overrides(
                artists={},
                covers={},
                songs={
                    self.skey: SongOverride(
                        self.skey,
                        ARTIST,
                        TITLE,
                        ALBUM,
                        mbid=MBID_2,
                        summary="Pending song note.",
                    )
                },
            ),
        )
        info = ln_song_read.song_info(self.paths, ARTIST, TITLE, ALBUM)
        assert info is not None
        self.assertEqual(info.state, ln_read.PENDING)
        self.assertEqual(info.mbid, MBID_2)
        self.assertEqual(info.summary, "Pending song note.")
        self.assertEqual(info.artist, ARTIST)
        self.assertEqual(info.title, TITLE)
        self.assertEqual(info.album, ALBUM)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
