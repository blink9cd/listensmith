"""The relay's routes: each path's prefix, and the class a request is routed and logged as.

`route_class` names a request path by its route (`submit`, `page`, `live`, `events`,
`recent`, `lyrics`, `art`, `artist`, `artist-photo`, `cover`), or `<other>`, so a log line never holds the
path itself, with its key or any client text.

Entry point assumptions: imported only; pure, with no side effects.
"""

from __future__ import annotations

from typing import Final

SUBMIT_PATH: Final = "/1/submit-listens"
#: The page's own file is served at `/`; the rest under this prefix.
PAGE_FILE: Final = "index.html"
LIVE_PREFIX: Final = "/live/"
EVENTS_PATH: Final = "/events"
#: The cover wall's list of recent albums.
RECENT_PATH: Final = "/recent"
#: The read routes that take a key, by their log class.
KEYED_ROUTES: Final = ("lyrics", "art", "artist", "artist-photo")
#: The read route that takes a recent album's key: its cover.
COVER_ROUTE: Final = "cover"
#: The class of any path, or method, the relay does not name.
OTHER: Final = "<other>"


def route_class(path: str) -> str:
    """The class a request path is logged and routed as; `<other>` for an unknown one."""
    if path == SUBMIT_PATH:
        return "submit"
    if path == "/":
        return "page"
    if path.startswith(LIVE_PREFIX):
        return "live"
    if path == EVENTS_PATH:
        return "events"
    if path == RECENT_PATH:
        return "recent"
    for name in (*KEYED_ROUTES, COVER_ROUTE):
        if path.startswith(f"/{name}/"):
            return name
    return OTHER
