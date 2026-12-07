"""Tests for ln_cover: Apple catalog names, then cover_art's search, then one JPEG on disk."""

from __future__ import annotations

import json
import os
import stat
import unittest
import urllib.error
import urllib.parse
from pathlib import Path
from unittest import mock

import _linernotes_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import _ln_fixtures
import ln_cache
import ln_cover
import ln_names
import ln_overrides
import ln_paths
import store_config
from hypothesis import given
from hypothesis import strategies as st
from ln_types import Context, CoverRequest, Overrides

import cover_art

NOW = 1_800_000_000
CATALOG_ID = "1700000001"
ARTIST = "The Paper Lanterns"
ALBUM = "Harbor Lights"
THUMB = "https://is1-ssl.mzstatic.com/image/thumb/Music/v4/ab/cd/100x100bb.jpg"
COVER = THUMB.replace("100x100bb.jpg", "1200x1200bb.jpg")
JPEG = b"\xff\xd8\xff\xe0 not a real picture"


def lookup_url(catalog_id: str) -> str:
    """Apple's lookup URL, built with the module constant and urlencode."""
    return f"{ln_cover.LOOKUP}?{urllib.parse.urlencode({'id': catalog_id})}"


def search_url(term: str) -> str:
    """cover_art's album-search URL, from its own endpoint and limit constants."""
    params = {"term": term, "entity": "album", "limit": cover_art._SEARCH_LIMIT}
    return f"{cover_art._SEARCH_ENDPOINT}?{urllib.parse.urlencode(params)}"


def results(*records: dict[str, object]) -> bytes:
    """A JSON `results` envelope."""
    return json.dumps({"results": list(records)}).encode()


def album_record() -> dict[str, object]:
    """The one catalog record cover_art should pick."""
    return {
        "artistName": ARTIST,
        "collectionName": ALBUM,
        "collectionId": 1,
        "artworkUrl100": THUMB,
    }


def found_responses() -> dict[str, bytes | Exception]:
    """Every URL a catalog listen touches, ending in a JPEG."""
    return {
        lookup_url(CATALOG_ID): results(
            {"artistName": ARTIST, "collectionName": ALBUM}
        ),
        search_url(f"{ARTIST} {ALBUM}"): results(album_record()),
        search_url(ARTIST): results(album_record()),
        COVER: JPEG,
    }


class CoverCase(unittest.TestCase):
    def build(
        self,
        responses: dict[str, bytes | Exception],
        covers: dict[str, str] | None = None,
    ) -> tuple[Context, _ln_fixtures.FakeFetch]:
        home = _ln_fixtures.temp_home(self)
        paths = ln_paths.paths_for(home)
        cache = ln_cache.open_cache(paths.cache_db)
        self.addCleanup(cache.close)
        fake = _ln_fixtures.FakeFetch(responses)
        ctx = Context(
            fetch=_ln_fixtures.as_fetcher(fake),
            cache=cache,
            paths=paths,
            overrides=Overrides(artists={}, covers=covers or {}),
            now=lambda: NOW,
        )
        return ctx, fake

    def request(
        self, key: str | None = None, catalog: str | None = CATALOG_ID
    ) -> CoverRequest:
        key = key or ln_names.catalog_cover_key(CATALOG_ID)
        return CoverRequest(key=key, artist=ARTIST, album=ALBUM, catalog_id=catalog)


class ParseLookupTest(unittest.TestCase):
    def test_first_result_with_both_names(self) -> None:
        doc: dict[str, object] = {
            "results": [
                {"artistName": "A"},
                {"artistName": "B", "collectionName": "C"},
                {"artistName": "D", "collectionName": "E"},
            ]
        }
        self.assertEqual(ln_cover.parse_lookup(doc), ("B", "C"))

    def test_refuses_other_shapes(self) -> None:
        docs: list[object] = [
            None,
            [],
            {},
            {"results": 3},
            {"results": [3, {"artistName": 1}]},
        ]
        for doc in docs:
            with self.subTest(doc=doc):
                self.assertIsNone(ln_cover.parse_lookup(doc))


class NamesForTest(CoverCase):
    def test_returns_names(self) -> None:
        ctx, _ = self.build(found_responses())
        self.assertEqual(ln_cover.names_for(ctx.fetch, CATALOG_ID), (ARTIST, ALBUM))

    def test_refuses_a_catalog_id_that_is_not_digits(self) -> None:
        ctx, fake = self.build({})
        with self.assertRaises(ValueError):
            ln_cover.names_for(ctx.fetch, "1/../2")
        self.assertEqual(fake.calls, [])


