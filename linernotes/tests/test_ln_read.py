"""Tests for ln_read: the relay's read API, overrides applied, and its fetch-now entry."""

from __future__ import annotations

import inspect
import json
import sqlite3
import unittest
import urllib.error
from email.message import Message
from unittest import mock

import _ln_fixtures
import ln_album_cache
import ln_cache
import ln_musicbrainz
import ln_names
import ln_overrides
import ln_paths
import ln_read
import ln_run
import ln_store_read
import run_lock
from _ln_fixtures import ARTIST, MBID_1, MBID_2
from ln_names import artist_key
from ln_types import ArtistOverride, ArtistSeed, Credit, Outcome, Overrides, Paths

NOW = 1_800_000_000
JPEG = b"\xff\xd8\xff" + b"invented"
CATALOG_ID = "1700000001"
#: An invented artist whose name holds an emoji's variation selector, and the same name
#: without it, which keys the same.
HEART_NY = "I \u2764\ufe0f NY"
HEART_NY_BARE = "I \u2764 NY"


def relation_url(mbid: str) -> str:
    return f"{ln_musicbrainz.BASE}/artist/{mbid}?inc=url-rels&fmt=json"


class ReadCase(unittest.TestCase):
    def setUp(self) -> None:
        self.home = _ln_fixtures.temp_home(self)
        self.paths: Paths = ln_paths.paths_for(self.home)

    def cache(self) -> sqlite3.Connection:
        conn = ln_cache.open_cache(self.paths.cache_db)
        self.addCleanup(conn.close)
        return conn

    def put_sure(self, *, photo: bool = True) -> None:
        conn = self.cache()
        fields: dict[str, object] = {}
        if photo:
            self.paths.photos.mkdir(parents=True, exist_ok=True)
            (self.paths.photos / "abc.jpg").write_bytes(JPEG)
            fields = {
                "photo_file": "abc.jpg",
                "photo_license": "CC BY 4.0",
                "photo_author": "An Invented Photographer",
                "photo_source": "https://commons.wikimedia.org/wiki/File:Invented.jpg",
                "photo_nonfree": 0,
            }
        ln_cache.put_artist(
            conn, key=artist_key(ARTIST), name=ARTIST, state="sure", now=NOW,
            mbid=MBID_1, summary="An invented band.",
            page_url="https://en.wikipedia.org/wiki/Invented", **fields,
        )  # fmt: skip

    def save_override(self, override: ArtistOverride) -> None:
        overrides = ln_overrides.with_artist(ln_overrides.load(self.paths), override)
        ln_overrides.save(self.paths, overrides)

    def owner_file(self, name: str) -> None:
        self.paths.overrides_dir.mkdir(parents=True, exist_ok=True)
        (self.paths.overrides_dir / name).write_bytes(JPEG)


