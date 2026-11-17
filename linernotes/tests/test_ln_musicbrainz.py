"""Tests for ln_musicbrainz: the search URL, the three parsers and the paged fetches."""

from __future__ import annotations

import json
import unittest
import urllib.parse

import _linernotes_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import _ln_fixtures
import ln_http
import ln_musicbrainz
from _ln_fixtures import MBID_1, MBID_2, FakeFetch
from hypothesis import given
from hypothesis import strategies as st
from ln_types import Candidate, ReleaseGroup

JSON_VALUES = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(),
    lambda inner: st.lists(inner) | st.dictionaries(st.text(), inner),
    max_leaves=12,
)
WIKIDATA_URL = "https://www.wikidata.org/wiki/Q90000001"


def body(document: object) -> bytes:
    """`document` as the JSON bytes a fetch returns."""
    return json.dumps(document).encode("utf-8")


def groups_url(mbid: str, offset: int) -> str:
    """The release-group page URL for `mbid` at `offset`."""
    return (
        f"{ln_musicbrainz.BASE}/release-group?artist={mbid}&fmt=json"
        f"&limit={ln_musicbrainz.GROUP_PAGE}&offset={offset}"
    )


def page(count: int, titles: list[str]) -> bytes:
    """One release-group page claiming `count` groups in total."""
    return body(
        {
            "release-group-count": count,
            "release-groups": [
                {"title": t, "first-release-date": "2019-05-01"} for t in titles
            ],
        }
    )


class SearchUrlTest(unittest.TestCase):
    def test_escapes_quote_and_backslash_and_percent_encodes(self) -> None:
        url = ln_musicbrainz.search_url('A "B" \\ C')
        query = url.split("query=")[1].split("&")[0]
        self.assertEqual(urllib.parse.unquote(query), 'artist:"A \\"B\\" \\\\ C"')
        self.assertNotIn(" ", url)
        self.assertTrue(url.endswith("&fmt=json&limit=10"))
        self.assertTrue(url.startswith(f"{ln_musicbrainz.BASE}/artist?query="))


class ValidMbidTest(unittest.TestCase):
    def test_accepts_lower_case_uuid_only(self) -> None:
        self.assertTrue(ln_musicbrainz.valid_mbid(MBID_1))
        self.assertTrue(
            ln_musicbrainz.valid_mbid("0000000a-0000-4000-8000-00000000000b")
        )
        self.assertFalse(
            ln_musicbrainz.valid_mbid("0000000A-0000-4000-8000-00000000000B")
        )
        self.assertFalse(ln_musicbrainz.valid_mbid(MBID_1 + "\n"))
        self.assertFalse(ln_musicbrainz.valid_mbid("../x"))


class ParseSearchTest(unittest.TestCase):
    def test_keeps_fields_and_aliases(self) -> None:
        doc = {
            "artists": [
                {
                    "id": MBID_1,
                    "name": "A",
                    "disambiguation": "band",
                    "aliases": [{"name": "Alpha"}, {"name": 3}, "x"],
                }
            ]
        }
        self.assertEqual(
            ln_musicbrainz.parse_search(doc),
            [Candidate(MBID_1, "A", "band", ("Alpha",))],
        )

    def test_control_and_format_characters_are_stripped(self) -> None:
        doc = {
            "artists": [
                {
                    "id": MBID_1,
                    "name": "A\u200b\x1b[31m",
                    "disambiguation": "ba\u202end\n",
                    "aliases": [{"name": "Al\x00pha"}],
                },
                {"id": MBID_2, "name": "\u200b\x07"},
            ]
        }
        self.assertEqual(
            ln_musicbrainz.parse_search(doc),
            [Candidate(MBID_1, "A[31m", "band", ("Alpha",))],
        )

    def test_defaults_missing_optional_keys(self) -> None:
        doc = {"artists": [{"id": MBID_1, "name": "A", "aliases": "no"}]}
        self.assertEqual(ln_musicbrainz.parse_search(doc), [Candidate(MBID_1, "A", "")])

    def test_drops_bad_entries(self) -> None:
        doc = {
            "artists": [
                {"id": "nope", "name": "A"},
                {"id": MBID_1},
                {"id": MBID_2, "name": "B", "disambiguation": 4},
                "text",
            ]
        }
        self.assertEqual(ln_musicbrainz.parse_search(doc), [Candidate(MBID_2, "B", "")])

    def test_survives_odd_documents(self) -> None:
        odd: tuple[object, ...] = (None, [], {}, {"artists": None}, {"artists": {}})
        for doc in odd:
            with self.subTest(doc=doc):
                self.assertEqual(ln_musicbrainz.parse_search(doc), [])

    @given(doc=JSON_VALUES)
    def test_fuzz_parse_search(self, doc: object) -> None:
        for candidate in ln_musicbrainz.parse_search(doc):
            self.assertTrue(ln_musicbrainz.valid_mbid(candidate.mbid))


class ParseGroupsTest(unittest.TestCase):
    def test_reads_title_year_and_count(self) -> None:
        doc = {
            "release-group-count": 7,
            "release-groups": [
                {"title": "T", "first-release-date": "2019-05-01"},
                {"title": "U", "first-release-date": "x"},
                {"title": "V"},
                {"title": 3},
                5,
            ],
        }
        groups = [
            ReleaseGroup("T", 2019),
            ReleaseGroup("U", None),
            ReleaseGroup("V", None),
        ]
        self.assertEqual(ln_musicbrainz.parse_groups(doc), (groups, 7))

    def test_survives_odd_documents(self) -> None:
        odd: tuple[object, ...] = (
            None,
            [],
            {},
            {"release-groups": 4},
            {"release-group-count": True},
        )
        for doc in odd:
            with self.subTest(doc=doc):
                self.assertEqual(ln_musicbrainz.parse_groups(doc), ([], 0))

    @given(doc=JSON_VALUES)
    def test_fuzz_parse_groups(self, doc: object) -> None:
        groups, count = ln_musicbrainz.parse_groups(doc)
        self.assertGreaterEqual(count, 0)
        self.assertIsInstance(groups, list)


