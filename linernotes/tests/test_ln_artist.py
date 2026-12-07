"""Tests for ln_artist: one artist end to end, over a fake fetch holding an invented chain."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import unittest
import urllib.error
from collections.abc import Mapping
from email.message import Message
from unittest import mock

import _ln_fixtures
import ln_artist
import ln_cache
import ln_musicbrainz
import ln_paths
import ln_wiki
import store_config
from _ln_fixtures import ALBUMS, ARTIST, MBID_1, MBID_2, MBID_3, FakeFetch
from ln_names import artist_key
from ln_types import ArtistOverride, ArtistSeed, Context, Overrides

NOW = 1_800_000_000
QID = "Q90000001"
TITLE = "The Paper Lanterns"
FILE_NAME = "Lanterns_on_stage.png"
IMAGE_URL = "https://upload.wikimedia.org/thumb/Lanterns_on_stage.png/1200px-Lanterns_on_stage.png"
SOURCE_URL = "https://commons.wikimedia.org/wiki/File:Lanterns_on_stage.png"
PNG = b"\x89PNG\r\n\x1a\n" + b"invented"
SEED = ArtistSeed(ARTIST, ALBUMS)


def js(value: object) -> bytes:
    return json.dumps(value).encode("utf-8")


def search_doc(*mbids: str) -> bytes:
    return js({"artists": [{"id": m, "name": ARTIST} for m in mbids]})


def groups_doc(*titles: str) -> bytes:
    groups = [{"title": t, "first-release-date": "2019-01-01"} for t in titles]
    return js({"release-group-count": len(groups), "release-groups": groups})


def groups_url(mbid: str) -> str:
    return (
        f"{ln_musicbrainz.BASE}/release-group?artist={mbid}&fmt=json"
        f"&limit={ln_musicbrainz.GROUP_PAGE}&offset=0"
    )


def relation_url(mbid: str) -> str:
    return f"{ln_musicbrainz.BASE}/artist/{mbid}?inc=url-rels&fmt=json"


def relation_doc(qid: str | None) -> bytes:
    if qid is None:
        return js({"relations": []})
    resource = f"https://www.wikidata.org/wiki/{qid}"
    return js({"relations": [{"type": "wikidata", "url": {"resource": resource}}]})


TITLE_DOC = js({"entities": {QID: {"sitelinks": {"enwiki": {"title": TITLE}}}}})


def page_doc(*, image: str | None = FILE_NAME, disambiguation: bool = False) -> bytes:
    page: dict[str, object] = {
        "title": TITLE,
        "extract": "An invented band.",
        "fullurl": "https://en.wikipedia.org/wiki/The_Paper_Lanterns",
    }
    if image:
        page["pageimage"] = image
    if disambiguation:
        page["pageprops"] = {"disambiguation": ""}
    return js({"query": {"pages": [page]}})


def credit_doc(*, nonfree: bool = False) -> bytes:
    meta: dict[str, object] = {
        "LicenseShortName": {"value": "CC BY 4.0"},
        "Artist": {"value": "<b>A. Photographer</b>"},
    }
    if nonfree:
        meta["NonFree"] = {"value": "true"}
    info = {"thumburl": IMAGE_URL, "descriptionurl": SOURCE_URL, "extmetadata": meta}
    return js({"query": {"pages": [{"imageinfo": [info]}]}})


def chain(
    mbid: str = MBID_1,
    *,
    search: bool = True,
    extra: Mapping[str, bytes | Exception] | None = None,
) -> dict[str, bytes | Exception]:
    """The full invented chain for `mbid`; `extra` replaces or adds answers."""
    responses: dict[str, bytes | Exception] = {
        relation_url(mbid): relation_doc(QID),
        ln_wiki.title_url(QID): TITLE_DOC,
        ln_wiki.page_url(TITLE): page_doc(),
        ln_wiki.credit_url(FILE_NAME): credit_doc(),
        IMAGE_URL: PNG,
    }
    if search:
        responses[ln_musicbrainz.search_url(ARTIST)] = search_doc(mbid)
        responses[groups_url(mbid)] = groups_doc("Harbor Lights")
    responses.update(extra or {})
    return responses


def make_ctx(
    test: unittest.TestCase,
    responses: Mapping[str, bytes | Exception],
    overrides: dict[str, ArtistOverride] | None = None,
) -> tuple[Context, FakeFetch]:
    home = _ln_fixtures.temp_home(test)
    paths = ln_paths.paths_for(home)
    conn = ln_cache.open_cache(paths.cache_db)
    test.addCleanup(conn.close)
    fake = FakeFetch(dict(responses))
    ctx = Context(
        fetch=_ln_fixtures.as_fetcher(fake),
        cache=conn,
        paths=paths,
        overrides=Overrides(artists=overrides or {}, covers={}),
        now=lambda: NOW,
    )
    return ctx, fake


class SureTest(unittest.TestCase):
    def test_sure_search_fetches_summary_and_photo(self) -> None:
        ctx, _ = make_ctx(self, chain())
        outcome = ln_artist.fetch_artist(ctx, SEED)
        self.assertEqual(outcome.state, "sure")
        row = ln_cache.artist_row(ctx.cache, artist_key(ARTIST))
        assert row is not None
        self.assertEqual(
            (row["mbid"], row["wikidata"], row["summary"]),
            (MBID_1, QID, "An invented band."),
        )
        self.assertEqual(
            row["page_url"], "https://en.wikipedia.org/wiki/The_Paper_Lanterns"
        )
        self.assertEqual(
            (row["photo_license"], row["photo_author"], row["photo_source"]),
            ("CC BY 4.0", "A. Photographer", SOURCE_URL),
        )
        self.assertEqual(row["photo_nonfree"], 0)
        name = row["photo_file"]
        self.assertEqual(name, ln_artist.photo_name(artist_key(ARTIST), IMAGE_URL))
        path = ctx.paths.photos / name
        self.assertEqual(path.read_bytes(), PNG)
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(ctx.paths.photos.stat().st_mode), 0o700)

    def test_the_photo_takes_the_stores_one_pair_of_modes(self) -> None:
        ctx, _ = make_ctx(self, chain())
        with (
            mock.patch.object(store_config, "FOLDER_MODE", 0o750),
            mock.patch.object(store_config, "FILE_MODE", 0o640),
        ):
            ln_artist.fetch_artist(ctx, SEED)
        name = ln_artist.photo_name(artist_key(ARTIST), IMAGE_URL)
        if os.name == "posix":
            self.assertEqual(
                stat.S_IMODE((ctx.paths.photos / name).stat().st_mode), 0o640
            )
            self.assertEqual(stat.S_IMODE(ctx.paths.photos.stat().st_mode), 0o750)

    def test_tagged_mbid_skips_the_search(self) -> None:
        ctx, fake = make_ctx(self, chain(search=False))
        seed = ArtistSeed(ARTIST, ALBUMS, mbid=MBID_1)
        self.assertEqual(ln_artist.fetch_artist(ctx, seed).state, "sure")
        self.assertNotIn(ln_musicbrainz.search_url(ARTIST), fake.calls)

    def test_mbid_override_wins_over_a_tagged_mbid(self) -> None:
        override = ArtistOverride(ARTIST, mbid=MBID_2)
        ctx, fake = make_ctx(
            self, chain(MBID_2, search=False), {artist_key(ARTIST): override}
        )
        seed = ArtistSeed(ARTIST, ALBUMS, mbid=MBID_3)
        self.assertEqual(ln_artist.fetch_artist(ctx, seed).state, "sure")
        self.assertIn(relation_url(MBID_2), fake.calls)
        self.assertNotIn(relation_url(MBID_3), fake.calls)

    def test_no_wikidata_relation_is_sure_without_a_summary(self) -> None:
        responses = {
            ln_musicbrainz.search_url(ARTIST): search_doc(MBID_1),
            groups_url(MBID_1): groups_doc("Night Ferry"),
            relation_url(MBID_1): relation_doc(None),
        }
        ctx, _ = make_ctx(self, responses)
        outcome = ln_artist.fetch_artist(ctx, SEED)
        self.assertEqual(outcome.state, "sure")
        row = ln_cache.artist_row(ctx.cache, artist_key(ARTIST))
        assert row is not None
        self.assertEqual(row["mbid"], MBID_1)
        self.assertIsNone(row["summary"])

    def test_a_disambiguation_page_counts_as_no_page(self) -> None:
        ctx, _ = make_ctx(
            self, chain(extra={ln_wiki.page_url(TITLE): page_doc(disambiguation=True)})
        )
        self.assertEqual(ln_artist.fetch_artist(ctx, SEED).state, "sure")
        row = ln_cache.artist_row(ctx.cache, artist_key(ARTIST))
        assert row is not None
        self.assertIsNone(row["summary"])
        self.assertEqual(row["wikidata"], QID)

    def test_a_page_without_an_image_has_no_photo(self) -> None:
        ctx, _ = make_ctx(
            self, chain(extra={ln_wiki.page_url(TITLE): page_doc(image=None)})
        )
        outcome = ln_artist.fetch_artist(ctx, SEED)
        self.assertIn("without a photo", outcome.detail)
        row = ln_cache.artist_row(ctx.cache, artist_key(ARTIST))
        assert row is not None
        self.assertEqual(row["summary"], "An invented band.")
        self.assertIsNone(row["photo_file"])

    def test_no_credit_means_no_photo(self) -> None:
        empty = js({"query": {"pages": []}})
        ctx, fake = make_ctx(self, chain(extra={ln_wiki.credit_url(FILE_NAME): empty}))
        ln_artist.fetch_artist(ctx, SEED)
        row = ln_cache.artist_row(ctx.cache, artist_key(ARTIST))
        assert row is not None
        self.assertIsNone(row["photo_file"])
        self.assertNotIn(IMAGE_URL, fake.calls)

    def test_nonfree_photo_is_kept_and_marked(self) -> None:
        ctx, _ = make_ctx(
            self, chain(extra={ln_wiki.credit_url(FILE_NAME): credit_doc(nonfree=True)})
        )
        ln_artist.fetch_artist(ctx, SEED)
        row = ln_cache.artist_row(ctx.cache, artist_key(ARTIST))
        assert row is not None
        self.assertEqual(row["photo_nonfree"], 1)
        self.assertIsNotNone(row["photo_file"])

    def test_a_body_that_is_not_an_image_leaves_no_photo(self) -> None:
        ctx, _ = make_ctx(self, chain(extra={IMAGE_URL: b"<html>nope</html>"}))
        self.assertEqual(ln_artist.fetch_artist(ctx, SEED).state, "sure")
        row = ln_cache.artist_row(ctx.cache, artist_key(ARTIST))
        assert row is not None
        self.assertIsNone(row["photo_file"])
        self.assertIsNone(row["photo_license"])
        self.assertEqual(list(ctx.paths.photos.glob("*")), [])


class PhotoFailureTest(unittest.TestCase):
    """A photo that fails after the page was found never fails the artist."""

    def assert_sure_without_a_photo(self, extra: dict[str, bytes | Exception]) -> None:
        ctx, _ = make_ctx(self, chain(extra=extra))
        outcome = ln_artist.fetch_artist(ctx, SEED)
        self.assertEqual(
            (outcome.state, outcome.detail), ("sure", "sure, summary without a photo")
        )
        row = ln_cache.artist_row(ctx.cache, artist_key(ARTIST))
        assert row is not None
        self.assertEqual((row["state"], row["summary"]), ("sure", "An invented band."))
        self.assertIsNone(row["photo_file"])
        self.assertIsNone(row["retry_at"])
        self.assertEqual(list(ctx.paths.photos.glob("*")), [])

    def test_a_failed_image_download_keeps_the_summary(self) -> None:
        self.assert_sure_without_a_photo({IMAGE_URL: urllib.error.URLError("down")})

    def test_a_failed_credit_lookup_keeps_the_summary(self) -> None:
        url = ln_wiki.credit_url(FILE_NAME)
        self.assert_sure_without_a_photo({url: urllib.error.URLError("down")})


class OverrideDueTest(unittest.TestCase):
    """A row the listener's identity ruling disagrees with is due again."""

    def held(self, ctx: Context, state: str, mbid: str | None) -> None:
        ln_cache.put_artist(
            ctx.cache, key=artist_key(ARTIST), name=ARTIST, state=state, now=NOW,
            mbid=mbid,
        )  # fmt: skip

    def test_an_mbid_override_unlike_the_row_fetches_again(self) -> None:
        override = ArtistOverride(ARTIST, mbid=MBID_2)
        ctx, fake = make_ctx(
            self, chain(MBID_2, search=False), {artist_key(ARTIST): override}
        )
        self.held(ctx, "sure", MBID_1)
        self.assertEqual(ln_artist.fetch_artist(ctx, SEED).state, "sure")
        self.assertIn(relation_url(MBID_2), fake.calls)
        row = ln_cache.artist_row(ctx.cache, artist_key(ARTIST))
        assert row is not None
        self.assertEqual(row["mbid"], MBID_2)

    def test_an_mbid_override_over_a_review_row_fetches_again(self) -> None:
        override = ArtistOverride(ARTIST, mbid=MBID_2)
        ctx, _ = make_ctx(
            self, chain(MBID_2, search=False), {artist_key(ARTIST): override}
        )
        self.held(ctx, "review", None)
        self.assertEqual(ln_artist.fetch_artist(ctx, SEED).state, "sure")

    def test_an_mbid_override_matching_the_row_is_skipped(self) -> None:
        override = ArtistOverride(ARTIST, mbid=MBID_1)
        ctx, fake = make_ctx(self, {}, {artist_key(ARTIST): override})
        self.held(ctx, "sure", MBID_1)
        self.assertEqual(ln_artist.fetch_artist(ctx, SEED).state, "skipped")
        self.assertEqual(fake.calls, [])

    def test_a_failed_override_fetch_waits_for_its_retry_time(self) -> None:
        override = ArtistOverride(ARTIST, mbid=MBID_2)
        ctx, fake = make_ctx(self, {}, {artist_key(ARTIST): override})
        ln_cache.mark_artist_failed(
            ctx.cache, key=artist_key(ARTIST), name=ARTIST, reason="x", now=NOW
        )
        self.assertEqual(ln_artist.fetch_artist(ctx, SEED).state, "skipped")
        self.assertEqual(fake.calls, [])

    def test_a_no_match_override_over_a_sure_row_settles_it(self) -> None:
        override = ArtistOverride(ARTIST, no_match=True)
        ctx, fake = make_ctx(self, {}, {artist_key(ARTIST): override})
        self.held(ctx, "sure", MBID_1)
        self.assertEqual(ln_artist.fetch_artist(ctx, SEED).state, "no_match")
        row = ln_cache.artist_row(ctx.cache, artist_key(ARTIST))
        assert row is not None
        self.assertEqual((row["state"], row["mbid"]), ("no_match", None))
        self.assertEqual(fake.calls, [])

    def test_a_no_match_override_already_settled_is_skipped(self) -> None:
        override = ArtistOverride(ARTIST, no_match=True)
        ctx, _ = make_ctx(self, {}, {artist_key(ARTIST): override})
        self.held(ctx, "no_match", None)
        self.assertEqual(ln_artist.fetch_artist(ctx, SEED).state, "skipped")


