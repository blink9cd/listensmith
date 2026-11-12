"""The Wikidata and Wikipedia client: the enwiki title, the page summary, the image credit.

Three lookups, each a pure parser over the decoded JSON plus a thin fetch around it. The
parsers take `object`, never raise, and answer `None` for anything malformed, because the
documents come from the network. Under ruling L5 a non-free lead image is kept and marked,
so the page query sends `pilicense=any` (without it PageImages returns free images only).
Only a QID, a page title and a file name ever leave the Mac. The extract, the author and the
license lose their control and format characters (`ln_http.remote_text`) before they are
stored; the extract keeps its newlines, which separate its paragraphs.

Entry point assumptions: imported only; the caller passes a `Fetcher` from `ln_http`, and a
failed request surfaces as `ln_http.FetchFailed`.
"""

from __future__ import annotations

import urllib.parse
from html.parser import HTMLParser
from typing import Final

import ln_http
from ln_http import Fetcher
from ln_types import Credit, PageInfo

WIKIDATA_API: Final = "https://www.wikidata.org/w/api.php"
WIKIPEDIA_API: Final = "https://en.wikipedia.org/w/api.php"
PHOTO_WIDTH: Final = 1200
SUMMARY_MAX: Final = 4000  # characters kept of the intro extract
AUTHOR_MAX: Final = 500
#: The longest license short name kept, cut as `AUTHOR_MAX` cuts the author. Real ones
#: ("CC BY-SA 4.0", "Public domain") are a few dozen characters at most.
LICENSE_MAX: Final = 100
#: The longest enwiki title accepted. MediaWiki itself caps a title at 255 bytes, so no
#: real title is longer in characters; a longer one is no title (no page), not a cut one,
#: because a cut title names another page.
TITLE_MAX: Final = 255
_WIKI_PAGE_BASE: Final = "https://en.wikipedia.org/wiki/"
_ALLOWED_HOST_SUFFIXES: Final = (".wikimedia.org", ".wikipedia.org")
# The bare domains are allowed on purpose, beside the dotted suffix check.
_ALLOWED_HOSTS: Final = frozenset({"wikimedia.org", "wikipedia.org"})


def _query(base: str, params: dict[str, str | int]) -> str:
    return f"{base}?{urllib.parse.urlencode(params)}"


def title_url(qid: str) -> str:
    """The Wikidata request for `qid`'s enwiki sitelink."""
    return _query(
        WIKIDATA_API,
        {
            "action": "wbgetentities",
            "ids": qid,
            "props": "sitelinks",
            "sitefilter": "enwiki",
            "format": "json",
        },
    )


def page_url(title: str) -> str:
    """The Wikipedia request for `title`'s intro, lead image and disambiguation flag."""
    return _query(
        WIKIPEDIA_API,
        {
            "action": "query",
            "format": "json",
            "formatversion": 2,
            "redirects": 1,
            "prop": "extracts|pageimages|info|pageprops",
            "exintro": 1,
            "explaintext": 1,
            "piprop": "name",
            "pilicense": "any",
            "inprop": "url",
            "ppprop": "disambiguation",
            "titles": title,
        },
    )


def credit_url(file_name: str) -> str:
    """The Wikipedia request for the license metadata of `File:<file_name>`."""
    return _query(
        WIKIPEDIA_API,
        {
            "action": "query",
            "format": "json",
            "formatversion": 2,
            "prop": "imageinfo",
            "iiprop": "url|extmetadata",
            "iiurlwidth": PHOTO_WIDTH,
            "titles": f"File:{file_name}",
        },
    )


def _as_dict(value: object) -> dict[str, object]:
    """`value` if it is a JSON object, else an empty one."""
    return value if isinstance(value, dict) else {}


def _first_page(doc: object) -> dict[str, object] | None:
    """The first entry of `query.pages` (formatversion 2), or None."""
    pages = _as_dict(_as_dict(doc).get("query")).get("pages")
    if isinstance(pages, list) and pages and isinstance(pages[0], dict):
        return pages[0]
    return None


