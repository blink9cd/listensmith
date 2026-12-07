"""Tests for ln_album: one album's notes end to end, over a fake fetch holding an invented chain."""

from __future__ import annotations

import json
import sqlite3
import unittest
import urllib.error
from email.message import Message

import _ln_fixtures
import ln_album
import ln_album_cache
import ln_cache
import ln_musicbrainz
import ln_paths
import ln_wiki
from _ln_fixtures import ARTIST, MBID_1, MBID_2, MBID_3, MBID_4, FakeFetch
from ln_names import artist_key
from ln_types import (
    AlbumRequest,
    ArtistOverride,
    Context,
    Outcome,
    Overrides,
    ReleaseGroup,
)

NOW = 1_800_000_000
ALBUM = "Harbor Lights"
#: The artist's MBID, the release group's, and its release's.
ARTIST_MBID, GROUP_MBID, RELEASE_MBID = MBID_1, MBID_2, MBID_3
QID = "Q90000002"
TITLE = "Harbor Lights (album)"
PAGE_URL = "https://en.wikipedia.org/wiki/Harbor_Lights_(album)"
REQUEST = ln_album.album_request(ARTIST, ALBUM)


def js(value: object) -> bytes:
    return json.dumps(value).encode("utf-8")


def group(title: str, mbid: str | None, kind: str = "Album") -> dict[str, object]:
    return {
        "id": mbid,
        "title": title,
        "primary-type": kind,
        "first-release-date": "2019",
    }


def groups_url(mbid: str = ARTIST_MBID) -> str:
    return (
        f"{ln_musicbrainz.BASE}/release-group?artist={mbid}&fmt=json"
        f"&limit={ln_musicbrainz.GROUP_PAGE}&offset=0"
    )


def groups_doc(*groups: dict[str, object]) -> bytes:
    return js({"release-group-count": len(groups), "release-groups": list(groups)})


def detail_doc(*, qid: str | None = QID, release: str | None = RELEASE_MBID) -> bytes:
    relations = []
    if qid is not None:
        resource = f"https://www.wikidata.org/wiki/{qid}"
        relations = [{"type": "wikidata", "url": {"resource": resource}}]
    releases = (
        []
        if release is None
        else [{"id": release, "status": "Official", "date": "2018"}]
    )
    return js(
        {
            "first-release-date": "2018-04-02",
            "relations": relations,
            "releases": releases,
        }
    )


TRACKS_DOC = js(
    {"media": [{"tracks": [{"title": "Low Water"}, {"title": "Lamplight"}]}]}
)
TITLE_DOC = js({"entities": {QID: {"sitelinks": {"enwiki": {"title": TITLE}}}}})


def page_doc(*, disambiguation: bool = False) -> bytes:
    page: dict[str, object] = {
        "title": TITLE,
        "extract": "An invented album.",
        "fullurl": PAGE_URL,
    }
    if disambiguation:
        page["pageprops"] = {"disambiguation": ""}
    return js({"query": {"pages": [page]}})


def full_chain() -> dict[str, bytes | Exception]:
    """Every answer a sure album with tracks and a summary needs."""
    return {
        groups_url(): groups_doc(group(ALBUM, GROUP_MBID)),
        ln_musicbrainz.group_url(GROUP_MBID): detail_doc(),
        ln_musicbrainz.release_url(RELEASE_MBID): TRACKS_DOC,
        ln_wiki.title_url(QID): TITLE_DOC,
        ln_wiki.page_url(TITLE): page_doc(),
    }


class AlbumCase(unittest.TestCase):
    def setUp(self) -> None:
        home = _ln_fixtures.temp_home(self)
        self.paths = ln_paths.paths_for(home)
        self.cache = ln_cache.open_cache(self.paths.cache_db)
        self.addCleanup(self.cache.close)
        self.fake = FakeFetch({})
        self.overrides = Overrides(artists={}, covers={})
        self.groups: dict[str, list[ReleaseGroup]] = {}
        self.clock = NOW

    def ctx(self) -> Context:
        return Context(
            fetch=_ln_fixtures.as_fetcher(self.fake),
            cache=self.cache,
            paths=self.paths,
            overrides=self.overrides,
            now=lambda: self.clock,
        )

    def artist(self, state: str = "sure", mbid: str | None = ARTIST_MBID) -> None:
        ln_cache.put_artist(
            self.cache, key=artist_key(ARTIST), name=ARTIST, state=state, now=NOW,
            mbid=mbid,
        )  # fmt: skip

    def fetch(self, request: AlbumRequest = REQUEST, **options: bool) -> Outcome:
        return ln_album.fetch_album(self.ctx(), request, groups=self.groups, **options)

    def row(self, request: AlbumRequest = REQUEST) -> sqlite3.Row:
        row = ln_album_cache.album_row(self.cache, request.key)
        assert row is not None
        return row


