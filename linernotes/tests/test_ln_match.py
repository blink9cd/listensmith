"""Tests for ln_match: the album match through cover_art, and the identity decision."""

from __future__ import annotations

import json
import time
import unittest

import _ln_fixtures
import ln_match
import ln_musicbrainz
from _ln_fixtures import ALBUMS, ARTIST, MBID_1, MBID_2, FakeFetch
from ln_http import FetchFailed
from ln_types import ArtistSeed, Candidate, MatchResult, ReleaseGroup

SEED = ArtistSeed(ARTIST, ALBUMS)
#: A network-chosen name far past the bound, and the time judging it may take: unbounded,
#: the qualifier strip took seconds on one.
_HUGE_NAME = 10_000
_HUGE_NAME_BUDGET_S = 0.5


def search_doc(*artists: dict[str, object]) -> bytes:
    """A search response holding `artists`."""
    return json.dumps({"artists": list(artists)}).encode("utf-8")


def groups_doc(*titles: str) -> bytes:
    """A one-page release-group response."""
    groups = [{"title": t, "first-release-date": "2019-01-01"} for t in titles]
    return json.dumps(
        {"release-group-count": len(groups), "release-groups": groups}
    ).encode("utf-8")


def groups_url(mbid: str) -> str:
    """The first release-group page URL for `mbid`."""
    return (
        f"{ln_musicbrainz.BASE}/release-group?artist={mbid}&fmt=json"
        f"&limit={ln_musicbrainz.GROUP_PAGE}&offset=0"
    )


def run(responses: dict[str, bytes | Exception]) -> MatchResult:
    """`decide` over a fake fetch built from `responses`."""
    fake = FakeFetch(responses)
    return ln_match.decide(SEED, _ln_fixtures.as_fetcher(fake))


class AlbumMatchesTest(unittest.TestCase):
    def test_returns_the_owners_matched_titles_sorted(self) -> None:
        cand = Candidate(MBID_1, ARTIST, "")
        groups = [
            ReleaseGroup("Night Ferry", 2020),
            ReleaseGroup("Harbor Lights", None),
        ]
        self.assertEqual(
            ln_match.album_matches(SEED, cand, groups), ("Harbor Lights", "Night Ferry")
        )

    def test_qualifier_veto_comes_from_cover_art(self) -> None:
        seed = ArtistSeed(ARTIST, frozenset({"Harbor Lights (Gold)"}))
        cand = Candidate(MBID_1, ARTIST, "")
        groups = [ReleaseGroup("Harbor Lights (Teal)", 2019)]
        self.assertEqual(ln_match.album_matches(seed, cand, groups), ())


