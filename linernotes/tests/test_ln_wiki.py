"""Tests for ln_wiki: the Wikidata title, the Wikipedia page, and the image credit."""

from __future__ import annotations

import json
import unittest
import urllib.error

import _linernotes_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import _ln_fixtures
import ln_http
import ln_types
import ln_wiki
from hypothesis import given
from hypothesis import strategies as st

QID = "Q90000001"
TITLE = "The Paper Lanterns"
FILE_NAME = "Lanterns_on_stage.jpg"

JSON_LEAVES = st.one_of(
    st.none(), st.booleans(), st.integers(), st.floats(allow_nan=False), st.text()
)
JSON_VALUES = st.recursive(
    JSON_LEAVES,
    lambda inner: st.one_of(
        st.lists(inner, max_size=4),
        st.dictionaries(st.text(max_size=8), inner, max_size=4),
    ),
    max_leaves=20,
)


#: URL-shaped text with the delimiters that make urlsplit raise (a bad IPv6 bracket).
URL_LIKE = st.builds(
    lambda scheme, rest: scheme + rest,
    st.sampled_from(["https://", "http://", ""]),
    st.text(alphabet="[]:/?#@.aw\uff03\uff0f\u2100", max_size=20),
)


def _page(**fields: object) -> dict[str, object]:
    page: dict[str, object] = {
        "title": TITLE,
        "extract": "An invented band from an invented harbor.",
        "fullurl": "https://en.wikipedia.org/wiki/The_Paper_Lanterns",
        "pageimage": FILE_NAME,
    }
    page.update(fields)
    return page


def _pages_doc(*pages: dict[str, object]) -> dict[str, object]:
    return {"query": {"pages": list(pages)}}


def _imageinfo(**info: object) -> dict[str, object]:
    base = "https://upload.wikimedia.org/wikipedia/commons"
    imageinfo: dict[str, object] = {
        "url": f"{base}/a/ab/{FILE_NAME}",
        "thumburl": f"{base}/thumb/a/ab/{FILE_NAME}/1200px-{FILE_NAME}",
        "descriptionurl": f"https://commons.wikimedia.org/wiki/File:{FILE_NAME}",
        "extmetadata": {
            "LicenseShortName": {"value": "CC BY-SA 4.0"},
            "Artist": {"value": '<a href="//commons.example/u">Ada &amp; Bo</a>'},
            "NonFree": {"value": "false"},
        },
    }
    imageinfo.update(info)
    return imageinfo


def _credit_doc(**info: object) -> dict[str, object]:
    page: dict[str, object] = {
        "title": f"File:{FILE_NAME}",
        "imageinfo": [_imageinfo(**info)],
    }
    return _pages_doc(page)


def _fetcher(url: str, body: object) -> ln_http.Fetcher:
    return _ln_fixtures.as_fetcher(
        _ln_fixtures.FakeFetch({url: json.dumps(body).encode()})
    )


class ParseTitleTest(unittest.TestCase):
    def test_finds_the_enwiki_title(self) -> None:
        doc = {"entities": {QID: {"sitelinks": {"enwiki": {"title": TITLE}}}}}
        self.assertEqual(ln_wiki.parse_title(doc, QID), TITLE)

    def test_a_missing_entity_has_no_title(self) -> None:
        doc = {"entities": {QID: {"missing": ""}}}
        self.assertIsNone(ln_wiki.parse_title(doc, QID))

    def test_an_entity_without_enwiki_has_no_title(self) -> None:
        doc: dict[str, object] = {"entities": {QID: {"sitelinks": {}}}}
        self.assertIsNone(ln_wiki.parse_title(doc, QID))

    def test_a_blank_title_is_none(self) -> None:
        doc = {"entities": {QID: {"sitelinks": {"enwiki": {"title": "  "}}}}}
        self.assertIsNone(ln_wiki.parse_title(doc, QID))

    def test_a_title_over_its_cap_is_no_title(self) -> None:
        def doc(title: str) -> dict[str, object]:
            return {"entities": {QID: {"sitelinks": {"enwiki": {"title": title}}}}}

        longest = "t" * ln_wiki.TITLE_MAX
        self.assertEqual(ln_wiki.parse_title(doc(longest), QID), longest)
        self.assertIsNone(ln_wiki.parse_title(doc(longest + "t"), QID))

    def test_a_non_object_document_is_none(self) -> None:
        self.assertIsNone(ln_wiki.parse_title([], QID))
        self.assertIsNone(ln_wiki.parse_title({"entities": []}, QID))