class ArtistGateTest(AlbumCase):
    def test_an_unheld_artist_skips_without_a_fetch_or_a_row(self) -> None:
        outcome = self.fetch()
        self.assertEqual(outcome.state, "skipped")
        self.assertEqual(outcome.label, f"{ARTIST} / {ALBUM}")
        self.assertEqual(self.fake.calls, [])
        self.assertIsNone(ln_album_cache.album_row(self.cache, REQUEST.key))

    def test_an_artist_in_review_or_without_a_valid_mbid_skips(self) -> None:
        for state, mbid in (("review", None), ("sure", None), ("sure", "BAD")):
            with self.subTest(state=state, mbid=mbid):
                self.artist(state, mbid)
                self.assertEqual(self.fetch().state, "skipped")
        self.assertEqual(self.fake.calls, [])

    def test_a_no_match_ruling_skips_even_a_sure_artist(self) -> None:
        self.artist()
        rule = ArtistOverride(ARTIST, no_match=True)
        self.overrides = Overrides(artists={artist_key(ARTIST): rule}, covers={})
        self.assertEqual(self.fetch().state, "skipped")

    def test_an_mbid_ruling_is_the_artist_used(self) -> None:
        rule = ArtistOverride(ARTIST, mbid=MBID_4)
        self.overrides = Overrides(artists={artist_key(ARTIST): rule}, covers={})
        self.fake.responses[groups_url(MBID_4)] = groups_doc()
        self.assertEqual(self.fetch().state, "no_match")
        self.assertEqual(self.row()["artist_mbid"], MBID_4)


class SureAlbumTest(AlbumCase):
    def test_the_whole_chain_is_held(self) -> None:
        self.artist()
        self.fake.responses.update(full_chain())
        outcome = self.fetch()
        self.assertEqual(
            (outcome.state, outcome.detail), ("sure", "sure, 2 tracks and a summary")
        )
        row = self.row()
        self.assertEqual(
            (row["mbid"], row["artist_mbid"], row["year"], row["summary"]),
            (GROUP_MBID, ARTIST_MBID, 2018, "An invented album."),
        )
        self.assertEqual(row["page_url"], PAGE_URL)
        self.assertEqual(row["wikidata"], QID)
        self.assertEqual(
            ln_album_cache.tracks_of(row["tracks"]), ("Low Water", "Lamplight")
        )

    def test_no_wikidata_link_and_no_release_hold_the_year_alone(self) -> None:
        self.artist()
        self.fake.responses[groups_url()] = groups_doc(group(ALBUM, GROUP_MBID))
        self.fake.responses[ln_musicbrainz.group_url(GROUP_MBID)] = detail_doc(
            qid=None, release=None
        )
        outcome = self.fetch()
        self.assertEqual(outcome.detail, "sure, 0 tracks and no Wikipedia summary")
        row = self.row()
        self.assertEqual(
            (row["year"], row["summary"], row["tracks"]), (2018, None, "[]")
        )

    def test_a_group_with_no_date_takes_the_browse_year(self) -> None:
        self.artist()
        self.fake.responses[groups_url()] = groups_doc(group(ALBUM, GROUP_MBID))
        self.fake.responses[ln_musicbrainz.group_url(GROUP_MBID)] = js({})
        self.fetch()
        self.assertEqual(self.row()["year"], 2019)

    def test_a_wikidata_item_with_no_english_page_or_a_disambiguation_has_no_summary(
        self,
    ) -> None:
        self.artist()
        chain = full_chain()
        for title_doc, page in (
            (js({}), None),
            (TITLE_DOC, page_doc(disambiguation=True)),
        ):
            with self.subTest(page=page is not None):
                self.fake.responses.update(chain)
                self.fake.responses[ln_wiki.title_url(QID)] = title_doc
                if page is not None:
                    self.fake.responses[ln_wiki.page_url(TITLE)] = page
                ln_album_cache.clear_album(self.cache, REQUEST.key)
                self.assertEqual(
                    self.fetch().detail, "sure, 2 tracks and no Wikipedia summary"
                )
                self.assertIsNone(self.row()["page_url"])

    def test_one_track_reads_in_the_singular(self) -> None:
        self.artist()
        self.fake.responses.update(full_chain())
        self.fake.responses[ln_musicbrainz.release_url(RELEASE_MBID)] = js(
            {"media": [{"tracks": [{"title": "Only"}]}]}
        )
        self.assertEqual(self.fetch().detail, "sure, 1 track and a summary")


