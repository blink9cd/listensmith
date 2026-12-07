"""Tests for ln_musicbrainz's album side: a group's ID and type, its lookup and a release's tracks."""

from __future__ import annotations

import json
import unittest

import _linernotes_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import _ln_fixtures
import _ln_mb_docs
import ln_musicbrainz
from _ln_fixtures import MBID_1, MBID_2, MBID_3, FakeFetch
from hypothesis import given
from ln_types import ReleaseGroup

WIKIDATA_URL = "https://www.wikidata.org/wiki/Q90000002"


def body(document: object) -> bytes:
    """`document` as the JSON bytes a fetch returns."""
    return json.dumps(document).encode("utf-8")


def release(mbid: object, status: object = "Official", date: object = "2019") -> dict:
    """One release entry of a release-group lookup."""
    return {"id": mbid, "status": status, "date": date}


class GroupIdentityTest(unittest.TestCase):
    def test_a_group_keeps_its_valid_id_and_primary_type(self) -> None:
        doc = {
            "release-group-count": 2,
            "release-groups": [
                {"title": "T", "id": MBID_1, "primary-type": "Album"},
                {"title": "U", "id": "NOT-AN-ID", "primary-type": 7},
            ],
        }
        groups, _ = ln_musicbrainz.parse_groups(doc)
        self.assertEqual(
            groups,
            [
                ReleaseGroup("T", None, MBID_1, "Album"),
                ReleaseGroup("U", None, None, None),
            ],
        )


class GroupUrlTest(unittest.TestCase):
    def test_the_lookup_and_release_urls(self) -> None:
        self.assertEqual(
            ln_musicbrainz.group_url(MBID_1),
            f"{ln_musicbrainz.BASE}/release-group/{MBID_1}"
            "?inc=url-rels+releases&fmt=json",
        )
        self.assertEqual(
            ln_musicbrainz.release_url(MBID_2),
            f"{ln_musicbrainz.BASE}/release/{MBID_2}?inc=recordings&fmt=json",
        )

    def test_a_bad_id_never_enters_a_url(self) -> None:
        fetch = _ln_fixtures.as_fetcher(FakeFetch({}))
        for call in (ln_musicbrainz.group_detail, ln_musicbrainz.release_tracks):
            with self.subTest(call=call.__name__):
                with self.assertRaises(ValueError):
                    call(fetch, "x/../y")


class ParseGroupTest(unittest.TestCase):
    def test_reads_the_year_the_wikidata_link_and_a_release(self) -> None:
        doc = {
            "first-release-date": "2018-04-02",
            "relations": [{"type": "wikidata", "url": {"resource": WIKIDATA_URL}}],
            "releases": [release(MBID_1)],
        }
        self.assertEqual(
            ln_musicbrainz.parse_group(doc),
            ln_musicbrainz.GroupDetail(2018, "Q90000002", MBID_1),
        )

    def test_survives_odd_documents(self) -> None:
        odd: tuple[object, ...] = (None, [], {}, {"releases": 3, "relations": None})
        for doc in odd:
            with self.subTest(doc=doc):
                self.assertEqual(
                    ln_musicbrainz.parse_group(doc),
                    ln_musicbrainz.GroupDetail(None, None, None),
                )

    @given(doc=_ln_mb_docs.mb_docs(_ln_mb_docs.GROUP_KEYS, depth=3))
    def test_fuzz_parse_group(self, doc: object) -> None:
        detail = ln_musicbrainz.parse_group(doc)
        if detail.release is not None:
            self.assertTrue(ln_musicbrainz.valid_mbid(detail.release))