class ArtistInfoTest(ReadCase):
    def test_nothing_held_is_none_and_creates_no_cache(self) -> None:
        self.assertIsNone(ln_read.artist_info(self.paths, ARTIST))
        self.assertFalse(self.paths.cache_db.exists())

    def test_an_unknown_artist_in_a_cache_is_none(self) -> None:
        self.put_sure()
        self.assertIsNone(ln_read.artist_info(self.paths, "Nobody Invented"))

    def test_a_sure_row_with_its_photo_and_credit(self) -> None:
        self.put_sure()
        info = ln_read.artist_info(self.paths, ARTIST.upper())
        assert info is not None
        self.assertEqual(
            (info.name, info.state, info.mbid, info.summary, info.page_url),
            (
                ARTIST,
                "sure",
                MBID_1,
                "An invented band.",
                "https://en.wikipedia.org/wiki/Invented",
            ),
        )
        self.assertEqual(info.photo, self.paths.photos / "abc.jpg")
        self.assertEqual(
            info.credit,
            Credit(
                license="CC BY 4.0",
                author="An Invented Photographer",
                source_url="https://commons.wikimedia.org/wiki/File:Invented.jpg",
                nonfree=False,
                image_url="",
            ),
        )

    def test_a_photo_file_gone_from_disk_is_no_photo(self) -> None:
        self.put_sure()
        (self.paths.photos / "abc.jpg").unlink()
        info = ln_read.artist_info(self.paths, ARTIST)
        assert info is not None
        self.assertIsNone(info.photo)
        self.assertIsNone(info.credit)

    def test_a_summary_override_replaces_the_text_and_drops_the_page(self) -> None:
        self.put_sure()
        self.save_override(ArtistOverride(ARTIST, summary="The owner's own words."))
        info = ln_read.artist_info(self.paths, ARTIST)
        assert info is not None
        self.assertEqual(info.summary, "The owner's own words.")
        self.assertIsNone(info.page_url)
        self.assertEqual(info.photo, self.paths.photos / "abc.jpg")

    def test_a_photo_override_with_credit_text(self) -> None:
        self.put_sure()
        self.owner_file("artist-1a2b3c4d.jpg")
        self.save_override(
            ArtistOverride(
                ARTIST, photo="artist-1a2b3c4d.jpg", photo_credit="Invented credit"
            )
        )
        info = ln_read.artist_info(self.paths, ARTIST)
        assert info is not None
        self.assertEqual(info.photo, self.paths.overrides_dir / "artist-1a2b3c4d.jpg")
        assert info.credit is not None
        self.assertEqual(info.credit.author, "Invented credit")
        self.assertEqual(info.credit.license, "")

    def test_a_photo_override_without_credit_text_has_no_credit(self) -> None:
        self.put_sure(photo=False)
        self.owner_file("artist-1a2b3c4d.jpg")
        self.save_override(ArtistOverride(ARTIST, photo="artist-1a2b3c4d.jpg"))
        info = ln_read.artist_info(self.paths, ARTIST)
        assert info is not None
        self.assertEqual(info.photo, self.paths.overrides_dir / "artist-1a2b3c4d.jpg")
        self.assertIsNone(info.credit)

    def test_a_photo_ruled_under_a_selector_keyed_stem_still_applies(self) -> None:
        # The ruling names its file, so a stem made from the old key keeps working.
        stem = "photo-" + ("0" * 16)  # what the old key's hash named it, invented
        self.owner_file(f"{stem}.jpg")
        self.save_override(ArtistOverride(HEART_NY, photo=f"{stem}.jpg"))
        for name in (HEART_NY, HEART_NY_BARE):
            with self.subTest(name=ascii(name)):
                info = ln_read.artist_info(self.paths, name)
                assert info is not None
                self.assertEqual(info.photo, self.paths.overrides_dir / f"{stem}.jpg")

    def test_a_no_match_override_wins_over_the_row(self) -> None:
        self.put_sure(photo=False)
        self.save_override(ArtistOverride(ARTIST, no_match=True))
        info = ln_read.artist_info(self.paths, ARTIST)
        assert info is not None
        self.assertEqual(
            (info.state, info.mbid, info.summary), ("no_match", None, None)
        )

    def test_an_override_alone_is_pending_with_its_mbid(self) -> None:
        self.save_override(ArtistOverride(ARTIST, mbid=MBID_2))
        info = ln_read.artist_info(self.paths, ARTIST)
        assert info is not None
        self.assertEqual(
            (info.name, info.state, info.mbid), (ARTIST, "pending", MBID_2)
        )

    def test_a_blank_name_is_none(self) -> None:
        self.put_sure()
        self.assertIsNone(ln_read.artist_info(self.paths, "  "))


