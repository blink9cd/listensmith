"""The relay's routes: each path's prefix, and the class a request is routed and logged as.

`route_class` names a request path by its route (`submit`, `supplement`, `lyrics-offset`, `page`,
`live`, `events`, `now`, `recent`, `status`, `lyrics`, `art`, `artist`,
`artist-photo`, `album`, `song`, `track-facts`, `cover`), or `<other>`, so
a log line never holds the path itself, with its key or any client text.

Entry point assumptions: imported only; pure, with no side effects.
"""

from __future__ import annotations

from typing import Final

SUBMIT_PATH: Final = "/1/submit-listens"
#: The Monitor's lyrics nudge (item 46), the relay's other write.
LYRICS_OFFSET_PATH: Final = "/1/lyrics-offset"
#: Player controls from the live page or Monitor (item 47).
PLAYER_CONTROL_PATH: Final = "/1/player-control"
#: Opt-in online lookup preferences read/written by Monitor (items 37, 51).
LOOKUP_PREFS_PATH: Final = "/1/lookup-prefs"
#: Per-track "wrong lyrics / never search" opt-out from Monitor (item 37).
LYRICS_NEVER_SEARCH_PATH: Final = "/1/lyrics-never-search"
#: Podcast episode notes, show descriptions, and timed transcripts (items 39, 63).
SUPPLEMENT_PATH: Final = "/1/now-playing-supplement"
#: Every write-only path, which a GET is refused on with 405.
WRITE_PATHS: Final = (
    SUBMIT_PATH,
    LYRICS_OFFSET_PATH,
    PLAYER_CONTROL_PATH,
    LYRICS_NEVER_SEARCH_PATH,
    SUPPLEMENT_PATH,
)
#: The page's own file is served at `/`; the rest under this prefix.
PAGE_FILE: Final = "index.html"
LIVE_PREFIX: Final = "/live/"
EVENTS_PATH: Final = "/events"
#: The current view as a one-shot JSON snapshot.
NOW_PATH: Final = "/now"
#: The cover wall's list of recent albums.
RECENT_PATH: Final = "/recent"
#: Each listensmith piece's status, as the Monitor shows it.
STATUS_PATH: Final = "/status"
#: The read routes that take a key, by their log class: round one's, then round two's.
KEYED_ROUTES: Final = (
    "lyrics",
    "art",
    "artist",
    "artist-photo",
    "album",
    "song",
    "track-facts",
)
#: The read route that takes a recent album's key: its cover.
COVER_ROUTE: Final = "cover"
#: The class of any path, or method, the relay does not name.
OTHER: Final = "<other>"


def route_class(path: str) -> str:
    """The class a request path is logged and routed as; `<other>` for an unknown one."""
    if path == SUBMIT_PATH:
        return "submit"
    if path == LYRICS_OFFSET_PATH:
        return "lyrics-offset"
    if path == PLAYER_CONTROL_PATH:
        return "player-control"
    if path == LOOKUP_PREFS_PATH:
        return "lookup-prefs"
    if path == LYRICS_NEVER_SEARCH_PATH:
        return "lyrics-never-search"
    if path == SUPPLEMENT_PATH:
        return "supplement"
    if path == "/":
        return "page"
    if path.startswith(LIVE_PREFIX):
        return "live"
    if path == EVENTS_PATH:
        return "events"
    if path == NOW_PATH:
        return "now"
    if path == RECENT_PATH:
        return "recent"
    if path == STATUS_PATH:
        return "status"
    for name in (*KEYED_ROUTES, COVER_ROUTE):
        if path.startswith(f"/{name}/"):
            return name
    return OTHER