class PhotoNameTest(unittest.TestCase):
    def test_extension_comes_from_the_url_path(self) -> None:
        digest = hashlib.sha256(b"k").hexdigest()[:16]
        cases = {
            "https://h/a.JPG": "jpg",
            "https://h/a.jpeg": "jpg",
            "https://h/a.png?x=1": "png",
            "https://h/a.webp": "webp",
            "https://h/a.gif": "jpg",
            "https://h/a": "jpg",
        }
        for url, ext in cases.items():
            with self.subTest(url=url):
                self.assertEqual(ln_artist.photo_name("k", url), f"{digest}.{ext}")


class ReviewTest(unittest.TestCase):
    def test_two_candidates_go_to_review_with_both_kept(self) -> None:
        responses = {
            ln_musicbrainz.search_url(ARTIST): search_doc(MBID_1, MBID_2),
            groups_url(MBID_1): groups_doc("Harbor Lights"),
            groups_url(MBID_2): groups_doc("Night Ferry"),
        }
        ctx, fake = make_ctx(self, responses)
        outcome = ln_artist.fetch_artist(ctx, SEED)
        self.assertEqual(outcome.state, "review")
        self.assertEqual(outcome.detail, "2 candidates, 2 matched an album")
        key = artist_key(ARTIST)
        row = ln_cache.artist_row(ctx.cache, key)
        assert row is not None
        self.assertEqual(row["state"], "review")
        self.assertEqual(row["reason"], outcome.detail)
        found = ctx.cache.execute(
            "SELECT mbid FROM candidates WHERE artist_key=? ORDER BY mbid", (key,)
        ).fetchall()
        self.assertEqual([r["mbid"] for r in found], [MBID_1, MBID_2])
        self.assertNotIn(relation_url(MBID_1), fake.calls)


