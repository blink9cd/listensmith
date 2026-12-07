"""Shape-aware Hypothesis strategies for the MusicBrainz parsers' property tests.

Arbitrary JSON with arbitrary keys almost never builds `{"relations": [{"type": ...}]}`,
so a property over it tests little beyond a parser's first `isinstance`. `mb_docs` builds
nested objects whose keys are the names one album or song parser reads, with
values of any JSON shape (a list or an object where a string is expected included) and,
among the leaves, the strings those parsers compare against (relationship types, a
release status, a well-formed MBID and a Wikidata URL), so each parser's body runs on
malformed values as well as plausible ones. Every value is invented.

Entry point assumptions: imported only, by the suites holding the parsers' properties.
"""

from __future__ import annotations

from hypothesis import strategies as st

#: The keys each parser reads, by what it reads them from.
RELATION_KEYS = ("relations", "type", "url", "resource")
GROUP_KEYS = (*RELATION_KEYS, "first-release-date", "releases", "id", "date", "status")
RELEASE_KEYS = ("media", "tracks", "title", "recording", "id")
SEARCH_KEYS = ("recordings", "id", "title")
RECORDING_KEYS = (*RELATION_KEYS, "artist", "name", "id", "work", "artist-credit")
WORK_KEYS = (*RELATION_KEYS, "artist", "name")
#: Every key the album and song parsers read from a MusicBrainz document.
MB_KEYS = tuple(
    sorted({*GROUP_KEYS, *RELEASE_KEYS, *SEARCH_KEYS, *RECORDING_KEYS, *WORK_KEYS})
)

#: Leaf strings the parsers compare against, so a matching branch is reachable.
_KNOWN_TEXT = (
    "producer", "writer", "composer", "lyricist", "performance", "wikidata",
    "Official", "Album", "2019-06-01", "00000000-0000-4000-8000-000000000001",
    "https://www.wikidata.org/wiki/Q90000009",
)  # fmt: skip

_LEAVES = (
    st.none()
    | st.booleans()
    | st.integers()
    | st.text(max_size=8)
    | st.sampled_from(_KNOWN_TEXT)
)

#: Any JSON value, small: what a known key may hold however malformed.
_ANY = st.recursive(
    _LEAVES,
    lambda inner: (
        st.lists(inner, max_size=3)
        | st.dictionaries(
            st.sampled_from(MB_KEYS) | st.text(max_size=4), inner, max_size=3
        )
    ),
    max_leaves=4,
)


def _level(
    keys: tuple[str, ...], child: st.SearchStrategy[object]
) -> st.SearchStrategy[object]:
    """Objects each of whose `keys` is present or not, holding `child`, a list, or anything."""
    value = st.lists(child, min_size=1, max_size=2) | child | _ANY
    return st.fixed_dictionaries({}, optional=dict.fromkeys(keys, value))


def mb_docs(keys: tuple[str, ...], *, depth: int) -> st.SearchStrategy[object]:
    """Documents `depth` objects deep keyed by `keys` (one parser's names).

    `depth` is the deepest path the parser reads, in objects: a release's `media`,
    `tracks` and `recording` objects are three below the document, so four; a
    relationship's `artist` is two below, so three. Deeper adds size and nothing the
    parser reads. Each parser's property names its own keys, so a key it reads is present
    in about half the objects drawn rather than one in twenty.
    """
    doc: st.SearchStrategy[object] = st.fixed_dictionaries(
        {}, optional=dict.fromkeys(keys, _ANY)
    )
    for _ in range(depth - 1):
        doc = _level(keys, doc)
    return doc
