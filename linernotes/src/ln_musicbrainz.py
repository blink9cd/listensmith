"""The MusicBrainz client: artist search, release groups and the Wikidata relation.

Three parsers turn a response document into typed values and never raise: an entry that is
not the documented shape is skipped, a whole document that is not is empty. A MusicBrainz
ID that is not a lower-case UUID is dropped (or refused, on the fetch side), because it is
interpolated into a URL. A candidate's name, disambiguation and aliases lose their control
and format characters (`ln_http.remote_text`), because `review` prints them to a terminal; a
name left empty by that is dropped. The fetch functions let `FetchFailed` propagate.

Entry point assumptions: imported only; the caller passes a (paced) `Fetcher`.
"""

from __future__ import annotations

import re
import urllib.parse
from typing import Final

import ln_libs  # noqa: F401 - puts the shared libraries on sys.path
from ln_http import Fetcher, get_json, remote_text
from ln_types import Candidate, ReleaseGroup

BASE: Final = "https://musicbrainz.org/ws/2"
SEARCH_LIMIT: Final = 10
GROUP_PAGE: Final = 100
GROUP_PAGES_MAX: Final = 3
#: How many leading characters of a release date hold the year.
_YEAR_LENGTH: Final = 4

_MBID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_WIKIDATA = re.compile(r"https://www\.wikidata\.org/wiki/(Q[1-9][0-9]{0,11})")


def valid_mbid(text: str) -> bool:
    """Whether `text` is a lower-case UUID, the only shape allowed into a URL."""
    return _MBID.fullmatch(text) is not None


def _escape_phrase(name: str) -> str:
    """`name` with backslash and double quote escaped, as a Lucene phrase needs."""
    return name.replace("\\", "\\\\").replace('"', '\\"')


def search_url(name: str) -> str:
    """The artist-search URL for the exact phrase `name`."""
    query = urllib.parse.quote(f'artist:"{_escape_phrase(name)}"')
    return f"{BASE}/artist?query={query}&fmt=json&limit={SEARCH_LIMIT}"


def _items(document: object, key: str) -> list[object]:
    """The list under `key` of a dict `document`, or an empty list."""
    if not isinstance(document, dict):
        return []
    found = document.get(key)
    return found if isinstance(found, list) else []


def _alias_names(entry: dict[str, object]) -> tuple[str, ...]:
    """The string `name` of each alias object of a search entry."""
    aliases = _items(entry, "aliases")
    return tuple(
        remote_text(a["name"])
        for a in aliases
        if isinstance(a, dict) and isinstance(a.get("name"), str)
    )


def _candidate(entry: object) -> Candidate | None:
    """One search entry as a `Candidate`, or None when it is not well formed."""
    if not isinstance(entry, dict):
        return None
    mbid, name = entry.get("id"), entry.get("name")
    if not (isinstance(mbid, str) and isinstance(name, str) and valid_mbid(mbid)):
        return None
    shown = remote_text(name)
    if not shown:
        return None
    note = entry.get("disambiguation")
    return Candidate(
        mbid,
        shown,
        remote_text(note) if isinstance(note, str) else "",
        _alias_names(entry),
    )


def parse_search(doc: object) -> list[Candidate]:
    """The well-formed artists of a search response, in answer order."""
    found = (_candidate(entry) for entry in _items(doc, "artists"))
    return [c for c in found if c is not None]


def search_artists(fetch: Fetcher, name: str) -> list[Candidate]:
    """The MusicBrainz artists matching the phrase `name`."""
    return parse_search(get_json(fetch, search_url(name)))


def _year(date: object) -> int | None:
    """The year at the head of a release date, or None."""
    head = date[:_YEAR_LENGTH] if isinstance(date, str) else ""
    return int(head) if head.isascii() and head.isdecimal() else None


def _group(entry: object) -> ReleaseGroup | None:
    """One release-group entry, or None when it has no title."""
    if not isinstance(entry, dict) or not isinstance(entry.get("title"), str):
        return None
    return ReleaseGroup(entry["title"], _year(entry.get("first-release-date")))


def _count(document: object) -> int:
    """The reported total of release groups, 0 when absent or not a plain integer."""
    count = document.get("release-group-count") if isinstance(document, dict) else None
    if isinstance(count, bool) or not isinstance(count, int):
        return 0
    return max(count, 0)


def parse_groups(doc: object) -> tuple[list[ReleaseGroup], int]:
    """The release groups of one page and the total count the page reports."""
    found = (_group(entry) for entry in _items(doc, "release-groups"))
    return [g for g in found if g is not None], _count(doc)


def _require_mbid(mbid: str) -> None:
    """Refuse an ID that must not enter a URL."""
    if not valid_mbid(mbid):
        raise ValueError("not a MusicBrainz ID")


def release_groups(fetch: Fetcher, mbid: str) -> list[ReleaseGroup]:
    """Up to `GROUP_PAGES_MAX` pages of the artist's release groups."""
    _require_mbid(mbid)
    groups: list[ReleaseGroup] = []
    for page in range(GROUP_PAGES_MAX):
        url = (
            f"{BASE}/release-group?artist={mbid}&fmt=json"
            f"&limit={GROUP_PAGE}&offset={page * GROUP_PAGE}"
        )
        found, count = parse_groups(get_json(fetch, url))
        groups += found
        if not found or page * GROUP_PAGE + len(found) >= count:
            break
    return groups


def parse_wikidata_id(doc: object) -> str | None:
    """The Wikidata entity ID of the first well-formed wikidata relation, or None."""
    for relation in _items(doc, "relations"):
        if not isinstance(relation, dict) or relation.get("type") != "wikidata":
            continue
        url = relation.get("url")
        resource = url.get("resource") if isinstance(url, dict) else None
        found = _WIKIDATA.fullmatch(resource) if isinstance(resource, str) else None
        if found:
            return found.group(1)
    return None


def wikidata_id(fetch: Fetcher, mbid: str) -> str | None:
    """The artist's Wikidata entity ID, or None when MusicBrainz links none."""
    _require_mbid(mbid)
    return parse_wikidata_id(
        get_json(fetch, f"{BASE}/artist/{mbid}?inc=url-rels&fmt=json")
    )