class CoverForTest(ReadCase):
    def put_cover(self, key: str, *, write: bool = True) -> None:
        conn = self.cache()
        if write:
            self.paths.covers.mkdir(parents=True, exist_ok=True)
            (self.paths.covers / f"{key}.jpg").write_bytes(JPEG)
        ln_cache.put_cover(conn, key=key, state="held", now=NOW, file=f"{key}.jpg")

    def test_by_catalog_id(self) -> None:
        key = ln_names.catalog_cover_key(CATALOG_ID)
        self.put_cover(key)
        self.assertEqual(
            ln_read.cover_for(self.paths, catalog_id=CATALOG_ID),
            self.paths.covers / f"{key}.jpg",
        )

    def test_by_names(self) -> None:
        key = ln_names.album_cover_key(ARTIST, "Night Ferry")
        self.put_cover(key)
        self.assertEqual(
            ln_read.cover_for(self.paths, artist=ARTIST, album="Night Ferry"),
            self.paths.covers / f"{key}.jpg",
        )

    def test_a_catalog_miss_falls_back_to_the_names(self) -> None:
        key = ln_names.album_cover_key(ARTIST, "Night Ferry")
        self.put_cover(key)
        found = ln_read.cover_for(
            self.paths, catalog_id=CATALOG_ID, artist=ARTIST, album="Night Ferry"
        )
        self.assertEqual(found, self.paths.covers / f"{key}.jpg")

    def test_an_override_under_the_schema_1_album_key_still_wins(self) -> None:
        legacy = ln_names.legacy_album_cover_key(ARTIST, "Night Ferry")
        self.owner_file("mine.jpg")
        ln_overrides.save(
            self.paths,
            ln_overrides.with_cover(ln_overrides.load(self.paths), legacy, "mine.jpg"),
        )
        self.assertEqual(
            ln_read.cover_for(self.paths, artist=ARTIST, album="Night Ferry"),
            self.paths.overrides_dir / "mine.jpg",
        )

    def test_an_override_under_the_schema_2_album_key_still_wins(self) -> None:
        # The one real loss: a cover ruled under a key that kept the selector still
        # applies to the spelling it was ruled for. Schema 2 keyed the bare spelling
        # apart, so the ruling never applied to it, and still does not.
        old = ln_names.schema_2_album_cover_key(HEART_NY, "Night Ferry")
        self.owner_file("mine.jpg")
        ln_overrides.save(
            self.paths,
            ln_overrides.with_cover(ln_overrides.load(self.paths), old, "mine.jpg"),
        )
        self.assertEqual(
            ln_read.cover_for(self.paths, artist=HEART_NY, album="Night Ferry"),
            self.paths.overrides_dir / "mine.jpg",
        )
        self.assertIsNone(
            ln_read.cover_for(self.paths, artist=HEART_NY_BARE, album="Night Ferry")
        )

    def test_an_override_under_the_schema_3_album_key_still_wins(self) -> None:
        # Schema 3 left apart what casefold splits off a letter; a cover ruled under
        # its key still applies once the key composes it again.
        artist = "Ζωΐ Lantern"
        old = ln_names.schema_3_album_cover_key(artist, "Night Ferry")
        self.assertNotEqual(old, ln_names.album_cover_key(artist, "Night Ferry"))
        self.owner_file("mine.jpg")
        ln_overrides.save(
            self.paths,
            ln_overrides.with_cover(ln_overrides.load(self.paths), old, "mine.jpg"),
        )
        self.assertEqual(
            ln_read.cover_for(self.paths, artist=artist, album="Night Ferry"),
            self.paths.overrides_dir / "mine.jpg",
        )

    def test_an_override_wins(self) -> None:
        key = ln_names.catalog_cover_key(CATALOG_ID)
        self.put_cover(key)
        self.owner_file(f"cover-{key}.jpg")
        ln_overrides.save(
            self.paths,
            ln_overrides.with_cover(
                ln_overrides.load(self.paths), key, f"cover-{key}.jpg"
            ),
        )
        self.assertEqual(
            ln_read.cover_for(self.paths, catalog_id=CATALOG_ID),
            self.paths.overrides_dir / f"cover-{key}.jpg",
        )

    def test_nothing_to_look_up_or_a_bad_id_or_no_cache_is_none(self) -> None:
        self.assertIsNone(ln_read.cover_for(self.paths, catalog_id=CATALOG_ID))
        self.put_cover(ln_names.catalog_cover_key(CATALOG_ID))
        self.assertIsNone(ln_read.cover_for(self.paths))
        self.assertIsNone(ln_read.cover_for(self.paths, artist=ARTIST))
        self.assertIsNone(ln_read.cover_for(self.paths, catalog_id="17/../x"))

    def test_a_held_row_whose_file_is_gone_is_none(self) -> None:
        self.put_cover(ln_names.catalog_cover_key(CATALOG_ID), write=False)
        self.assertIsNone(ln_read.cover_for(self.paths, catalog_id=CATALOG_ID))

    def test_a_review_row_is_none(self) -> None:
        conn = self.cache()
        key = ln_names.catalog_cover_key(CATALOG_ID)
        ln_cache.put_cover(conn, key=key, state="review", now=NOW, reason="no match")
        self.assertIsNone(ln_read.cover_for(self.paths, catalog_id=CATALOG_ID))


class FetchNowTest(ReadCase):
    SEED = ArtistSeed(ARTIST, frozenset({"Night Ferry"}), MBID_1)

    def fetch_now(self, responses: dict[str, bytes | Exception]) -> Outcome:
        fake = _ln_fixtures.FakeFetch(responses)
        return ln_read.fetch_now(
            self.home, self.SEED, fetch=_ln_fixtures.as_fetcher(fake), now=lambda: NOW
        )

    def test_fetches_and_caches_the_artist(self) -> None:
        outcome = self.fetch_now(
            {relation_url(MBID_1): json.dumps({"relations": []}).encode()}
        )
        self.assertEqual((outcome.state, outcome.label), ("sure", ARTIST))
        info = ln_read.artist_info(self.paths, ARTIST)
        assert info is not None
        self.assertEqual(info.mbid, MBID_1)

    def test_a_network_failure_is_a_failed_outcome_not_an_exception(self) -> None:
        error = urllib.error.HTTPError(relation_url(MBID_1), 503, "x", Message(), None)
        outcome = self.fetch_now({relation_url(MBID_1): error})
        self.assertEqual(outcome.state, "failed")

    def test_a_held_lock_skips_without_waiting(self) -> None:
        self.paths.root.mkdir(parents=True)
        lock = run_lock.acquire(self.paths.lock)
        assert lock is not None
        self.addCleanup(lock.release)
        outcome = self.fetch_now({})
        self.assertEqual(
            (outcome.state, outcome.detail), ("skipped", ln_read.LOCK_HELD)
        )
        self.assertFalse(self.paths.cache_db.exists())

    def test_an_override_saved_before_the_call_is_read(self) -> None:
        ln_overrides.save(
            self.paths,
            Overrides(
                artists={artist_key(ARTIST): ArtistOverride(ARTIST, no_match=True)},
                covers={},
            ),
        )
        self.assertEqual(self.fetch_now({}).state, "no_match")

    def test_the_lock_is_free_afterwards(self) -> None:
        self.fetch_now({relation_url(MBID_1): json.dumps({"relations": []}).encode()})
        self.assertFalse(run_lock.is_held(self.paths.lock))


