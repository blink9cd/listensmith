"""Tests for provider-aware cover_for and fetch_cover_now in ln_read."""

from __future__ import annotations

import inspect
import json
import sqlite3
import unittest
import urllib.error
import urllib.parse
from email.message import Message

import _ln_fixtures
import cover_art
import ln_cache
import ln_cover
import ln_names
import ln_paths
import ln_read
import ln_run
import run_lock
from ln_types import Paths

NOW = 1_800_000_000
ARTIST = "The Paper Lanterns"
ALBUM = "Harbor Lights"
APPLE_ID = "1700000001"
SPOTIFY_ID = "4uLU6hMCjMI75M1A2tKUQC"
SPOTIFY_ART = "https://i.scdn.co/image/ab67616d0000b2730123456789abcdef"
THUMB = "https://is1-ssl.mzstatic.com/image/thumb/Music/v4/ab/cd/100x100bb.jpg"
COVER = THUMB.replace("100x100bb.jpg", "1200x1200bb.jpg")
JPEG = b"\xff\xd8\xff\xe0invented"
WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8 invented"


def search_url(term: str) -> str:
    params = {"term": term, "entity": "album", "limit": cover_art._SEARCH_LIMIT}
    return f"{cover_art._SEARCH_ENDPOINT}?{urllib.parse.urlencode(params)}"


def lookup_url(catalog_id: str) -> str:
    return f"{ln_cover.LOOKUP}?{urllib.parse.urlencode({'id': catalog_id})}"


def results(*records: dict[str, object]) -> bytes:
    return json.dumps({"results": list(records)}).encode()


class CoverReadCase(unittest.TestCase):
    def setUp(self) -> None:
        self.home = _ln_fixtures.temp_home(self)
        self.paths: Paths = ln_paths.paths_for(self.home)

    def cache(self) -> sqlite3.Connection:
        conn = ln_cache.open_cache(self.paths.cache_db)
        self.addCleanup(conn.close)
        return conn

    def put_cover(self, key: str, ext: str = "jpg") -> None:
        conn = self.cache()
        self.paths.covers.mkdir(parents=True, exist_ok=True)
        (self.paths.covers / f"{key}.{ext}").write_bytes(
            WEBP if ext == "webp" else JPEG
        )
        ln_cache.put_cover(conn, key=key, state="held", now=NOW, file=f"{key}.{ext}")


class ProviderCoverForTest(CoverReadCase):
    def test_finds_provider_cover_and_webp_extension(self) -> None:
        key = ln_names.catalog_cover_key(SPOTIFY_ID, "spotify")
        self.put_cover(key, ext="webp")
        found = ln_read.cover_for(
            self.paths,
            catalog_id=SPOTIFY_ID,
            catalog_provider="spotify",
            artist=ARTIST,
            album=ALBUM,
        )
        self.assertEqual(found, self.paths.covers / f"{key}.webp")

    def test_falls_back_to_album_cover_when_provider_key_absent(self) -> None:
        album_key = ln_names.album_cover_key(ARTIST, ALBUM)
        self.put_cover(album_key, ext="jpg")
        found = ln_read.cover_for(
            self.paths,
            catalog_id=SPOTIFY_ID,
            catalog_provider="spotify",
            artist=ARTIST,
            album=ALBUM,
        )
        self.assertEqual(found, self.paths.covers / f"{album_key}.jpg")

    def test_bad_provider_falls_back_to_album_key(self) -> None:
        album_key = ln_names.album_cover_key(ARTIST, ALBUM)
        self.put_cover(album_key, ext="jpg")
        found = ln_read.cover_for(
            self.paths,
            catalog_id=SPOTIFY_ID,
            catalog_provider="BAD-PROVIDER",
            artist=ARTIST,
            album=ALBUM,
        )
        self.assertEqual(found, self.paths.covers / f"{album_key}.jpg")