class EnwikiTitleTest(unittest.TestCase):
    def test_asks_wikidata_with_the_documented_query(self) -> None:
        url = ln_wiki.title_url(QID)
        self.assertTrue(url.startswith(ln_wiki.WIKIDATA_API + "?"))
        for part in (
            "action=wbgetentities",
            f"ids={QID}",
            "props=sitelinks",
            "sitefilter=enwiki",
        ):
            self.assertIn(part, url)
        doc = {"entities": {QID: {"sitelinks": {"enwiki": {"title": TITLE}}}}}
        self.assertEqual(ln_wiki.enwiki_title(_fetcher(url, doc), QID), TITLE)

    def test_a_failed_fetch_propagates(self) -> None:
        url = ln_wiki.title_url(QID)
        fake = _ln_fixtures.FakeFetch({url: urllib.error.URLError("down")})
        with self.assertRaises(ln_http.FetchFailed):
            ln_wiki.enwiki_title(_ln_fixtures.as_fetcher(fake), QID)


class ParsePageTest(unittest.TestCase):
    def test_a_page_with_an_image(self) -> None:
        info = ln_wiki.parse_page(_pages_doc(_page()))
        self.assertEqual(
            info,
            ln_types.PageInfo(
                title=TITLE,
                extract="An invented band from an invented harbor.",
                page_url="https://en.wikipedia.org/wiki/The_Paper_Lanterns",
                image_file=FILE_NAME,
                disambiguation=False,
            ),
        )

    def test_the_extract_loses_control_and_format_characters_but_keeps_paragraphs(
        self,
    ) -> None:
        page = _page(extract="One\u200b\x1b[2J para.\nTwo\u202e para.\r")
        info = ln_wiki.parse_page(_pages_doc(page))
        assert info is not None
        self.assertEqual(info.extract, "One[2J para.\nTwo para.")

    def test_an_extract_of_only_unshown_characters_is_no_page(self) -> None:
        self.assertIsNone(ln_wiki.parse_page(_pages_doc(_page(extract="\u200b\x07"))))

    def test_a_page_without_an_image(self) -> None:
        page = _page()
        del page["pageimage"]
        info = ln_wiki.parse_page(_pages_doc(page))
        assert info is not None
        self.assertIsNone(info.image_file)

    def test_a_disambiguation_page_is_flagged(self) -> None:
        info = ln_wiki.parse_page(_pages_doc(_page(pageprops={"disambiguation": ""})))
        assert info is not None
        self.assertTrue(info.disambiguation)

    def test_a_missing_page_is_none(self) -> None:
        doc = _pages_doc({"title": TITLE, "missing": True})
        self.assertIsNone(ln_wiki.parse_page(doc))

    def test_no_extract_is_none(self) -> None:
        self.assertIsNone(ln_wiki.parse_page(_pages_doc(_page(extract=""))))
        page = _page()
        del page["extract"]
        self.assertIsNone(ln_wiki.parse_page(_pages_doc(page)))

    def test_the_extract_is_capped(self) -> None:
        info = ln_wiki.parse_page(_pages_doc(_page(extract="x" * 9000)))
        assert info is not None
        self.assertEqual(len(info.extract), ln_wiki.SUMMARY_MAX)

    def test_a_foreign_or_absent_page_url_is_rebuilt_on_wikipedia(self) -> None:
        for url in ("https://elsewhere.example/wiki/X", None):
            with self.subTest(url=url):
                info = ln_wiki.parse_page(_pages_doc(_page(fullurl=url)))
                assert info is not None
                self.assertEqual(
                    info.page_url,
                    "https://en.wikipedia.org/wiki/The%20Paper%20Lanterns",
                )

    def test_malformed_documents_are_none(self) -> None:
        docs: list[object] = [
            [],
            {},
            {"query": []},
            {"query": {"pages": []}},
            {"query": {"pages": ["x"]}},
        ]
        for doc in docs:
            with self.subTest(doc=doc):
                self.assertIsNone(ln_wiki.parse_page(doc))

    def test_a_non_string_image_or_title_is_tolerated(self) -> None:
        info = ln_wiki.parse_page(_pages_doc(_page(pageimage=5)))
        assert info is not None
        self.assertIsNone(info.image_file)
        self.assertIsNone(ln_wiki.parse_page(_pages_doc(_page(title=5))))


