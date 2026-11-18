"""The relay's HTTP server: the scrobbler's write, the live page, its stream, and its reads.

One port, bound to every interface in real life, with the routes `rl_routes`
names; `relay.md` lists what each answers. The write checks run in this order: the peer
is loopback (403), the `Host` is the relay's own loopback origin (403), the token
matches in constant time (401), the body is at most the contract's `MAX_LISTEN_SIZE`
(413), and the contract accepts it (400, with the findings). A Host or token refusal
first reads a body within the cap, so the client receives its answer rather than a
reset; a peer refusal reads nothing. A read `rl_net` refuses is 403. At most
`MAX_CONNECTIONS` connections are handled at once, off this Mac only a live stream keeps
its connection, and HTTP/0.9 is refused.

Every answer carries `X-Content-Type-Options: nosniff` and `rl_resources.CSP`. The log
line is the method class, the route class, and the status, as the store's is, plus an
unexpected exception's type name: never a path, a key, a header, or a body, so no artist,
title, or file path reaches it.

Entry point assumptions: imported only, with `src/` on `sys.path` through `rl_libs`. The
caller names the port, the bind address, the token, the relay, the `.local` name, the
page's files as read, and the log stream; nothing here reads a default location.
"""

from __future__ import annotations

import hmac
import json
import re
import sys
import threading
from collections.abc import Callable
from http import HTTPStatus
from typing import Final, TextIO, cast

import rl_libs  # noqa: F401 - puts the contract, linernotes and the store on sys.path
import contract
import rl_art
import rl_events
import rl_net
import rl_recent
import rl_record
import rl_relay
import rl_serving
import store_deadline
import store_serving
from rl_resources import CSP, artist_json, build_frame
from rl_relay import Relay
from rl_routes import (
    COVER_ROUTE,
    KEYED_ROUTES,
    LIVE_PREFIX,
    OTHER,
    PAGE_FILE,
    SUBMIT_PATH,
    route_class,
)
from rl_tracks import Resolved
from rl_types import view_json

#: An image names one track or one album, so a page may keep it for a day.
IMAGE_CACHE: Final = "private, max-age=86400"
#: The most connections handled at once; one more is closed unanswered. Read when
#: a server is built, so a test can lower it.
MAX_CONNECTIONS: Final = 64
#: How often the tick thread settles the feed, in seconds; read at call time.
TICK_S: Final = 1.0
REQUEST_TIMEOUT_S: Final = 30.0
_JSON: Final = "application/json"
_HTTP_0_9: Final = "HTTP/0.9"
_HTTP_1_0: Final = "HTTP/1.0"
_HTTP_0_9_WORDS: Final = 2  # an HTTP/0.9 request line: a method and a target
_EVENT_STREAM: Final = "text/event-stream"
#: The scheme word before the token in `Authorization`, as the store has it.
_TOKEN_PREFIX: Final = "Token "
#: A `Content-Length` value: ASCII digits only, as the store requires.
_LENGTH: Final = re.compile(r"[0-9]+")
_MAX_LENGTH_DIGITS: Final = len(str(contract.MAX_LISTEN_SIZE))
_LOGGED_METHODS: Final = frozenset({"GET", "POST"})
_POLL_INTERVAL_S: Final = 0.2