class _TextCollector(HTMLParser):
    """Gathers the text nodes of an HTML fragment; tags are dropped, entities decoded."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def plain_text(html: str, limit: int) -> str:
    """`html` as plain text: tags dropped, entities decoded, whitespace collapsed, capped."""
    collector = _TextCollector()
    collector.feed(html)
    collector.close()
    text = ln_http.remote_text("".join(collector.parts))
    return " ".join(text.split())[: max(limit, 0)].strip()


def _wikipedia_https(url: object) -> bool:
    """Whether `url` is an https URL on a wikimedia.org or wikipedia.org host.

    The host comes from `ln_http.https_host`, which refuses userinfo, a backslash and
    any host that is not a plain DNS name: on each of those, `urlsplit` and a browser
    read different hosts, so the suffix test alone would put a foreign link on the page.
    """
    host = ln_http.https_host(url)
    if host is None:
        return False
    return host in _ALLOWED_HOSTS or host.endswith(_ALLOWED_HOST_SUFFIXES)


def parse_title(doc: object, qid: str) -> str | None:
    """The enwiki title in a `wbgetentities` answer for `qid`, or None."""
    entity = _as_dict(_as_dict(_as_dict(doc).get("entities")).get(qid))
    title = _as_dict(_as_dict(entity.get("sitelinks")).get("enwiki")).get("title")
    if not isinstance(title, str):
        return None
    title = title.strip()
    return title if title and len(title) <= TITLE_MAX else None


def enwiki_title(fetch: Fetcher, qid: str) -> str | None:
    """The English Wikipedia title Wikidata holds for `qid`, or None."""
    return parse_title(ln_http.get_json(fetch, title_url(qid)), qid)


def parse_page(doc: object) -> PageInfo | None:
    """A `PageInfo` from a page query answer; None for a missing page or no extract."""
    page = _first_page(doc)
    if page is None or page.get("missing"):
        return None
    title, raw = page.get("title"), page.get("extract")
    extract = (
        ln_http.remote_text(raw, keep_newlines=True) if isinstance(raw, str) else ""
    )
    if not isinstance(title, str) or not extract.strip():
        return None
    image = page.get("pageimage")
    url = page.get("fullurl")
    if not _wikipedia_https(url):
        url = _WIKI_PAGE_BASE + urllib.parse.quote(title)
    return PageInfo(
        title=title,
        extract=extract.strip()[:SUMMARY_MAX],
        page_url=str(url),
        image_file=image if isinstance(image, str) and image else None,
        disambiguation="disambiguation" in _as_dict(page.get("pageprops")),
    )


def page_info(fetch: Fetcher, title: str) -> PageInfo | None:
    """What English Wikipedia says about `title`, redirects followed, or None."""
    return parse_page(ln_http.get_json(fetch, page_url(title)))


def _meta_value(metadata: dict[str, object], key: str) -> str:
    """The string `extmetadata[key].value`, or "" when absent or not a string."""
    value = _as_dict(metadata.get(key)).get("value")
    return ln_http.remote_text(value) if isinstance(value, str) else ""


def parse_credit(doc: object) -> Credit | None:
    """A `Credit` from an imageinfo answer; None unless both URLs are on a Wikimedia host."""
    page = _first_page(doc)
    imageinfo = page.get("imageinfo") if page else None
    if (
        not isinstance(imageinfo, list)
        or not imageinfo
        or not isinstance(imageinfo[0], dict)
    ):
        return None
    info = imageinfo[0]
    image_url = info.get("thumburl") or info.get("url")
    source_url = info.get("descriptionurl")
    if not (_wikipedia_https(image_url) and _wikipedia_https(source_url)):
        return None
    metadata = _as_dict(info.get("extmetadata"))
    nonfree = _meta_value(metadata, "NonFree") == "true"
    license_name = _meta_value(metadata, "LicenseShortName")[:LICENSE_MAX]
    return Credit(
        license=license_name or ("non-free" if nonfree else "unknown"),
        author=plain_text(_meta_value(metadata, "Artist"), AUTHOR_MAX),
        source_url=str(source_url),
        nonfree=nonfree,
        image_url=str(image_url),
    )


def image_credit(fetch: Fetcher, file_name: str) -> Credit | None:
    """The license and attribution of `File:<file_name>`, or None."""
    return parse_credit(ln_http.get_json(fetch, credit_url(file_name)))