class OverrideAndDueTest(unittest.TestCase):
    def test_no_match_override_makes_no_calls(self) -> None:
        override = ArtistOverride(ARTIST, no_match=True)
        ctx, fake = make_ctx(self, {}, {artist_key(ARTIST): override})
        self.assertEqual(ln_artist.fetch_artist(ctx, SEED).state, "no_match")
        self.assertEqual(fake.calls, [])
        row = ln_cache.artist_row(ctx.cache, artist_key(ARTIST))
        assert row is not None
        self.assertEqual(row["state"], "no_match")

    def test_a_held_artist_is_skipped(self) -> None:
        ctx, fake = make_ctx(self, chain())
        ln_artist.fetch_artist(ctx, SEED)
        calls = len(fake.calls)
        self.assertEqual(ln_artist.fetch_artist(ctx, SEED).state, "skipped")
        self.assertEqual(len(fake.calls), calls)

    def test_invalid_override_mbid_fails_naming_the_source(self) -> None:
        override = ArtistOverride(ARTIST, mbid="../../etc")
        ctx, fake = make_ctx(self, {}, {artist_key(ARTIST): override})
        outcome = ln_artist.fetch_artist(ctx, SEED)
        self.assertEqual(outcome.state, "failed")
        self.assertEqual(outcome.detail, "the override's MusicBrainz ID is not valid")
        self.assertEqual(fake.calls, [])

    def test_invalid_tagged_mbid_fails_naming_the_source(self) -> None:
        ctx, _ = make_ctx(self, {})
        outcome = ln_artist.fetch_artist(ctx, ArtistSeed(ARTIST, ALBUMS, mbid="nope"))
        self.assertEqual(outcome.detail, "the tagged MusicBrainz ID is not valid")