class RelayServer(rl_serving.BoundedServer):
    """The relay's server: the token, the relay, the `.local` name and the page's bytes."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        address: tuple[str, int],
        *,
        token: str,
        relay: Relay,
        local_name: str,
        static: dict[str, tuple[bytes, str]],
        log: TextIO,
    ) -> None:
        """Bind `address` (port 0 picks a free one) and hold what every request shares.

        Raises ValueError for an empty or non-ASCII token, which no client could match.
        """
        if not token or not token.isascii():
            raise ValueError("the relay's token must be non-empty ASCII")
        self.token = token.encode("ascii")
        self.relay = relay
        self.local_name = local_name
        self.static = static
        self.build_frame = build_frame(static)
        self.log = log
        super().__init__(address, RelayHandler, max_connections=MAX_CONNECTIONS)

    @property
    def port(self) -> int:
        """The port this server is bound to, which every `Host` check names."""
        return int(self.server_address[1])

    def handle_error(self, request: object, client_address: object) -> None:
        """Log the exception by type name only, as `store_serving.error_line` words it."""
        store_serving.write_line(self.log, store_serving.error_line(sys.exc_info()[1]))


class RelayHandler(store_deadline.DeadlineHandler):
    """One request, its headers under the store's deadline: check, route, answer it."""

    timeout = REQUEST_TIMEOUT_S
    server_version = "listensmith-relay"
    sys_version = ""

    def version_string(self) -> str:
        """The `Server` header: the relay's name, never the Python version."""
        return self.server_version

    def relay_server(self) -> RelayServer:
        """The server this request arrived on."""
        return cast(RelayServer, self.server)

    def peer(self) -> str:
        """The peer's address, which tests replace through `client_address`."""
        return str(self.client_address[0])

    def route(self) -> str:
        """The request path without its query or fragment, which are never routed or logged."""
        target: str = getattr(self, "path", "")
        return target.partition("?")[0].partition("#")[0]

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        """The method class, the route class, and the status; never the path itself."""
        command = getattr(self, "command", None)
        method = command if command in _LOGGED_METHODS else OTHER
        store_serving.write_line(
            self.relay_server().log, f"{method} {route_class(self.route())} {code}"
        )

    def log_error(self, format: str, *args: object) -> None:  # noqa: A002 - the base class's name
        """Nothing: the base class's messages can quote the raw request line."""

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - the base class's name
        """Nothing beyond `log_request`'s line."""

    # --- Answers -------------------------------------------------------------------

    def start_answer(self, status: int, content_type: str, cache: str) -> None:
        """The status line and the headers every answer carries; the body follows."""
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", CSP)
        if content_type != _EVENT_STREAM and not rl_net.peer_is_loopback(self.peer()):
            self.send_header("Connection", "close")  # no peer keeps an idle slot

    def send_bytes(
        self, status: int, data: bytes, content_type: str, cache: str
    ) -> None:
        """Answer `status` with `data`; a HEAD answer carries the headers alone."""
        self.start_answer(status, content_type, cache)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def send_json(self, status: int, payload: object) -> None:
        """Answer `status` with `payload` as JSON, never cached."""
        data = json.dumps(payload).encode("utf-8")
        self.send_bytes(status, data, _JSON, "no-store")

    def answer_error(self, status: HTTPStatus, error: str) -> None:
        """A store-style error body: the code and a fixed message."""
        self.send_json(status, {"code": int(status), "error": error})

    def parse_request(self) -> bool:
        """The base class's parse, with a two-word (HTTP/0.9) request line refused as 400.

        Refused first, on any Python: 3.12's parse serves a two-word GET as HTTP/0.9,
        awaiting headers the client never sends, and 3.14's serves it headerless.
        """
        raw = cast(bytes, self.raw_requestline)  # typeshed omits this attribute
        if len(str(raw, "iso-8859-1").split()) != _HTTP_0_9_WORDS:
            return super().parse_request()
        self.command, self.request_version = "", _HTTP_1_0
        self.send_error(HTTPStatus.BAD_REQUEST)
        return False

    def send_error(
        self, code: int, message: str | None = None, explain: str | None = None
    ) -> None:
        """A protocol error as JSON with the status's fixed phrase, never the request's text.

        An error 3.12's parse sends at its HTTP/0.9 default (3.14's clears it) is answered
        as HTTP/1.0, since the base class sends no header for HTTP/0.9.
        """
        if getattr(self, "request_version", None) == _HTTP_0_9:
            self.request_version = _HTTP_1_0
        self.close_connection = True
        self.answer_error(HTTPStatus(code), HTTPStatus(code).phrase.lower())

    # --- Dispatch ------------------------------------------------------------------

    def is_origin_form(self) -> bool:
        """True for a target of exactly one leading `/`; anything else answers 400.

        Read from the request line, because the base class rewrites a leading `//`.
        """
        words = self.requestline.split()
        target = words[1] if len(words) > 1 else ""
        if target.startswith("/") and not target.startswith("//"):
            return True
        self.answer_error(HTTPStatus.BAD_REQUEST, "the target must be an absolute path")
        return False

    def do_GET(self) -> None:  # noqa: N802 - the base class's dispatch name
        """GET: a read, after the home-network checks."""
        if not self.is_origin_form():
            return
        path = self.route()
        if path == SUBMIT_PATH:
            self.answer_error(HTTPStatus.METHOD_NOT_ALLOWED, "method not allowed")
        elif self.read_is_allowed():
            self.serve_read(path)

    def do_POST(self) -> None:  # noqa: N802 - the base class's dispatch name
        """POST: the one write."""
        if not self.is_origin_form():
            return
        path = self.route()
        if path == SUBMIT_PATH:
            self.submit_listen()
        elif route_class(path) == OTHER:
            self.answer_error(HTTPStatus.NOT_FOUND, "no such path")
        else:
            self.answer_error(HTTPStatus.METHOD_NOT_ALLOWED, "method not allowed")

    def refuse_method(self) -> None:
        """Any method but GET and POST: 405 on every path."""
        self.answer_error(HTTPStatus.METHOD_NOT_ALLOWED, "method not allowed")

    def __getattr__(self, name: str) -> Callable[[], None]:
        """Route every other `do_<METHOD>` the base class looks up to `refuse_method`."""
        if name.startswith("do_"):
            return self.refuse_method
        raise AttributeError(name)

    # --- The write -----------------------------------------------------------------

    def content_length(self) -> int | None:
        """The one all-digit `Content-Length` beside no `Transfer-Encoding`, else None."""
        if self.headers.get("Transfer-Encoding") is not None:
            return None
        lengths = self.headers.get_all("Content-Length") or []
        if len(lengths) != 1 or _LENGTH.fullmatch(lengths[0]) is None:
            return None
        if len(lengths[0]) > _MAX_LENGTH_DIGITS:
            return contract.MAX_LISTEN_SIZE + 1  # over the cap, without a huge int()
        return int(lengths[0])

    def refuse_write(
        self, status: HTTPStatus, error: str, *, drain: bool = True
    ) -> None:
        """Refuse; with `drain`, read a body within the cap first, so the client sees it.

        The peer refusal does not drain: a peer off loopback gets no read of its
        bytes, so it cannot hold a thread by promising a body it never sends.
        """
        size = self.content_length() if drain else None
        if size is not None and size <= contract.MAX_LISTEN_SIZE:
            self.rfile.read(size)
        self.close_connection = True
        self.answer_error(status, error)

    def token_is_valid(self) -> bool:
        """True when `Authorization` carries the token, compared in constant time."""
        header = self.headers.get("Authorization", "")
        if not header.startswith(_TOKEN_PREFIX):
            return False
        given = header[len(_TOKEN_PREFIX) :].strip()
        # Header text is decoded as Latin-1, so every character encodes; compare_digest
        # takes bytes because it raises on a non-ASCII str.
        return hmac.compare_digest(given.encode("latin-1"), self.relay_server().token)

    def read_capped_body(self) -> bytes | None:
        """The body, or None after answering a length that is missing, bad, short or over."""
        self.close_connection = True  # a refused body must never parse as a request
        size = self.content_length()
        if size is None:
            self.answer_error(
                HTTPStatus.BAD_REQUEST, "a numeric Content-Length is required"
            )
            return None
        if size > contract.MAX_LISTEN_SIZE:
            self.answer_error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "body too large")
            return None
        body = self.rfile.read(size)
        if len(body) != size:
            self.answer_error(
                HTTPStatus.BAD_REQUEST, "body shorter than its Content-Length"
            )
            return None
        self.close_connection = False
        return body

    def submit_listen(self) -> None:
        """The write checks in the module's stated order, then hand the record on."""
        server = self.relay_server()
        if not rl_net.peer_is_loopback(self.peer()):
            self.refuse_write(
                HTTPStatus.FORBIDDEN, "writes come from this Mac only", drain=False
            )
            return
        hosts = self.headers.get_all("Host") or []  # exactly one, as a read must carry
        if len(hosts) != 1 or not rl_net.host_is_loopback_origin(
            str(hosts[0]), port=server.port
        ):
            self.refuse_write(
                HTTPStatus.FORBIDDEN, "host is not this relay's loopback origin"
            )
            return
        if not self.token_is_valid():
            self.refuse_write(HTTPStatus.UNAUTHORIZED, "missing or invalid token")
            return
        body = self.read_capped_body()
        if body is None:
            return
        record, findings = rl_record.parse_body(body)
        if record is None:
            self.send_json(
                HTTPStatus.BAD_REQUEST,
                {"code": 400, "error": "invalid listen record", "findings": findings},
            )
            return
        server.relay.submit(record)
        self.send_json(HTTPStatus.OK, {"status": "ok"})

    # --- The reads -----------------------------------------------------------------

    def read_is_allowed(self) -> bool:
        """True for a home-network read naming the relay, not cross-site; else answers 403."""
        server = self.relay_server()
        refusal = rl_net.read_refusal(
            self.peer(), self.headers, port=server.port, local_name=server.local_name
        )
        if refusal is None:
            return True
        self.answer_error(HTTPStatus.FORBIDDEN, refusal)
        return False

    def serve_read(self, path: str) -> None:
        """Answer the read route `path` names; 404 for any other path."""
        kind = route_class(path)
        if kind == "page":
            self.serve_static(PAGE_FILE)
        elif kind == "live":
            self.serve_static(path[len(LIVE_PREFIX) :])
        elif kind == "events":
            self.stream_events()
        elif kind == "recent":
            self.send_json(HTTPStatus.OK, self.relay_server().relay.recent.answer())
        elif kind == COVER_ROUTE:
            self.serve_cover(path[len(COVER_ROUTE) + 2 :])
        elif kind in KEYED_ROUTES:
            self.serve_keyed(kind, path[len(kind) + 2 :])
        else:
            self.answer_error(HTTPStatus.NOT_FOUND, "no such path")

    def serve_static(self, name: str) -> None:
        """One of the page's files from memory, revalidated on every load."""
        held = self.relay_server().static.get(name)
        if held is None:
            self.answer_error(HTTPStatus.NOT_FOUND, "no such path")
            return
        data, content_type = held
        self.send_bytes(HTTPStatus.OK, data, content_type, "no-cache")

    def serve_keyed(self, kind: str, key: str) -> None:
        """A shown track's lyrics, art, artist or artist photo; 404 when it has none."""
        resolved = self.relay_server().relay.tracks.get(key)
        answered = resolved is not None and self.answer_resource(kind, resolved)
        if not answered:
            self.answer_error(HTTPStatus.NOT_FOUND, "nothing held for this key")

    def serve_cover(self, key: str) -> None:
        """A listed album's art, read now; 404 when unknown or none, 503 when reads are busy."""
        try:
            art = self.relay_server().relay.recent.cover(key, peer=self.peer())
        except rl_recent.CoversBusy:  # shed as a stream past MAX_CLIENTS is: try later
            return self.answer_error(HTTPStatus.SERVICE_UNAVAILABLE, "covers busy")
        if art is None:
            self.answer_error(HTTPStatus.NOT_FOUND, "nothing held for this key")
            return
        self.send_bytes(HTTPStatus.OK, art.data, art.content_type, IMAGE_CACHE)

    def answer_resource(self, kind: str, resolved: Resolved) -> bool:
        """Answer `kind` for `resolved`; False when the track has none to answer."""
        tracks = self.relay_server().relay.tracks
        if kind == "lyrics":
            body = tracks.lyrics_body(resolved)
            self.send_bytes(HTTPStatus.OK, body, _JSON, "no-store")
            return True
        if kind == "art":
            art = resolved.art
        else:
            info = resolved.artist
            panel = tracks.info(resolved).artist_panel
            if info is None or not panel:
                return False
            if kind == "artist":
                self.send_json(HTTPStatus.OK, artist_json(info))
                return True
            # linernotes wrote the photo or the listener named it, so a symlink is followed.
            if info.photo is None:
                return False
            art = rl_art.read_image(info.photo, follow_symlinks=True)
        if art is None:
            return False
        self.send_bytes(HTTPStatus.OK, art.data, art.content_type, IMAGE_CACHE)
        return True

    def stream_events(self) -> None:
        """The stream: the page files' build id, the current view, each newer frame."""
        relay = self.relay_server().relay
        # Subscribe before reading the view on purpose: a duplicate frame is harmless,
        # while the reverse order would lose an update published in between.
        subscription = relay.hub.subscribe()
        if subscription is None:
            self.answer_error(HTTPStatus.SERVICE_UNAVAILABLE, "too many live pages")
            return
        try:
            self.start_answer(HTTPStatus.OK, _EVENT_STREAM, "no-store")
            self.end_headers()
            now = rl_events.frame_event(
                rl_relay.NOW_EVENT, view_json(relay.current_view())
            )
            self.wfile.write(self.relay_server().build_frame + now)
            while True:
                frame = subscription.next_frame(rl_events.KEEPALIVE_S)
                if subscription.closed:
                    return
                self.wfile.write(rl_events.KEEPALIVE_FRAME if frame is None else frame)
        except OSError:
            # The page went (a reset, a broken pipe, a write timeout): its stream ends here.
            return
        finally:
            subscription.close()


def make_server(
    *,
    port: int,
    bind: str,
    token: str,
    relay: Relay,
    local_name: str,
    static: dict[str, tuple[bytes, str]],
    log: TextIO,
) -> RelayServer:
    """Bind `bind` on `port`, as `open_server` chose it, serving the page's `static`."""
    return RelayServer(
        (bind, port),
        token=token,
        relay=relay,
        local_name=local_name,
        static=static,
        log=log,
    )


def serve_until_stopped(server: RelayServer, relay: Relay, *, out: TextIO) -> int:
    """Serve, ticking once a second, until SIGTERM or SIGINT; then end every stream."""
    with store_serving.stopped_by_signals(server):
        stop = threading.Event()
        ticks = rl_serving.start_ticks(relay, stop, server.log, interval_s=TICK_S)
        try:
            out.write(f"listensmith relay: listening on port {server.port}\n")
            out.flush()
            server.serve_forever(poll_interval=_POLL_INTERVAL_S)
        finally:
            stop.set()
            relay.close()
            server.server_close()
            ticks.join(timeout=TICK_S + REQUEST_TIMEOUT_S)
    return 0