class PickReleaseTest(unittest.TestCase):
    def test_the_earliest_official_release_wins(self) -> None:
        entries = [
            release(MBID_1, date="2020-01-01"),
            release(MBID_2, status="Bootleg", date="2001"),
            release(MBID_3, date="2019-06"),
        ]
        self.assertEqual(ln_musicbrainz.pick_release(entries), MBID_3)

    def test_with_no_official_release_the_earliest_of_any_wins(self) -> None:
        entries = [
            release(MBID_1, status="Promotion", date="2020"),
            release(MBID_2, status=None, date="2010"),
        ]
        self.assertEqual(ln_musicbrainz.pick_release(entries), MBID_2)

    def test_an_undated_release_comes_after_a_dated_one(self) -> None:
        entries = [release(MBID_1, date=None), release(MBID_2, date="2030")]
        self.assertEqual(ln_musicbrainz.pick_release(entries), MBID_2)

    def test_equal_dates_fall_to_the_lower_id(self) -> None:
        entries = [release(MBID_2), release(MBID_1)]
        self.assertEqual(ln_musicbrainz.pick_release(entries), MBID_1)

    def test_malformed_entries_are_skipped_and_none_is_none(self) -> None:
        entries: list[object] = [3, {"status": "Official"}, release("NOT-AN-ID")]
        self.assertIsNone(ln_musicbrainz.pick_release(entries))
        self.assertIsNone(ln_musicbrainz.pick_release([]))


class ParseTracksTest(unittest.TestCase):
    def test_reads_every_medium_in_order(self) -> None:
        doc = {
            "media": [
                {"tracks": [{"title": "One"}, {"title": "Two\u202e"}]},
                {"tracks": [{"title": "  "}, {"title": 4}, 5, {"title": "Three"}]},
                "odd",
            ]
        }
        self.assertEqual(ln_musicbrainz.parse_tracks(doc), ("One", "Two", "Three"))

    def test_a_long_title_is_cut_and_the_list_is_capped(self) -> None:
        long_title = "x" * (ln_musicbrainz.TRACK_TITLE_MAX + 5)
        many = [{"title": f"T{n}"} for n in range(ln_musicbrainz.TRACKS_MAX + 3)]
        doc: dict[str, object] = {"media": [{"tracks": [{"title": long_title}, *many]}]}
        titles = ln_musicbrainz.parse_tracks(doc)
        self.assertEqual(len(titles), ln_musicbrainz.TRACKS_MAX)
        self.assertEqual(len(titles[0]), ln_musicbrainz.TRACK_TITLE_MAX)

    def test_survives_odd_documents(self) -> None:
        odd: tuple[object, ...] = (
            None,
            [],
            {},
            {"media": {}},
            {"media": [{"tracks": 3}]},
        )
        for doc in odd:
            with self.subTest(doc=doc):
                self.assertEqual(ln_musicbrainz.parse_tracks(doc), ())

    @given(doc=_ln_mb_docs.mb_docs(_ln_mb_docs.RELEASE_KEYS, depth=4))
    def test_fuzz_parse_tracks(self, doc: object) -> None:
        titles = ln_musicbrainz.parse_tracks(doc)
        self.assertLessEqual(len(titles), ln_musicbrainz.TRACKS_MAX)
        for title in titles:
            self.assertTrue(title)
            self.assertLessEqual(len(title), ln_musicbrainz.TRACK_TITLE_MAX)


class AlbumFetchTest(unittest.TestCase):
    def test_group_detail_and_release_tracks_fetch_their_urls(self) -> None:
        fake = FakeFetch(
            {
                ln_musicbrainz.group_url(MBID_1): body(
                    {"first-release-date": "2017", "releases": [release(MBID_2)]}
                ),
                ln_musicbrainz.release_url(MBID_2): body(
                    {"media": [{"tracks": [{"title": "Only"}]}]}
                ),
            }
        )
        fetch = _ln_fixtures.as_fetcher(fake)
        detail = ln_musicbrainz.group_detail(fetch, MBID_1)
        self.assertEqual(detail, ln_musicbrainz.GroupDetail(2017, None, MBID_2))
        self.assertEqual(ln_musicbrainz.release_tracks(fetch, MBID_2), ("Only",))


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