class FetchCoverTest(CoverCase):
    def test_catalog_listen_is_held_and_written_private(self) -> None:
        ctx, _ = self.build(found_responses())
        request = self.request()
        outcome = ln_cover.fetch_cover(ctx, request)
        self.assertEqual(outcome.state, "held")
        target = ctx.paths.covers / f"{request.key}.jpg"
        self.assertEqual(target.read_bytes(), JPEG)
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(ctx.paths.covers.stat().st_mode), 0o700)
        row = ln_cache.cover_row(ctx.cache, request.key)
        assert row is not None
        self.assertEqual(row["state"], "held")
        self.assertEqual(row["file"], f"{request.key}.jpg")
        self.assertTrue(row["source_url"].endswith("/1200x1200bb.jpg"))

    def test_the_cover_takes_the_stores_one_pair_of_modes(self) -> None:
        ctx, _ = self.build(found_responses())
        request = self.request()
        with (
            mock.patch.object(store_config, "FOLDER_MODE", 0o750),
            mock.patch.object(store_config, "FILE_MODE", 0o640),
        ):
            ln_cover.fetch_cover(ctx, request)
        target = ctx.paths.covers / f"{request.key}.jpg"
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o640)
            self.assertEqual(stat.S_IMODE(ctx.paths.covers.stat().st_mode), 0o750)

    def test_listen_without_catalog_id_uses_its_own_names(self) -> None:
        responses = found_responses()
        del responses[lookup_url(CATALOG_ID)]
        ctx, _ = self.build(responses)
        key = ln_names.album_cover_key(ARTIST, ALBUM)
        outcome = ln_cover.fetch_cover(ctx, self.request(key, None))
        self.assertEqual(outcome.state, "held")

    def test_override_wins_without_network_or_a_cache_row(self) -> None:
        request = self.request()
        ctx, fake = self.build({}, covers={request.key: "mine.png"})
        outcome = ln_cover.fetch_cover(ctx, request)
        self.assertEqual((outcome.state, outcome.detail), ("held", "mine.png"))
        self.assertEqual(fake.calls, [])
        self.assertIsNone(ln_cache.cover_row(ctx.cache, request.key))

    def test_an_override_under_the_schema_1_album_key_still_wins(self) -> None:
        legacy = ln_names.legacy_album_cover_key(ARTIST, ALBUM)
        request = self.request(ln_names.album_cover_key(ARTIST, ALBUM), None)
        ctx, fake = self.build({}, covers={legacy: "mine.png"})
        outcome = ln_cover.fetch_cover(ctx, request)
        self.assertEqual((outcome.state, outcome.detail), ("held", "mine.png"))
        self.assertEqual(fake.calls, [])

    def test_an_override_under_the_schema_2_album_key_still_wins(self) -> None:
        artist = "I \u2764\ufe0f NY"
        old = ln_names.schema_2_album_cover_key(artist, ALBUM)
        key = ln_names.album_cover_key(artist, ALBUM)
        request = CoverRequest(key=key, artist=artist, album=ALBUM, catalog_id=None)
        ctx, fake = self.build({}, covers={old: "mine.png"})
        outcome = ln_cover.fetch_cover(ctx, request)
        self.assertEqual(fake.calls, [])
        self.assertEqual((outcome.state, outcome.detail), ("held", "mine.png"))

    def test_an_override_under_the_schema_3_album_key_still_wins(self) -> None:
        artist = "\u0396\u03c9\u0390 Lantern"
        old = ln_names.schema_3_album_cover_key(artist, ALBUM)
        key = ln_names.album_cover_key(artist, ALBUM)
        self.assertNotEqual(old, key)
        request = CoverRequest(key=key, artist=artist, album=ALBUM, catalog_id=None)
        ctx, fake = self.build({}, covers={old: "mine.png"})
        outcome = ln_cover.fetch_cover(ctx, request)
        self.assertEqual(fake.calls, [])
        self.assertEqual((outcome.state, outcome.detail), ("held", "mine.png"))

    def test_cover_image_tries_the_live_key_then_schemas_4_3_2_and_1(self) -> None:
        # A selector (schema 2 kept it), a letter casefold decomposes (schema 3 left it
        # apart) and an album of a modifier apostrophe alone (schema 4 erased it) give
        # five different keys for one album.
        artist, album = "I \u2764\ufe0f NY \u0390", "\u02bc"
        live = ln_names.album_cover_key(artist, album)
        four = ln_names.schema_4_album_cover_key(artist, album)
        three = ln_names.schema_3_album_cover_key(artist, album)
        two = ln_names.schema_2_album_cover_key(artist, album)
        one = ln_names.legacy_album_cover_key(artist, album)
        self.assertEqual(len({live, four, three, two, one}), 5)
        ladder = (
            (live, "live.png"), (four, "four.png"), (three, "three.png"),
            (two, "two.png"), (one, "one.png"),
        )  # fmt: skip
        for start in range(len(ladder)):
            covers = dict(ladder[start:])
            with self.subTest(newest=ladder[start][1]):
                self.assertEqual(
                    ln_overrides.cover_image(covers, live, artist, album),
                    ladder[start][1],
                )
        self.assertIsNone(ln_overrides.cover_image({}, live, artist, album))

    def test_an_override_leaves_an_existing_row_alone(self) -> None:
        request = self.request()
        ctx, _ = self.build({}, covers={request.key: "mine.png"})
        ln_cache.put_cover(
            ctx.cache, key=request.key, state="review", now=NOW - 5, reason="x"
        )
        ln_cover.fetch_cover(ctx, request)
        row = ln_cache.cover_row(ctx.cache, request.key)
        assert row is not None
        self.assertEqual((row["state"], row["fetched_at"]), ("review", NOW - 5))

    def test_a_search_that_could_not_be_heard_is_failed_with_a_day_retry(
        self,
    ) -> None:
        responses = found_responses()
        responses[search_url(f"{ARTIST} {ALBUM}")] = urllib.error.URLError("down")
        responses[search_url(ARTIST)] = urllib.error.URLError("down")
        ctx, _ = self.build(responses)
        outcome = ln_cover.fetch_cover(ctx, self.request())
        self.assertEqual(
            (outcome.state, outcome.detail), ("failed", ln_cover.SEARCH_FAILED)
        )
        row = ln_cache.cover_row(ctx.cache, self.request().key)
        assert row is not None
        self.assertEqual((row["state"], row["retry_at"]), ("failed", NOW + 86_400))

    def test_not_due_is_skipped(self) -> None:
        ctx, fake = self.build({})
        request = self.request()
        ln_cache.put_cover(ctx.cache, key=request.key, state="held", now=NOW)
        self.assertEqual(ln_cover.fetch_cover(ctx, request).state, "skipped")
        self.assertEqual(fake.calls, [])

    def test_non_numeric_catalog_id_is_review_without_calls(self) -> None:
        ctx, fake = self.build({})
        request = self.request("album-x", "17/../x")
        outcome = ln_cover.fetch_cover(ctx, request)
        self.assertEqual(outcome.state, "review")
        self.assertEqual(fake.calls, [])
        row = ln_cache.cover_row(ctx.cache, "album-x")
        assert row is not None
        self.assertEqual(row["reason"], "the catalog ID is not numeric")

    def test_nothing_to_look_up_is_review_without_calls(self) -> None:
        ctx, fake = self.build({})
        for index, (artist, album) in enumerate(
            ((None, ALBUM), (ARTIST, ""), ("", None))
        ):
            request = CoverRequest(f"album-{index}", artist, album, None)
            self.assertEqual(ln_cover.fetch_cover(ctx, request).state, "review")
            row = ln_cache.cover_row(ctx.cache, request.key)
            assert row is not None
            self.assertEqual(row["reason"], "no catalog ID and no artist and album")
        self.assertEqual(fake.calls, [])

    def test_unknown_catalog_id_is_review(self) -> None:
        ctx, _ = self.build({lookup_url(CATALOG_ID): results()})
        outcome = ln_cover.fetch_cover(ctx, self.request())
        self.assertEqual(outcome.state, "review")
        row = ln_cache.cover_row(ctx.cache, self.request().key)
        assert row is not None
        self.assertEqual(row["reason"], "Apple has no entry for this catalog ID")

    def test_search_miss_is_review_with_its_reason(self) -> None:
        responses = found_responses()
        responses[search_url(f"{ARTIST} {ALBUM}")] = results()
        responses[search_url(ARTIST)] = results()
        ctx, _ = self.build(responses)
        outcome = ln_cover.fetch_cover(ctx, self.request())
        self.assertEqual(outcome.state, "review")
        row = ln_cache.cover_row(ctx.cache, self.request().key)
        assert row is not None
        self.assertEqual(row["reason"], cover_art.MISS_NO_MATCH)

    def test_non_image_body_is_failed(self) -> None:
        responses = found_responses()
        responses[COVER] = b"<html>nope</html>"
        ctx, _ = self.build(responses)
        outcome = ln_cover.fetch_cover(ctx, self.request())
        self.assertEqual(outcome.state, "failed")
        self.assertIn("not an image", outcome.detail)
        self.assertFalse((ctx.paths.covers / f"{self.request().key}.jpg").exists())

    def test_http_500_is_failed_with_a_day_retry(self) -> None:
        responses = found_responses()
        error = urllib.error.HTTPError(COVER, 500, "boom", None, None)  # type: ignore[arg-type]
        self.addCleanup(error.close)
        responses[COVER] = error
        ctx, _ = self.build(responses)
        outcome = ln_cover.fetch_cover(ctx, self.request())
        self.assertEqual(outcome.state, "failed")
        row = ln_cache.cover_row(ctx.cache, self.request().key)
        assert row is not None
        self.assertEqual(row["retry_at"], NOW + 86_400)

    def test_failed_lookup_is_failed_and_retry_flag_forces_a_retry(self) -> None:
        url = lookup_url(CATALOG_ID)
        ctx, fake = self.build({url: urllib.error.URLError("down")})
        request = self.request()
        self.assertEqual(ln_cover.fetch_cover(ctx, request).state, "failed")
        self.assertEqual(ln_cover.fetch_cover(ctx, request).state, "skipped")
        ln_cover.fetch_cover(ctx, request, retry_failed=True)
        self.assertEqual(fake.calls, [url, url])

    def test_lookup_that_is_not_json_is_failed(self) -> None:
        ctx, _ = self.build({lookup_url(CATALOG_ID): b"nope"})
        self.assertEqual(ln_cover.fetch_cover(ctx, self.request()).state, "failed")

    def test_existing_covers_folder_is_reused(self) -> None:
        ctx, _ = self.build(found_responses())
        Path(ctx.paths.covers).mkdir(mode=0o700, parents=True)
        self.assertEqual(ln_cover.fetch_cover(ctx, self.request()).state, "held")

    def test_an_existing_open_covers_folder_is_made_owner_only(self) -> None:
        ctx, _ = self.build(found_responses())
        Path(ctx.paths.covers).mkdir(parents=True)
        ctx.paths.covers.chmod(0o755)
        self.assertEqual(ln_cover.fetch_cover(ctx, self.request()).state, "held")
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(ctx.paths.covers.stat().st_mode), 0o700)