class FailureTest(unittest.TestCase):
    def test_a_403_from_musicbrainz_is_failed_naming_l4(self) -> None:
        url = ln_musicbrainz.search_url(ARTIST)
        error = urllib.error.HTTPError(url, 403, "forbidden", Message(), None)
        ctx, _ = make_ctx(self, {url: error})
        outcome = ln_artist.fetch_artist(ctx, SEED)
        self.assertEqual(outcome.state, "failed")
        self.assertIn("contact in the User-Agent", outcome.detail)
        row = ln_cache.artist_row(ctx.cache, artist_key(ARTIST))
        assert row is not None
        self.assertEqual((row["state"], row["attempts"]), ("failed", 1))
        self.assertEqual(row["reason"], outcome.detail)

    def test_a_failed_artist_is_retried_only_when_forced(self) -> None:
        url = ln_musicbrainz.search_url(ARTIST)
        error = urllib.error.URLError("down")
        ctx, _ = make_ctx(self, {url: error})
        ln_artist.fetch_artist(ctx, SEED)
        self.assertEqual(ln_artist.fetch_artist(ctx, SEED).state, "skipped")
        self.assertEqual(
            ln_artist.fetch_artist(ctx, SEED, retry_failed=True).state, "failed"
        )

    def test_an_unexpected_exception_propagates(self) -> None:
        url = ln_musicbrainz.search_url(ARTIST)
        ctx, _ = make_ctx(self, {url: RuntimeError("bug")})
        with self.assertRaises(RuntimeError):
            ln_artist.fetch_artist(ctx, SEED)