class PageInfoTest(unittest.TestCase):
    def test_the_query_asks_for_non_free_images_too(self) -> None:
        url = ln_wiki.page_url(TITLE)
        self.assertTrue(url.startswith(ln_wiki.WIKIPEDIA_API + "?"))
        for part in ("pilicense=any", "redirects=1", "exintro=1", "explaintext=1"):
            self.assertIn(part, url)

    def test_a_redirect_is_followed_by_the_api_and_read_as_the_target(self) -> None:
        doc: dict[str, object] = {
            "query": {
                "redirects": [{"from": "Lanterns", "to": TITLE}],
                "pages": [_page()],
            }
        }
        fetch = _fetcher(ln_wiki.page_url("Lanterns"), doc)
        info = ln_wiki.page_info(fetch, "Lanterns")
        assert info is not None
        self.assertEqual(info.title, TITLE)


class ParseCreditTest(unittest.TestCase):
    def test_a_free_file(self) -> None:
        credit = ln_wiki.parse_credit(_credit_doc())
        assert credit is not None
        self.assertEqual(credit.license, "CC BY-SA 4.0")
        self.assertFalse(credit.nonfree)
        self.assertEqual(credit.author, "Ada & Bo")
        self.assertTrue(credit.image_url.endswith(f"1200px-{FILE_NAME}"))
        self.assertEqual(
            credit.source_url, f"https://commons.wikimedia.org/wiki/File:{FILE_NAME}"
        )

    def test_the_author_and_license_lose_control_and_format_characters(self) -> None:
        doc = _credit_doc(
            extmetadata={
                "LicenseShortName": {"value": "CC\u200b BY\x1b[0m"},
                "Artist": {"value": "<b>Ada\u202e\x07 Bo</b>"},
            }
        )
        credit = ln_wiki.parse_credit(doc)
        assert credit is not None
        self.assertEqual((credit.license, credit.author), ("CC BY[0m", "Ada Bo"))

    def test_nonfree_lead_image_is_kept_and_marked(self) -> None:
        doc = _credit_doc(
            extmetadata={"NonFree": {"value": "true"}, "Artist": {"value": "Cy"}}
        )
        credit = ln_wiki.parse_credit(doc)
        assert credit is not None
        self.assertTrue(credit.nonfree)
        self.assertEqual(credit.license, "non-free")

    def test_a_missing_license_on_a_free_file_is_unknown(self) -> None:
        credit = ln_wiki.parse_credit(_credit_doc(extmetadata={}))
        assert credit is not None
        self.assertEqual(credit.license, "unknown")
        self.assertEqual(credit.author, "")

    def test_the_original_url_is_used_without_a_thumbnail(self) -> None:
        info = _imageinfo()
        del info["thumburl"]
        doc = _pages_doc({"imageinfo": [info]})
        credit = ln_wiki.parse_credit(doc)
        assert credit is not None
        self.assertEqual(credit.image_url, info["url"])

    def test_the_license_name_is_capped(self) -> None:
        doc = _credit_doc(extmetadata={"LicenseShortName": {"value": "L" * 900}})
        credit = ln_wiki.parse_credit(doc)
        assert credit is not None
        self.assertEqual(credit.license, "L" * ln_wiki.LICENSE_MAX)

    def test_the_author_is_capped(self) -> None:
        doc = _credit_doc(extmetadata={"Artist": {"value": "a" * 900}})
        credit = ln_wiki.parse_credit(doc)
        assert credit is not None
        self.assertEqual(len(credit.author), ln_wiki.AUTHOR_MAX)

    def test_a_foreign_host_is_refused(self) -> None:
        bad = "https://images.example.net/x.jpg"
        for field in ("thumburl", "descriptionurl"):
            with self.subTest(field=field):
                self.assertIsNone(ln_wiki.parse_credit(_credit_doc(**{field: bad})))

    def test_a_non_https_or_non_string_url_is_refused(self) -> None:
        plain = "http://upload.wikimedia.org/x.jpg"
        self.assertIsNone(ln_wiki.parse_credit(_credit_doc(thumburl=plain)))
        self.assertIsNone(ln_wiki.parse_credit(_credit_doc(thumburl=7)))

    def test_an_unparseable_url_is_refused_not_raised(self) -> None:
        self.assertIsNone(ln_wiki.parse_credit(_credit_doc(descriptionurl="https://[")))

    def test_an_unparseable_page_url_is_rebuilt(self) -> None:
        info = ln_wiki.parse_page(_pages_doc(_page(fullurl="https://[")))
        assert info is not None
        self.assertTrue(info.page_url.startswith("https://en.wikipedia.org/wiki/"))

    def test_a_lookalike_host_is_refused(self) -> None:
        lookalike = "https://evilwikimedia.org/x.jpg"
        self.assertIsNone(ln_wiki.parse_credit(_credit_doc(thumburl=lookalike)))

    def test_a_userinfo_url_is_refused(self) -> None:
        # urlsplit reads the host after the "@", a browser the one before the backslash.
        smuggled = "https://evil.example\\@commons.wikimedia.org/"
        for field in ("thumburl", "descriptionurl"):
            with self.subTest(field=field):
                doc = _credit_doc(**{field: smuggled})
                self.assertIsNone(ln_wiki.parse_credit(doc))

    def test_a_userinfo_page_url_is_rebuilt(self) -> None:
        smuggled = "https://evil.example\\@en.wikipedia.org/wiki/X"
        info = ln_wiki.parse_page(_pages_doc(_page(fullurl=smuggled)))
        assert info is not None
        self.assertEqual(
            info.page_url, "https://en.wikipedia.org/wiki/The%20Paper%20Lanterns"
        )

    def test_a_backslash_host_is_refused(self) -> None:
        # urlsplit reads a host ending in the Wikipedia domain; a browser stops at the
        # backslash and reads the host before it.
        smuggled = "https://evil.example\\.wikipedia.org/wiki/X"
        for field in ("thumburl", "descriptionurl"):
            with self.subTest(field=field):
                doc = _credit_doc(**{field: smuggled})
                self.assertIsNone(ln_wiki.parse_credit(doc))

    def test_a_backslash_page_url_is_rebuilt(self) -> None:
        smuggled = "https://evil.example\\.wikipedia.org/wiki/X"
        info = ln_wiki.parse_page(_pages_doc(_page(fullurl=smuggled)))
        assert info is not None
        self.assertEqual(
            info.page_url, "https://en.wikipedia.org/wiki/The%20Paper%20Lanterns"
        )

    def test_a_plain_page_url_is_kept(self) -> None:
        good = "https://en.wikipedia.org/wiki/The_Paper_Lanterns"
        info = ln_wiki.parse_page(_pages_doc(_page(fullurl=good)))
        assert info is not None
        self.assertEqual(info.page_url, good)

    def test_a_plain_wikimedia_url_still_passes(self) -> None:
        good = "https://commons.wikimedia.org/wiki/File:X.jpg"
        credit = ln_wiki.parse_credit(_credit_doc(descriptionurl=good))
        assert credit is not None
        self.assertEqual(credit.source_url, good)

    def test_malformed_documents_are_none(self) -> None:
        docs: list[object] = [
            [],
            {},
            {"query": {"pages": [{"imageinfo": []}]}},
            {"query": {"pages": [{"imageinfo": ["x"]}]}},
            {"query": {"pages": [{}]}},
        ]
        for doc in docs:
            with self.subTest(doc=doc):
                self.assertIsNone(ln_wiki.parse_credit(doc))

    def test_non_object_metadata_fields_are_tolerated(self) -> None:
        doc = _credit_doc(
            extmetadata={"Artist": "bare", "LicenseShortName": {"value": 3}}
        )
        credit = ln_wiki.parse_credit(doc)
        assert credit is not None
        self.assertEqual((credit.license, credit.author), ("unknown", ""))
        self.assertIsNotNone(ln_wiki.parse_credit(_credit_doc(extmetadata=[])))

    def test_image_credit_fetches_the_file_page(self) -> None:
        url = ln_wiki.credit_url(FILE_NAME)
        for part in ("prop=imageinfo", "iiurlwidth=1200", f"File%3A{FILE_NAME}"):
            self.assertIn(part, url)
        credit = ln_wiki.image_credit(_fetcher(url, _credit_doc()), FILE_NAME)
        assert credit is not None
        self.assertEqual(credit.license, "CC BY-SA 4.0")