class PickGroupTest(AlbumCase):
    def judge(self, *groups: dict[str, object]) -> Outcome:
        self.artist()
        self.fake.responses[groups_url()] = groups_doc(*groups)
        return self.fetch()

    def test_two_matching_groups_go_to_review_with_no_more_fetches(self) -> None:
        outcome = self.judge(group(ALBUM, GROUP_MBID), group(ALBUM, MBID_4))
        self.assertEqual(
            (outcome.state, outcome.detail), ("review", "2 release groups match")
        )
        self.assertEqual(self.fake.calls, [groups_url()])
        self.assertEqual(self.row()["state"], "review")

    def test_an_album_beats_a_single_of_the_same_name(self) -> None:
        self.fake.responses.update(full_chain())
        outcome = self.judge(group(ALBUM, GROUP_MBID), group(ALBUM, MBID_4, "Single"))
        self.assertEqual(outcome.state, "sure")
        self.assertEqual(self.row()["mbid"], GROUP_MBID)

    def test_the_exact_title_beats_an_edition(self) -> None:
        self.fake.responses.update(full_chain())
        edition = group(f"{ALBUM} (Deluxe Edition)", MBID_4)
        outcome = self.judge(edition, group(ALBUM, GROUP_MBID))
        self.assertEqual(outcome.state, "sure")
        self.assertEqual(self.row()["mbid"], GROUP_MBID)

    def test_no_matching_group_is_no_match(self) -> None:
        outcome = self.judge(group("Night Ferry", GROUP_MBID), group(ALBUM, None))
        self.assertEqual(outcome.state, "no_match")
        self.assertEqual(self.row()["reason"], outcome.detail)

    def test_a_sibling_work_is_not_a_match(self) -> None:
        self.artist()
        teal = groups_doc(group("Harbor Lights (Teal)", GROUP_MBID))
        self.fake.responses[groups_url()] = teal
        request = ln_album.album_request(ARTIST, "Harbor Lights (Gold)")
        self.assertEqual(self.fetch(request).state, "no_match")


class FailureTest(AlbumCase):
    def fail_groups(self) -> None:
        error = urllib.error.HTTPError(groups_url(), 503, "x", Message(), None)
        self.fake.responses[groups_url()] = error

    def test_a_failed_request_is_held_with_a_retry_time(self) -> None:
        self.artist()
        self.fail_groups()
        outcome = self.fetch()
        self.assertEqual(outcome.state, "failed")
        self.assertIn("HTTP 503", outcome.detail)
        row = self.row()
        self.assertEqual((row["state"], row["attempts"]), ("failed", 1))
        self.assertEqual(row["retry_at"], ln_cache.retry_at(NOW, 1))

    def test_a_failure_waits_for_its_retry_time_unless_forced(self) -> None:
        self.artist()
        self.fail_groups()
        self.fetch()
        self.assertEqual(self.fetch().state, "skipped")
        self.fake.responses[groups_url()] = groups_doc()
        self.assertEqual(self.fetch(retry_failed=True).state, "no_match")

    def test_a_due_failure_whose_artist_has_no_identity_is_rearmed(self) -> None:
        self.artist()
        self.fail_groups()
        self.fetch()
        ln_cache.clear_artist(self.cache, artist_key(ARTIST))
        self.clock = ln_cache.retry_at(NOW, 1)
        calls = len(self.fake.calls)
        outcome = self.fetch()
        self.assertEqual(
            (outcome.state, outcome.detail), ("skipped", ln_album.NOT_IDENTIFIED)
        )
        row = self.row()
        self.assertEqual(
            (row["state"], row["reason"], row["attempts"], row["retry_at"]),
            ("failed", ln_album.NOT_IDENTIFIED, 2, ln_cache.retry_at(self.clock, 2)),
        )
        self.assertEqual(ln_album_cache.due_failures(self.cache, self.clock), [])
        self.assertEqual(len(self.fake.calls), calls)

    def test_a_failure_not_yet_due_keeps_its_clock_without_an_identity(self) -> None:
        self.artist()
        self.fail_groups()
        self.fetch()
        ln_cache.clear_artist(self.cache, artist_key(ARTIST))
        self.assertEqual(self.fetch().detail, ln_album.NOT_IDENTIFIED)
        self.assertEqual(self.row()["attempts"], 1)

    def test_a_failed_track_list_fails_the_album(self) -> None:
        self.artist()
        self.fake.responses.update(full_chain())
        url = ln_musicbrainz.release_url(RELEASE_MBID)
        self.fake.responses[url] = urllib.error.URLError("down")
        self.assertEqual(self.fetch().state, "failed")


class HeldTest(AlbumCase):
    def test_a_held_album_is_skipped_with_no_fetch(self) -> None:
        self.artist()
        self.fake.responses[groups_url()] = groups_doc()
        self.fetch()
        calls = len(self.fake.calls)
        self.assertEqual(self.fetch().state, "skipped")
        self.assertEqual(len(self.fake.calls), calls)

    def test_a_held_album_of_another_artist_mbid_is_fetched_again(self) -> None:
        self.artist()
        self.fake.responses[groups_url()] = groups_doc()
        self.fetch()
        self.artist(mbid=MBID_4)
        self.fake.responses[groups_url(MBID_4)] = groups_doc()
        self.assertEqual(self.fetch().state, "no_match")
        self.assertEqual(self.row()["artist_mbid"], MBID_4)

    def test_a_failed_album_of_another_artist_mbid_keeps_its_clock(self) -> None:
        self.artist()
        self.fake.responses[groups_url()] = urllib.error.URLError("down")
        self.fetch()
        self.artist(mbid=MBID_4)
        self.assertEqual(self.fetch().state, "skipped")

    def test_one_artist_s_groups_are_fetched_once_per_run(self) -> None:
        self.artist()
        self.fake.responses[groups_url()] = groups_doc()
        self.fetch()
        self.fetch(ln_album.album_request(ARTIST, "Night Ferry"))
        self.assertEqual(self.fake.calls, [groups_url()])


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