class EpochNowTest(unittest.TestCase):
    def test_fetch_now_reads_the_one_clock_ln_run_defines(self) -> None:
        default = inspect.signature(ln_read.fetch_now).parameters["now"].default
        self.assertIs(default, ln_run.epoch_now)


class OneOpenerTest(ReadCase):
    def test_both_reads_open_the_cache_through_the_one_opener(self) -> None:
        self.assertFalse(hasattr(ln_read, "open_readonly"))
        self.cache()
        real = ln_store_read.open_readonly
        with mock.patch.object(ln_store_read, "open_readonly", side_effect=real) as one:
            ln_read.artist_info(self.paths, ARTIST)
            ln_read.cover_for(self.paths, catalog_id=CATALOG_ID)
        call = mock.call(self.paths.cache_db, timeout=ln_read.READ_TIMEOUT_S)
        self.assertEqual(one.call_args_list, [call, call])


class AlbumInfoContractCase(ReadCase):
    def test_album_info_answers_none_when_no_album_notes_are_held(self) -> None:
        self.assertIsNone(ln_read.album_info(self.paths, ARTIST, "An Invented Album"))


class AlbumInfoTest(ReadCase):
    """`album_info` reads the albums table read-only; only a sure row carries facts."""

    ALBUM = "Harbor Lights"

    def put_album(self, state: str, **fields: object) -> None:
        key = ln_names.album_cover_key(ARTIST, self.ALBUM)
        ln_album_cache.put_album(
            self.cache(), key=key, artist=ARTIST, album=self.ALBUM, state=state,
            now=NOW, **fields,
        )  # fmt: skip

    def test_a_sure_album_carries_its_facts(self) -> None:
        self.put_album(
            "sure", mbid=MBID_2, year=2018, summary="An invented album.",
            page_url="https://en.wikipedia.org/wiki/Invented",
            tracks=ln_album_cache.tracks_text(("Low Water", "Lamplight")),
        )  # fmt: skip
        info = ln_read.album_info(self.paths, ARTIST.upper(), self.ALBUM)
        self.assertEqual(
            info,
            ln_read.AlbumInfo(
                artist=ARTIST, album=self.ALBUM, state="sure", mbid=MBID_2, year=2018,
                summary="An invented album.",
                page_url="https://en.wikipedia.org/wiki/Invented",
                tracks=("Low Water", "Lamplight"),
            ),
        )  # fmt: skip

    def test_an_unsure_album_carries_its_state_alone(self) -> None:
        self.put_album("review", reason="2 release groups match", year=2018)
        info = ln_read.album_info(self.paths, ARTIST, self.ALBUM)
        self.assertEqual(
            info,
            ln_read.AlbumInfo(ARTIST, self.ALBUM, "review", None, None, None, None, ()),
        )

    def test_a_cache_from_before_album_notes_answers_none(self) -> None:
        self.cache().execute("DROP TABLE albums")
        self.assertIsNone(ln_read.album_info(self.paths, ARTIST, self.ALBUM))

    def test_it_never_creates_the_cache(self) -> None:
        self.assertIsNone(ln_read.album_info(self.paths, ARTIST, self.ALBUM))
        self.assertFalse(self.paths.cache_db.exists())

    def test_fetch_album_now_skips_when_lock_held_and_runs_under_lock(self) -> None:
        from unittest import mock

        def _fake_fetch(_url: str, _timeout: float) -> bytes:
            return b"{}"

        with mock.patch.object(ln_read.run_lock, "acquire", return_value=None):
            held = ln_read.fetch_album_now(
                self.home, ARTIST, self.ALBUM, fetch=_fake_fetch
            )
        self.assertEqual(held.state, "skipped")
        self.assertEqual(held.detail, ln_read.LOCK_HELD)

        # Without a settled artist MBID, fetch_album returns skipped (not_identified).
        outcome = ln_read.fetch_album_now(
            self.home, ARTIST, self.ALBUM, fetch=_fake_fetch
        )
        self.assertEqual(outcome.state, "skipped")


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
