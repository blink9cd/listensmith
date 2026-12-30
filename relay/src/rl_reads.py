"""The relay's reads: the answer each read route gives, once `rl_server` has allowed it.

`serve_read` is the one entry point. `rl_server`'s handler calls it for every GET that
passed the home-network checks, and it answers through that handler's own answer methods
(`send_bytes`, `send_json`, `answer_error`, `start_answer`), so every read carries the
same headers and log line a write does. The routes are `rl_routes`'s; `relay.md` lists
what each answers. A new read route joins the dispatch here, not in the handler.

Entry point assumptions: imported only, by `rl_server`, with `src/` on `sys.path`
through `rl_libs`. Nothing here holds state: each function takes the request's handler.
"""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING, Final

import rl_art
import rl_clients
import rl_events
import rl_recent
import rl_relay
import rl_notes
from rl_answers import album_json, facts_json, song_json
from rl_resources import artist_json
from rl_routes import COVER_ROUTE, KEYED_ROUTES, LIVE_PREFIX, PAGE_FILE, route_class
from rl_types import view_json

# rl_server imports this module, so its handler's type is named for mypy alone.
if TYPE_CHECKING:  # pragma: no cover - false whenever this module runs
    from rl_server import RelayHandler
    from rl_tracks import Resolved

#: An image names one track or one album, so a page may keep it for a day.
IMAGE_CACHE: Final = "private, max-age=86400"
#: The content type of every JSON answer, read or refusal.
JSON_TYPE: Final = "application/json"
#: The content type of the live stream, the one answer that keeps an idle connection.
EVENT_STREAM: Final = "text/event-stream"
#: The characters between a route's name and its key: the leading and the middle `/`.
_KEY_SLASHES: Final = 2
#: Round two's keyed routes, each answered as JSON from what the track holds.
_NOTES_ROUTES: Final = ("album", "song", "track-facts")
#: The error `/track-facts/<key>` answers with 503 before the store has ever been read.
STORE_UNREADABLE: Final = "store unreadable"


def serve_read(handler: RelayHandler, path: str) -> None:
    """Answer the read route `path` names; 404 for any other path."""
    kind = route_class(path)
    if kind == "page":
        _serve_static(handler, PAGE_FILE)
    elif kind == "live":
        _serve_static(handler, path[len(LIVE_PREFIX) :])
    elif kind == "events":
        _stream_events(handler)
    elif kind == "now":
        _serve_now(handler)
    elif kind == "recent":
        handler.send_json(HTTPStatus.OK, handler.relay_server().relay.recent.answer())
    elif kind == "status":
        handler.send_json(HTTPStatus.OK, handler.relay_server().health.answer())
    elif kind == COVER_ROUTE:
        _serve_cover(handler, path[len(COVER_ROUTE) + _KEY_SLASHES :])
    elif kind in KEYED_ROUTES:
        _serve_keyed(handler, kind, path[len(kind) + _KEY_SLASHES :])
    else:
        handler.answer_error(HTTPStatus.NOT_FOUND, "no such path")


def _serve_now(handler: RelayHandler) -> None:
    """Answer `/now` with the current view and `clients_seen`, recording any client header."""
    relay = handler.relay_server().relay
    client = rl_clients.sanitize_header(handler.headers.get(rl_clients.CLIENT_HEADER))
    if client is not None:
        relay.clients.record(client, relay.clock_now())
    payload = view_json(relay.current_view())
    payload["clients_seen"] = relay.clients.snapshot()
    handler.send_json(HTTPStatus.OK, payload)


def _serve_static(handler: RelayHandler, name: str) -> None:
    """One of the page's files from memory, revalidated on every load."""
    held = handler.relay_server().static.get(name)
    if held is None:
        handler.answer_error(HTTPStatus.NOT_FOUND, "no such path")
        return
    data, content_type = held
    handler.send_bytes(HTTPStatus.OK, data, content_type, "no-cache")


def _serve_keyed(handler: RelayHandler, kind: str, key: str) -> None:
    """A shown track's lyrics, art, artist or artist photo; 404 when it has none."""
    resolved = handler.relay_server().relay.tracks.get(key)
    if resolved is None:
        answered = False
    elif kind in _NOTES_ROUTES:
        answered = _answer_notes(handler, kind, resolved)
    else:
        answered = _answer_resource(handler, kind, resolved)
    if not answered:
        handler.answer_error(HTTPStatus.NOT_FOUND, "nothing held for this key")