class PlainTextTest(unittest.TestCase):
    def test_drops_tags_decodes_entities_and_collapses_space(self) -> None:
        self.assertEqual(
            ln_wiki.plain_text("<b>Tom &amp;\n  Jerry</b>  <i>x</i>", 100),
            "Tom & Jerry x",
        )

    def test_drops_control_and_format_characters(self) -> None:
        self.assertEqual(
            ln_wiki.plain_text("<i>Ada\u200b</i>\x1b[1m &#x202e;Bo", 100), "Ada[1m Bo"
        )

    def test_caps_the_output(self) -> None:
        self.assertEqual(ln_wiki.plain_text("abcdef", 3), "abc")
        self.assertEqual(ln_wiki.plain_text("abc", -1), "")


class FuzzTest(unittest.TestCase):
    @given(doc=JSON_VALUES, qid=st.text(max_size=12))
    def test_fuzz_parse_title(self, doc: object, qid: str) -> None:
        result = ln_wiki.parse_title(doc, qid)
        self.assertTrue(result is None or len(result) <= ln_wiki.TITLE_MAX)

    @given(doc=JSON_VALUES, url=URL_LIKE)
    def test_fuzz_parse_page(self, doc: object, url: str) -> None:
        ln_wiki.parse_page(doc)
        info = ln_wiki.parse_page(_pages_doc(_page(fullurl=url)))
        if info is not None:
            self.assertLessEqual(len(info.extract), ln_wiki.SUMMARY_MAX)

    @given(doc=JSON_VALUES, url=URL_LIKE)
    def test_fuzz_parse_credit(self, doc: object, url: str) -> None:
        ln_wiki.parse_credit(doc)
        credit = ln_wiki.parse_credit(_credit_doc(descriptionurl=url, thumburl=url))
        if credit is not None:
            self.assertLessEqual(len(credit.author), ln_wiki.AUTHOR_MAX)
            self.assertLessEqual(len(credit.license), ln_wiki.LICENSE_MAX)
            self.assertTrue(credit.image_url.startswith("https://"))

    @given(html=st.text(), limit=st.integers(min_value=-5, max_value=200))
    def test_fuzz_plain_text(self, html: str, limit: int) -> None:
        self.assertLessEqual(len(ln_wiki.plain_text(html, limit)), max(limit, 0))


if __name__ == "__main__":  # pragma: no cover - direct entry point
    unittest.main()