class FetchCoverNowTest(CoverReadCase):
    def test_fetches_direct_artwork_and_short_circuits_when_held(self) -> None:
        fake = _ln_fixtures.FakeFetch({SPOTIFY_ART: WEBP})
        key = ln_names.catalog_cover_key(SPOTIFY_ID, "spotify")
        first = ln_read.fetch_cover_now(
            self.home,
            catalog_provider="spotify",
            catalog_id=SPOTIFY_ID,
            artist=ARTIST,
            album=ALBUM,
            artwork_url=SPOTIFY_ART,
            fetch=_ln_fixtures.as_fetcher(fake),
            now=lambda: NOW,
        )
        self.assertEqual((first.state, first.key), ("held", key))
        self.assertTrue((self.paths.covers / f"{key}.webp").is_file())
        second = ln_read.fetch_cover_now(
            self.home,
            catalog_provider="spotify",
            catalog_id=SPOTIFY_ID,
            artist=ARTIST,
            album=ALBUM,
            artwork_url=SPOTIFY_ART,
            fetch=_ln_fixtures.as_fetcher(fake),
            now=lambda: NOW,
        )
        self.assertEqual(second.state, "skipped")
        self.assertEqual(fake.calls, [SPOTIFY_ART])

    def test_fetches_apple_catalog_cover(self) -> None:
        record = {
            "artistName": ARTIST,
            "collectionName": ALBUM,
            "collectionId": 1,
            "artworkUrl100": THUMB,
        }
        fake = _ln_fixtures.FakeFetch(
            {
                lookup_url(APPLE_ID): results(
                    {"artistName": ARTIST, "collectionName": ALBUM}
                ),
                search_url(f"{ARTIST} {ALBUM}"): results(record),
                search_url(ARTIST): results(record),
                COVER: JPEG,
            }
        )
        outcome = ln_read.fetch_cover_now(
            self.home,
            catalog_provider="apple_music",
            catalog_id=APPLE_ID,
            artist=ARTIST,
            album=ALBUM,
            fetch=_ln_fixtures.as_fetcher(fake),
            now=lambda: NOW,
        )
        self.assertEqual(
            (outcome.state, outcome.key),
            ("held", ln_names.catalog_cover_key(APPLE_ID)),
        )

    def test_falls_back_to_album_key_for_non_apple_without_artwork_or_bad_apple_id(
        self,
    ) -> None:
        record = {
            "artistName": ARTIST,
            "collectionName": ALBUM,
            "collectionId": 1,
            "artworkUrl100": THUMB,
        }
        fake = _ln_fixtures.FakeFetch(
            {
                search_url(f"{ARTIST} {ALBUM}"): results(record),
                search_url(ARTIST): results(record),
                COVER: JPEG,
            }
        )
        album_key = ln_names.album_cover_key(ARTIST, ALBUM)
        outcome = ln_read.fetch_cover_now(
            self.home,
            catalog_provider="spotify",
            catalog_id=SPOTIFY_ID,
            artist=ARTIST,
            album=ALBUM,
            fetch=_ln_fixtures.as_fetcher(fake),
            now=lambda: NOW,
        )
        self.assertEqual((outcome.state, outcome.key), ("held", album_key))

        # Non-digit Apple ID also falls back to album key (already held now -> skipped).
        second = ln_read.fetch_cover_now(
            self.home,
            catalog_provider="apple_music",
            catalog_id="not-digits",
            artist=ARTIST,
            album=ALBUM,
            fetch=_ln_fixtures.as_fetcher(fake),
            now=lambda: NOW,
        )
        self.assertEqual((second.state, second.key), ("skipped", album_key))

    def test_nothing_to_look_up_skips_without_creating_cache(self) -> None:
        fake = _ln_fixtures.FakeFetch({})
        outcome = ln_read.fetch_cover_now(
            self.home,
            catalog_provider="spotify",
            catalog_id=SPOTIFY_ID,
            artist=ARTIST,
            album=None,
            fetch=_ln_fixtures.as_fetcher(fake),
            now=lambda: NOW,
        )
        self.assertEqual(outcome.state, "skipped")
        self.assertFalse(self.paths.cache_db.exists())

    def test_lock_held_skips_immediately(self) -> None:
        self.paths.root.mkdir(parents=True)
        lock = run_lock.acquire(self.paths.lock)
        assert lock is not None
        self.addCleanup(lock.release)
        fake = _ln_fixtures.FakeFetch({})
        outcome = ln_read.fetch_cover_now(
            self.home,
            catalog_provider="spotify",
            catalog_id=SPOTIFY_ID,
            artist=ARTIST,
            album=ALBUM,
            artwork_url=SPOTIFY_ART,
            fetch=_ln_fixtures.as_fetcher(fake),
            now=lambda: NOW,
        )
        self.assertEqual(
            (outcome.state, outcome.detail), ("skipped", ln_read.LOCK_HELD)
        )

    def test_retry_failed_forces_retry(self) -> None:
        err = urllib.error.HTTPError(SPOTIFY_ART, 500, "err", Message(), None)
        fake = _ln_fixtures.FakeFetch({SPOTIFY_ART: err})
        first = ln_read.fetch_cover_now(
            self.home,
            catalog_provider="spotify",
            catalog_id=SPOTIFY_ID,
            artist=ARTIST,
            album=ALBUM,
            artwork_url=SPOTIFY_ART,
            fetch=_ln_fixtures.as_fetcher(fake),
            now=lambda: NOW,
        )
        self.assertEqual(first.state, "failed")
        second = ln_read.fetch_cover_now(
            self.home,
            catalog_provider="spotify",
            catalog_id=SPOTIFY_ID,
            artist=ARTIST,
            album=ALBUM,
            artwork_url=SPOTIFY_ART,
            fetch=_ln_fixtures.as_fetcher(fake),
            now=lambda: NOW,
            retry_failed=True,
        )
        self.assertEqual(second.state, "failed")
        self.assertEqual(len(fake.calls), 2)

    def test_default_now_is_ln_run_epoch_now(self) -> None:
        default = inspect.signature(ln_read.fetch_cover_now).parameters["now"].default
        self.assertIs(default, ln_run.epoch_now)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