class ParseWikidataIdTest(unittest.TestCase):
    @staticmethod
    def doc(resource: object, kind: object = "wikidata") -> dict[str, object]:
        return {"relations": [{"type": kind, "url": {"resource": resource}}]}

    def test_reads_the_entity_id(self) -> None:
        self.assertEqual(
            ln_musicbrainz.parse_wikidata_id(self.doc(WIKIDATA_URL)), "Q90000001"
        )

    def test_refuses_traversal_scheme_and_trailing_newline(self) -> None:
        for url in (
            "https://www.wikidata.org/wiki/Q1/../x",
            "http://www.wikidata.org/wiki/Q1",
            "https://www.wikidata.org/wiki/Q1\n",
            "https://www.wikidata.org/wiki/Q0",
            "https://www.wikidata.org/wiki/Q1234567890123",
            5,
        ):
            with self.subTest(url=url):
                self.assertIsNone(ln_musicbrainz.parse_wikidata_id(self.doc(url)))

    def test_ignores_other_relation_types(self) -> None:
        self.assertIsNone(
            ln_musicbrainz.parse_wikidata_id(self.doc(WIKIDATA_URL, "other"))
        )

    def test_survives_odd_documents(self) -> None:
        odd: tuple[object, ...] = (
            None,
            [],
            {},
            {"relations": 3},
            {"relations": [1, {"type": "wikidata"}]},
            {"relations": [{"type": "wikidata", "url": 4}]},
        )
        for doc in odd:
            with self.subTest(doc=doc):
                self.assertIsNone(ln_musicbrainz.parse_wikidata_id(doc))

    @given(doc=JSON_VALUES)
    def test_fuzz_parse_wikidata_id(self, doc: object) -> None:
        found = ln_musicbrainz.parse_wikidata_id(doc)
        self.assertTrue(found is None or found.startswith("Q"))


class FetchTest(unittest.TestCase):
    def test_search_artists_fetches_the_search_url(self) -> None:
        url = ln_musicbrainz.search_url("A")
        fake = FakeFetch({url: body({"artists": [{"id": MBID_1, "name": "A"}]})})
        found = ln_musicbrainz.search_artists(_ln_fixtures.as_fetcher(fake), "A")
        self.assertEqual(found, [Candidate(MBID_1, "A", "")])

    def test_release_groups_stops_at_the_count(self) -> None:
        fake = FakeFetch({groups_url(MBID_1, 0): page(2, ["A", "B"])})
        found = ln_musicbrainz.release_groups(_ln_fixtures.as_fetcher(fake), MBID_1)
        self.assertEqual([g.title for g in found], ["A", "B"])
        self.assertEqual(len(fake.calls), 1)

    def test_release_groups_pages_and_stops_at_three_pages(self) -> None:
        pages: dict[str, bytes | Exception] = {
            groups_url(MBID_1, n * 100): page(900, [f"T{n}"]) for n in range(4)
        }
        fake = FakeFetch(pages)
        found = ln_musicbrainz.release_groups(_ln_fixtures.as_fetcher(fake), MBID_1)
        self.assertEqual(len(fake.calls), ln_musicbrainz.GROUP_PAGES_MAX)
        self.assertEqual(len(found), 3)

    def test_release_groups_stops_on_an_empty_page(self) -> None:
        fake = FakeFetch({groups_url(MBID_1, 0): page(500, [])})
        found = ln_musicbrainz.release_groups(_ln_fixtures.as_fetcher(fake), MBID_1)
        self.assertEqual(found, [])
        self.assertEqual(len(fake.calls), 1)

    def test_release_groups_refuses_a_bad_mbid(self) -> None:
        fetch = _ln_fixtures.as_fetcher(FakeFetch({}))
        with self.assertRaises(ValueError):
            ln_musicbrainz.release_groups(fetch, "../x")

    def test_wikidata_id_fetches_url_rels(self) -> None:
        url = f"{ln_musicbrainz.BASE}/artist/{MBID_1}?inc=url-rels&fmt=json"
        rel = {"type": "wikidata", "url": {"resource": WIKIDATA_URL}}
        fake = FakeFetch({url: body({"relations": [rel]})})
        found = ln_musicbrainz.wikidata_id(_ln_fixtures.as_fetcher(fake), MBID_1)
        self.assertEqual(found, "Q90000001")

    def test_wikidata_id_refuses_a_bad_mbid(self) -> None:
        fetch = _ln_fixtures.as_fetcher(FakeFetch({}))
        with self.assertRaises(ValueError):
            ln_musicbrainz.wikidata_id(fetch, "x")

    def test_a_failed_fetch_propagates(self) -> None:
        failure = ln_http.FetchFailed("down", status=None, refused=False)
        fake = FakeFetch({ln_musicbrainz.search_url("A"): failure})
        with self.assertRaises(ln_http.FetchFailed):
            ln_musicbrainz.search_artists(_ln_fixtures.as_fetcher(fake), "A")


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