class DecideTest(unittest.TestCase):
    def test_one_candidate_with_a_matching_album_is_sure(self) -> None:
        result = run(
            {
                ln_musicbrainz.search_url(ARTIST): search_doc(
                    {"id": MBID_1, "name": ARTIST}
                ),
                groups_url(MBID_1): groups_doc("Harbor Lights"),
            }
        )
        self.assertEqual(result.state, "sure")
        self.assertEqual(result.mbid, MBID_1)
        self.assertEqual(result.verdicts[0].matched_albums, ("Harbor Lights",))

    def test_two_matching_candidates_are_review_with_both_verdicts(self) -> None:
        result = run(
            {
                ln_musicbrainz.search_url(ARTIST): search_doc(
                    {"id": MBID_1, "name": ARTIST}, {"id": MBID_2, "name": ARTIST}
                ),
                groups_url(MBID_1): groups_doc("Harbor Lights"),
                groups_url(MBID_2): groups_doc("Night Ferry"),
            }
        )
        self.assertEqual(result.state, "review")
        self.assertIsNone(result.mbid)
        self.assertEqual(len(result.verdicts), 2)

    def test_a_name_match_without_an_album_is_review(self) -> None:
        result = run(
            {
                ln_musicbrainz.search_url(ARTIST): search_doc(
                    {"id": MBID_1, "name": ARTIST}
                ),
                groups_url(MBID_1): groups_doc("Unrelated"),
            }
        )
        self.assertEqual((result.state, result.mbid), ("review", None))
        self.assertEqual(result.verdicts[0].matched_albums, ())

    def test_no_candidate_is_review_with_no_verdicts(self) -> None:
        result = run({ln_musicbrainz.search_url(ARTIST): search_doc()})
        self.assertEqual(
            (result.state, result.mbid, result.verdicts), ("review", None, ())
        )

    def test_a_different_name_is_not_considered(self) -> None:
        result = run(
            {
                ln_musicbrainz.search_url(ARTIST): search_doc(
                    {"id": MBID_1, "name": "Other"}
                )
            }
        )
        self.assertEqual(result.verdicts, ())

    def test_an_alias_match_counts(self) -> None:
        result = run(
            {
                ln_musicbrainz.search_url(ARTIST): search_doc(
                    {"id": MBID_1, "name": "Lanterns", "aliases": [{"name": ARTIST}]}
                ),
                groups_url(MBID_1): groups_doc("Night Ferry"),
            }
        )
        self.assertEqual(result.state, "sure")

    def test_a_different_non_latin_name_is_not_considered(self) -> None:
        # Invented names in two scripts; an ASCII-only normalize read both as "".
        seed = ArtistSeed("\u6728\u66fd\u6c34", ALBUMS)
        fake = FakeFetch(
            {
                ln_musicbrainz.search_url(seed.name): search_doc(
                    {"id": MBID_1, "name": "\u0422\u0438\u0448\u044c"}
                ),
                groups_url(MBID_1): groups_doc("Night Ferry"),
            }
        )
        result = ln_match.decide(seed, _ln_fixtures.as_fetcher(fake))
        self.assertEqual(result.verdicts, ())

    def test_the_same_non_latin_name_is_considered(self) -> None:
        seed = ArtistSeed("\u6728\u66fd\u6c34", ALBUMS)
        fake = FakeFetch(
            {
                ln_musicbrainz.search_url(seed.name): search_doc(
                    {"id": MBID_1, "name": seed.name}
                ),
                groups_url(MBID_1): groups_doc("Night Ferry"),
            }
        )
        result = ln_match.decide(seed, _ln_fixtures.as_fetcher(fake))
        self.assertEqual(result.state, "sure")

    def test_an_ampersand_still_meets_and(self) -> None:
        seed = ArtistSeed("Paper & Lanterns", ALBUMS)
        cand = Candidate(MBID_1, "Paper and Lanterns", "")
        self.assertTrue(ln_match._names_seed(seed, cand))  # noqa: SLF001 - the rule itself

    def test_two_emoji_only_names_do_not_meet(self) -> None:
        # Both keyed as the variation selector alone before keys deleted it.
        seed = ArtistSeed("\u2764\ufe0f", ALBUMS)
        star = Candidate(MBID_1, "\u2b50\ufe0f", "")
        heart = Candidate(MBID_1, "\u2764", "")
        self.assertFalse(ln_match._names_seed(seed, star))  # noqa: SLF001 - the rule itself
        self.assertTrue(ln_match._names_seed(seed, heart))  # noqa: SLF001 - as above

    def test_a_huge_candidate_name_is_judged_in_time(self) -> None:
        cand = Candidate(MBID_1, "(" * _HUGE_NAME, "", ("[" * _HUGE_NAME,))
        started = time.perf_counter()
        self.assertFalse(ln_match._names_seed(SEED, cand))  # noqa: SLF001 - the rule itself
        self.assertLess(time.perf_counter() - started, _HUGE_NAME_BUDGET_S)

    def test_a_failed_fetch_propagates(self) -> None:
        failure = FetchFailed("down", status=None, refused=False)
        with self.assertRaises(FetchFailed):
            run({ln_musicbrainz.search_url(ARTIST): failure})


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
