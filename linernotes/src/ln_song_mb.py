"""The MusicBrainz client's song side: a recording search, a recording's credits, its work.

Three lookups for song notes, each a parser that never raises plus a
thin fetch around it, in `ln_musicbrainz`'s manner:

- the artist's recordings whose title is the song's (a Lucene phrase plus the artist's
  MBID, so the song's title is what leaves the Mac), each hit a `ReleaseTrack`;
- one recording's artist credits (the names credited beside the main artist are
  `featuring`), its `producer` relationships, its `performance` work and its Wikidata link;
- one work's `writer`, `composer` and `lyricist` relationships (together `writers`) and its
  Wikidata link.

Every name loses its control and format characters (`ln_http.remote_text`), is cut to
`CREDIT_NAME_MAX`, and appears once, in MusicBrainz's order, at most `CREDITS_MAX` in a
list. Every MBID is checked before it enters a URL, the searched title is cut to the name
cap, and a value of the wrong JSON shape is read as absent.

Entry point assumptions: imported only; the caller passes a (paced) `Fetcher`, and a failed
request surfaces as `ln_http.FetchFailed`.
"""

from __future__ import annotations

import urllib.parse
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Final

import ln_libs  # noqa: F401 - puts the shared libraries on sys.path
from ln_http import Fetcher, get_json, remote_text
from ln_names import NAME_MAX_CHARS
from ln_musicbrainz import (
    BASE,
    checked_id,
    items_of,
    parse_wikidata_id,
    require_mbid,
    shown_title,
)
from ln_types import ReleaseTrack

#: The most recordings one search returns: enough for a song's versions to show as a tie.
RECORDING_LIMIT: Final = 25
#: The most names kept in one credit list, and the most characters of each name.
CREDITS_MAX: Final = 50
CREDIT_NAME_MAX: Final = 200
#: The relationship types whose artists are the song's writers.
WRITER_TYPES: Final = frozenset({"writer", "composer", "lyricist"})
PRODUCER_TYPE: Final = "producer"
#: The recording-to-work relationship.
PERFORMANCE_TYPE: Final = "performance"


@dataclass(frozen=True)
class RecordingDetail:
    """What one recording's lookup says."""

    featuring: tuple[str, ...]
    producers: tuple[str, ...]
    work: str | None  # the MBID of the work it performs
    wikidata: str | None


@dataclass(frozen=True)
class WorkDetail:
    """What one work's lookup says."""

    writers: tuple[str, ...]
    wikidata: str | None


def _phrase(text: str) -> str:
    """`text` as a Lucene phrase body: backslash and double quote escaped."""
    return text.replace("\\", "\\\\").replace('"', '\\"')


def recording_search_url(title: str, artist_mbid: str) -> str:
    """The search for the artist's recordings titled `title`, cut to the name cap.

    The title is cut before it is escaped, so the cut can never split an escape.
    """
    phrase = _phrase(title[:NAME_MAX_CHARS])
    query = urllib.parse.quote(f'recording:"{phrase}" AND arid:{artist_mbid}')
    return f"{BASE}/recording?query={query}&fmt=json&limit={RECORDING_LIMIT}"


def recording_url(mbid: str) -> str:
    """The lookup of one recording, with its credits and relationships."""
    inc = "artist-credits+artist-rels+work-rels+url-rels"
    return f"{BASE}/recording/{mbid}?inc={inc}&fmt=json"


def work_url(mbid: str) -> str:
    """The lookup of one work, with its artist and URL relationships."""
    return f"{BASE}/work/{mbid}?inc=artist-rels+url-rels&fmt=json"


def _hit(entry: object) -> ReleaseTrack | None:
    """One search entry, or None without a title or a well-formed MBID."""
    title = shown_title(entry)
    mbid = checked_id(entry.get("id")) if isinstance(entry, dict) else None
    return ReleaseTrack(title, mbid) if title and mbid else None


# fuzz-target
def parse_recording_search(doc: object) -> list[ReleaseTrack]:
    """The well-formed recordings of a search answer, in answer order."""
    found = map(_hit, items_of(doc, "recordings"))
    return [hit for hit in found if hit is not None]


def _shown_names(names: Iterable[object]) -> tuple[str, ...]:
    """Each name once, cleaned and cut, in order, at most `CREDITS_MAX`.

    Reading stops at the cap, so a document with an unbounded list costs no more.
    """
    kept: list[str] = []
    for name in names:
        shown = (
            remote_text(name)[:CREDIT_NAME_MAX].strip() if isinstance(name, str) else ""
        )
        if shown and shown not in kept:
            kept.append(shown)
            if len(kept) == CREDITS_MAX:
                break
    return tuple(kept)


def _related(
    doc: object, types: frozenset[str], target: str
) -> list[dict[str, object]]:
    """The `target` object of each relationship of one of `types`.

    A `type` that is not a string is no relationship: a list or an object there is
    unhashable, and a set lookup on it would raise.
    """
    found = []
    for relation in items_of(doc, "relations"):
        kind = relation.get("type") if isinstance(relation, dict) else None
        if isinstance(relation, dict) and isinstance(kind, str) and kind in types:
            item = relation.get(target)
            if isinstance(item, dict):
                found.append(item)
    return found


def _featuring(doc: object, artist_mbid: str) -> tuple[str, ...]:
    """The credited names of the recording's artists other than `artist_mbid`."""
    names: list[object] = []
    for entry in items_of(doc, "artist-credit"):
        if not isinstance(entry, dict):
            continue
        artist = entry.get("artist")
        if not isinstance(artist, dict) or artist.get("id") == artist_mbid:
            continue
        names.append(entry.get("name") or artist.get("name"))
    return _shown_names(names)


def _work(doc: object) -> str | None:
    """The MBID of the first well-formed work the recording performs."""
    for work in _related(doc, frozenset({PERFORMANCE_TYPE}), "work"):
        mbid = checked_id(work.get("id"))
        if mbid is not None:
            return mbid
    return None


# fuzz-target
def parse_recording(doc: object, artist_mbid: str) -> RecordingDetail:
    """A recording's lookup as a `RecordingDetail`; an odd document gives it empty."""
    producers = _related(doc, frozenset({PRODUCER_TYPE}), "artist")
    return RecordingDetail(
        featuring=_featuring(doc, artist_mbid),
        producers=_shown_names(p.get("name") for p in producers),
        work=_work(doc),
        wikidata=parse_wikidata_id(doc),
    )


# fuzz-target
def parse_work(doc: object) -> WorkDetail:
    """A work's lookup as a `WorkDetail`; an odd document gives it empty."""
    writers = _related(doc, WRITER_TYPES, "artist")
    return WorkDetail(
        _shown_names(w.get("name") for w in writers), parse_wikidata_id(doc)
    )


def search_recordings(
    fetch: Fetcher, title: str, artist_mbid: str
) -> list[ReleaseTrack]:
    """The artist's recordings MusicBrainz finds for the title `title`."""
    require_mbid(artist_mbid)
    return parse_recording_search(
        get_json(fetch, recording_search_url(title, artist_mbid))
    )


def recording_detail(fetch: Fetcher, mbid: str, artist_mbid: str) -> RecordingDetail:
    """The recording `mbid`'s credits beside `artist_mbid`, producers, work and link."""
    require_mbid(mbid)
    return parse_recording(get_json(fetch, recording_url(mbid)), artist_mbid)


def work_detail(fetch: Fetcher, mbid: str) -> WorkDetail:
    """The work `mbid`'s writers and Wikidata link."""
    require_mbid(mbid)
    return parse_work(get_json(fetch, work_url(mbid)))
