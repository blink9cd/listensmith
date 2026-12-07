"""The MusicBrainz client: artist search, release groups, the Wikidata relation, album details.

Six parsers turn a response document into typed values and never raise: an entry that is
not the documented shape is skipped, a whole document that is not is empty. A MusicBrainz
ID that is not a lower-case UUID is dropped (or refused, on the fetch side), because it is
interpolated into a URL. A candidate's name, disambiguation and aliases lose their control
and format characters (`ln_http.remote_text`), because `review` prints them to a terminal; a
name left empty by that is dropped. The fetch functions let `FetchFailed` propagate.

The album side reads one release group's lookup (its first release date, its Wikidata
relation and its releases, of which `pick_release` takes the earliest official one) and one
release's tracks (each title with its recording's MBID), whose titles lose their control and
format characters as names do, each cut to `TRACK_TITLE_MAX` and the list to `TRACKS_MAX`.

Entry point assumptions: imported only; the caller passes a (paced) `Fetcher`.
"""

from __future__ import annotations

import re
import urllib.parse
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

import ln_libs  # noqa: F401 - puts the shared libraries on sys.path
from ln_http import Fetcher, get_json, remote_text
from ln_types import Candidate, ReleaseGroup, ReleaseTrack

BASE: Final = "https://musicbrainz.org/ws/2"
SEARCH_LIMIT: Final = 10
GROUP_PAGE: Final = 100
GROUP_PAGES_MAX: Final = 3
#: How many leading characters of a release date hold the year.
_YEAR_LENGTH: Final = 4
#: The most track titles kept of one release, and the most characters of each: a release
#: is shown as a list, and a box set's thousand tracks would not be read.
TRACKS_MAX: Final = 200
TRACK_TITLE_MAX: Final = 300
#: The release status `pick_release` prefers.
OFFICIAL: Final = "Official"
#: Sorts a release with no date after every dated one.
_UNDATED: Final = "\uffff"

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


def items_of(document: object, key: str) -> list[object]:
    """The list under `key` of a dict `document`, or an empty list."""
    if not isinstance(document, dict):
        return []
    found = document.get(key)
    return found if isinstance(found, list) else []


def _alias_names(entry: dict[str, object]) -> tuple[str, ...]:
    """The string `name` of each alias object of a search entry."""
    aliases = items_of(entry, "aliases")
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
    found = (_candidate(entry) for entry in items_of(doc, "artists"))
    return [c for c in found if c is not None]


def search_artists(fetch: Fetcher, name: str) -> list[Candidate]:
    """The MusicBrainz artists matching the phrase `name`."""
    return parse_search(get_json(fetch, search_url(name)))


def _year(date: object) -> int | None:
    """The year at the head of a release date, or None."""
    head = date[:_YEAR_LENGTH] if isinstance(date, str) else ""
    return int(head) if head.isascii() and head.isdecimal() else None


def text_or_none(value: object) -> str | None:
    """`value` when it is a string, else None."""
    return value if isinstance(value, str) else None


def _group(entry: object) -> ReleaseGroup | None:
    """One release-group entry, or None when it has no title; a bad ID is no ID."""
    if not isinstance(entry, dict) or not isinstance(entry.get("title"), str):
        return None
    return ReleaseGroup(
        entry["title"],
        _year(entry.get("first-release-date")),
        checked_id(entry.get("id")),
        text_or_none(entry.get("primary-type")),
    )


def _count(document: object) -> int:
    """The reported total of release groups, 0 when absent or not a plain integer."""
    count = document.get("release-group-count") if isinstance(document, dict) else None
    if isinstance(count, bool) or not isinstance(count, int):
        return 0
    return max(count, 0)


def parse_groups(doc: object) -> tuple[list[ReleaseGroup], int]:
    """The release groups of one page and the total count the page reports."""
    found = (_group(entry) for entry in items_of(doc, "release-groups"))
    return [g for g in found if g is not None], _count(doc)


def require_mbid(mbid: str) -> None:
    """Refuse an ID that must not enter a URL."""
    if not valid_mbid(mbid):
        raise ValueError("not a MusicBrainz ID")