def responses_with_thumb(thumb: str) -> dict[str, bytes | Exception]:
    """`found_responses`, but cover_art's pick names `thumb`; its upsized URL answers a JPEG."""
    record = {**album_record(), "artworkUrl100": thumb}
    return {
        lookup_url(CATALOG_ID): results(
            {"artistName": ARTIST, "collectionName": ALBUM}
        ),
        search_url(f"{ARTIST} {ALBUM}"): results(record),
        search_url(ARTIST): results(record),
        thumb.replace("100x100bb.jpg", "1200x1200bb.jpg"): JPEG,
    }


class CoverHostTest(CoverCase):
    """The cover is downloaded only from Apple's artwork CDN, whatever the search names."""

    def test_a_foreign_cover_host_is_review_without_a_download(self) -> None:
        for host in ("images.example.net", "evilmzstatic.com", "mzstatic.com.example"):
            with self.subTest(host=host):
                thumb = f"https://{host}/image/thumb/a/100x100bb.jpg"
                ctx, fake = self.build(responses_with_thumb(thumb))
                outcome = ln_cover.fetch_cover(ctx, self.request())
                self.assertEqual(
                    (outcome.state, outcome.detail),
                    ("review", ln_cover.FOREIGN_COVER_HOST),
                )
                self.assertFalse(any(host in url for url in fake.calls))
                row = ln_cache.cover_row(ctx.cache, self.request().key)
                assert row is not None
                self.assertEqual(row["reason"], ln_cover.FOREIGN_COVER_HOST)

    def test_the_bare_cdn_domain_and_its_subdomains_are_downloaded(self) -> None:
        for host in ("mzstatic.com", "is5-ssl.mzstatic.com"):
            with self.subTest(host=host):
                thumb = f"https://{host}/image/thumb/a/100x100bb.jpg"
                ctx, _ = self.build(responses_with_thumb(thumb))
                outcome = ln_cover.fetch_cover(ctx, self.request())
                self.assertEqual(outcome.state, "held")

    def test_a_cdn_url_that_is_not_safe_https_is_off_the_host(self) -> None:
        for url in (
            "http://is1-ssl.mzstatic.com/x.jpg",
            "https://evil.example\\@is1-ssl.mzstatic.com/x.jpg",
            "https://evil.example\\.mzstatic.com/x.jpg",
            "https://[",
        ):
            with self.subTest(url=url):
                self.assertFalse(ln_cover.on_cover_host(url))
        self.assertTrue(ln_cover.on_cover_host(COVER))


class ParseLookupFuzzTest(unittest.TestCase):
    @given(
        st.recursive(
            st.none() | st.booleans() | st.integers() | st.text(),
            lambda inner: st.lists(inner) | st.dictionaries(st.text(), inner),
            max_leaves=20,
        )
    )
    def test_fuzz_parse_lookup(self, doc: object) -> None:
        found = ln_cover.parse_lookup(doc)
        if found is not None:
            self.assertTrue(all(isinstance(name, str) for name in found))


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