def _serve_cover(handler: RelayHandler, key: str) -> None:
    """A listed album's art, read now; 404 when unknown or none, 503 when reads are busy."""
    try:
        art = handler.relay_server().relay.recent.cover(key, peer=handler.peer())
    except rl_recent.CoversBusy:  # shed as a stream past MAX_CLIENTS is: try later
        return handler.answer_error(HTTPStatus.SERVICE_UNAVAILABLE, "covers busy")
    if art is None:
        handler.answer_error(HTTPStatus.NOT_FOUND, "nothing held for this key")
        return
    handler.send_bytes(HTTPStatus.OK, art.data, art.content_type, IMAGE_CACHE)


def _answer_resource(handler: RelayHandler, kind: str, resolved: Resolved) -> bool:
    """Answer `kind` for `resolved`; False when the track has none to answer."""
    tracks = handler.relay_server().relay.tracks
    if kind == "lyrics":
        body = tracks.lyrics_body(resolved)
        handler.send_bytes(HTTPStatus.OK, body, JSON_TYPE, "no-store")
        return True
    if kind == "art":
        art = resolved.art
    else:
        info = resolved.artist
        # Any panel-worthy record answers, lyrics or not (P13).
        if info is None or not tracks.info(resolved).artist:
            return False
        if kind == "artist":
            handler.send_json(HTTPStatus.OK, artist_json(info))
            return True
        # linernotes wrote the photo or the listener named it, so a symlink is followed.
        if info.photo is None:
            return False
        art = rl_art.read_image(info.photo, follow_symlinks=True)
    if art is None:
        return False
    handler.send_bytes(HTTPStatus.OK, art.data, art.content_type, IMAGE_CACHE)
    return True


def _answer_notes(handler: RelayHandler, kind: str, resolved: Resolved) -> bool:
    """Answer round two's `kind` for `resolved`; False when the track has none to answer.

    Album and song notes answer only when the track's flag is true; track facts answers
    for any held track, its names looked up by the same key, and 503 before the store
    has ever been read.
    """
    server = handler.relay_server()
    answer: object = None
    if kind == "album":
        if rl_notes.has_album_notes(resolved.album):
            answer = album_json(resolved.album)
    elif kind == "song":
        if rl_notes.has_song_notes(resolved.song):
            answer = song_json(resolved.song)
    else:
        # Dropped since `get` found it, as a busy table may: answered as unknown.
        names = server.relay.tracks.names(resolved.key)
        facts = None if names is None else server.facts.answer(names)
        if names is not None and facts is None:
            # Never read: no count is known, and zero would be a false claim.
            handler.answer_error(HTTPStatus.SERVICE_UNAVAILABLE, STORE_UNREADABLE)
            return True
        if facts is not None:
            answer = facts_json(facts)
    if answer is None:
        return False
    handler.send_json(HTTPStatus.OK, answer)
    return True


def _stream_events(handler: RelayHandler) -> None:
    """The stream: the page files' build id, the current view, each newer frame."""
    server = handler.relay_server()
    relay = server.relay
    # Subscribe before reading the view on purpose: a duplicate frame is harmless,
    # while the reverse order would lose an update published in between.
    subscription = relay.hub.subscribe()
    if subscription is None:
        handler.answer_error(HTTPStatus.SERVICE_UNAVAILABLE, "too many live pages")
        return
    try:
        handler.start_answer(HTTPStatus.OK, EVENT_STREAM, "no-store")
        handler.end_headers()
        now = rl_events.frame_event(rl_relay.NOW_EVENT, view_json(relay.current_view()))
        handler.wfile.write(server.build_frame + now)
        while True:
            frame = subscription.next_frame(rl_events.KEEPALIVE_S)
            if subscription.closed:
                return
            handler.wfile.write(rl_events.KEEPALIVE_FRAME if frame is None else frame)
    except OSError:
        # The page went (a reset, a broken pipe, a write timeout): its stream ends here.
        return
    finally:
        subscription.close()