def release_groups(fetch: Fetcher, mbid: str) -> list[ReleaseGroup]:
    """Up to `GROUP_PAGES_MAX` pages of the artist's release groups."""
    require_mbid(mbid)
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
    for relation in items_of(doc, "relations"):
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
    require_mbid(mbid)
    return parse_wikidata_id(
        get_json(fetch, f"{BASE}/artist/{mbid}?inc=url-rels&fmt=json")
    )


@dataclass(frozen=True)
class GroupDetail:
    """What one release group's lookup says: its year, Wikidata item and chosen release."""

    year: int | None
    wikidata: str | None
    release: str | None  # the MBID of the earliest official release, else of any


def group_url(mbid: str) -> str:
    """The lookup of one release group, with its URL relations and its releases."""
    return f"{BASE}/release-group/{mbid}?inc=url-rels+releases&fmt=json"


def release_url(mbid: str) -> str:
    """The lookup of one release, with its media's tracks."""
    return f"{BASE}/release/{mbid}?inc=recordings&fmt=json"


def _release_rank(entry: object) -> tuple[bool, str, str] | None:
    """How early an official release sorts: (not official, date, MBID); None if malformed."""
    if not isinstance(entry, dict):
        return None
    mbid = text_or_none(entry.get("id"))
    if mbid is None or not valid_mbid(mbid):
        return None
    date = text_or_none(entry.get("date")) or _UNDATED
    return entry.get("status") != OFFICIAL, date, mbid


def pick_release(entries: Sequence[object]) -> str | None:
    """The MBID of the earliest official release, else the earliest of any; None for none.

    MusicBrainz dates are `YYYY`, `YYYY-MM` or `YYYY-MM-DD`, which sort as text; an
    undated release comes last, and equal dates fall to the lower MBID, so the pick is
    the same on every run.
    """
    ranks = [rank for rank in map(_release_rank, entries) if rank is not None]
    return min(ranks)[2] if ranks else None


# fuzz-target
def parse_group(doc: object) -> GroupDetail:
    """A release group's lookup as a `GroupDetail`; an odd document gives all None."""
    date = doc.get("first-release-date") if isinstance(doc, dict) else None
    return GroupDetail(
        _year(date), parse_wikidata_id(doc), pick_release(items_of(doc, "releases"))
    )


def shown_title(entry: object) -> str:
    """An entry's title as shown: remote text, cut, stripped; "" when it has none."""
    title = entry.get("title") if isinstance(entry, dict) else None
    if not isinstance(title, str):
        return ""
    return remote_text(title)[:TRACK_TITLE_MAX].strip()


def checked_id(value: object) -> str | None:
    """`value` when it is a well-formed MBID, else None."""
    text = text_or_none(value)
    return text if text is not None and valid_mbid(text) else None


def _release_track(entry: object) -> ReleaseTrack | None:
    """One track with its recording's MBID; None when it has no title."""
    title = shown_title(entry)
    if not title:
        return None
    recording = entry.get("recording") if isinstance(entry, dict) else None
    mbid = recording.get("id") if isinstance(recording, dict) else None
    return ReleaseTrack(title, checked_id(mbid))


# fuzz-target
def parse_release(doc: object) -> tuple[ReleaseTrack, ...]:
    """Every medium's tracks in order, a blank title skipped, at most `TRACKS_MAX`."""
    tracks: list[ReleaseTrack] = []
    for medium in items_of(doc, "media"):
        found = map(_release_track, items_of(medium, "tracks"))
        tracks += [t for t in found if t is not None]
    return tuple(tracks[:TRACKS_MAX])


# fuzz-target
def parse_tracks(doc: object) -> tuple[str, ...]:
    """Every medium's track titles in order, as `parse_release` reads them."""
    return tuple(track.title for track in parse_release(doc))


def group_detail(fetch: Fetcher, mbid: str) -> GroupDetail:
    """The release group `mbid`'s year, Wikidata item and chosen release."""
    require_mbid(mbid)
    return parse_group(get_json(fetch, group_url(mbid)))


def release_tracks(fetch: Fetcher, mbid: str) -> tuple[str, ...]:
    """The track titles of the release `mbid`, in order."""
    return tuple(track.title for track in release_recordings(fetch, mbid))


def release_recordings(fetch: Fetcher, mbid: str) -> tuple[ReleaseTrack, ...]:
    """The tracks of the release `mbid`, in order, each with its recording's MBID."""
    require_mbid(mbid)
    return parse_release(get_json(fetch, release_url(mbid)))
