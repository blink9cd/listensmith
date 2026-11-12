"""The store's loopback submit endpoint: a ListenBrainz-style API for the local scrobbler.

Two paths only: `POST /1/submit-listens` stores a submission body through
`store_ingest.ingest`, and `GET /1/validate-token` answers whether a token is the store's.
The server binds 127.0.0.1 and nothing else, with no option to change it, and
refuses any `Host` header but its own loopback origin, so a web page that rebinds a name
to 127.0.0.1 cannot reach it. A request carries the store's write token as
`Authorization: Token <token>`, compared in constant time. At most `MAX_HANDLERS`
requests are handled at once; a connection past that is answered 503 and closed before
any of it is read, and logged as `busy 503`. A request line and its headers must arrive
within `store_deadline.HEADER_DEADLINE_S` in all.

A store that cannot be opened or written answers 503, so the scrobbler keeps the listen
in its queue and sends it again. No client text reaches the log stream: each line
holds the method when it is `GET` or `POST` and `<other>` for any other, the route when it
is one of the two paths above and `<other>` for any other, and the status, plus the type
name of an unexpected exception: `client gone <type>` for a client that went away, and
`error <type>` for any other. A target that is not one leading
`/` and a path answers 400, as does an HTTP/0.9 request, answered as HTTP/1.0 so it
carries the headers. Contract findings go back to the client in the 400 body alone.

Entry point assumptions: imported only, with `store_libs` already imported so the
contract is on `sys.path`. The caller names the port, the token, the database, and the log
stream; nothing here reads a default location.
"""

from __future__ import annotations

import hmac
import json
import re
import signal
import socket
import sqlite3
import sys
import threading
import time
from collections.abc import Callable
from contextlib import closing
from http import HTTPStatus
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import FrameType
from typing import Any, Final, TextIO, cast

import store_libs  # noqa: F401 - puts the contract on sys.path
import contract  # on sys.path once store_libs is imported
import store_db
import store_deadline
import store_ingest
import store_token

LOOPBACK_HOST: Final = "127.0.0.1"
SUBMIT_PATH: Final = "/1/submit-listens"
VALIDATE_PATH: Final = "/1/validate-token"
MAX_LISTENS_PER_REQUEST: Final = 1000  # ListenBrainz's limit, as of 2026-11-08
MAX_BODY_BYTES: Final = MAX_LISTENS_PER_REQUEST * contract.MAX_LISTEN_SIZE + 64 * 1024
REQUEST_TIMEOUT_S: Final = 30.0
#: The most requests handled at once. The one client is the local scrobbler, which
#: sends one submission at a time, plus a status probe now and then; the cap is far
#: above that, and stops a flood of stalled connections each holding a thread.
MAX_HANDLERS: Final = 16
#: How long a busy answer may take to send, on the thread that accepts connections.
_BUSY_SEND_TIMEOUT_S: Final = 1.0
#: The only paths a log line names; any other request path is logged as `_OTHER_ROUTE`.
_LOGGED_ROUTES: Final = frozenset({SUBMIT_PATH, VALIDATE_PATH})
_OTHER_ROUTE: Final = "<other>"
#: The only methods a log line names; any other is logged as `_OTHER_METHOD`, so no
#: client text reaches the log.
_LOGGED_METHODS: Final = frozenset({"GET", "POST"})
_OTHER_METHOD: Final = "<other>"
#: The scheme word before the token in the `Authorization` header, as ListenBrainz has it.
_TOKEN_PREFIX: Final = "Token "
#: The optional whitespace HTTP allows around a field value (RFC 9110, OWS).
_FIELD_WHITESPACE: Final = " \t"
#: A `Content-Length` value: ASCII digits only, so `int()` never sees a sign, a space, or
#: an underscore it would quietly accept.
_LENGTH: Final = re.compile(r"[0-9]+")
#: Any all-digit length longer than this is over the cap, so it is answered 413 before
#: `int()`, which refuses a string past CPython's digit limit.
_MAX_LENGTH_DIGITS: Final = len(str(MAX_BODY_BYTES))
#: How often `serve_forever` checks for a shutdown request.
_POLL_INTERVAL_S: Final = 0.2
#: The signals `serve_until_stopped` turns into a clean shutdown.
_STOP_SIGNALS: Final = (signal.SIGTERM, signal.SIGINT)
_JSON: Final = "application/json"
_HTTP_0_9: Final = "HTTP/0.9"
_HTTP_1_0: Final = "HTTP/1.0"
_HTTP_0_9_WORDS: Final = 2  # an HTTP/0.9 request line: a method and a target
_STORE_FAILURES: Final = (store_db.StoreError, sqlite3.Error)
#: What `socketserver` hands a server per connection, as its stubs name it; the
#: address is `Any` there too.
_Request = socket.socket | tuple[bytes, socket.socket]
#: An `Authorization` header with the token's shape: the only one whose body is read
#: before the token is compared.
_TOKEN_SHAPE: Final = re.compile(
    rf"{_TOKEN_PREFIX}[0-9a-f]{{{store_token.TOKEN_BYTES * 2}}}"
)
#: The answer past `MAX_HANDLERS`, sent before any request byte is read; the same
#: headers every other answer carries.
_BUSY_BODY: Final = b'{"code": 503, "error": "server busy"}'
_BUSY_ANSWER: Final = (
    b"HTTP/1.0 503 Service Unavailable\r\n"
    b"Server: listensmith-store\r\n"
    b"Content-Type: " + _JSON.encode("ascii") + b"\r\n"
    b"Content-Length: " + str(len(_BUSY_BODY)).encode("ascii") + b"\r\n"
    b"X-Content-Type-Options: nosniff\r\n"
    b"Cache-Control: no-store\r\n"
    b"Connection: close\r\n\r\n" + _BUSY_BODY
)


class StoreServer(ThreadingHTTPServer):
    """The loopback server: the token, the database, and the registry every request shares."""

    daemon_threads = True
    allow_reuse_address = True
    #: The listen backlog: above `MAX_HANDLERS`, so a burst up to the cap and the one
    #: past it waits to be accepted (and answered 503) rather than reset by the kernel.
    request_queue_size = 2 * MAX_HANDLERS

    def __init__(
        self,
        port: int,
        *,
        token: str,
        database: Path,
        log: TextIO,
        clock: Callable[[], float],
    ) -> None:
        """Bind 127.0.0.1 on `port` (0 picks a free one) and load the registry once."""
        self.token = token.encode("ascii")
        self.database = database
        self.log = log
        self.clock = clock
        self.registry = contract.load_registry()
        self.log_lock = threading.Lock()
        self.handler_slots = threading.BoundedSemaphore(MAX_HANDLERS)
        super().__init__((LOOPBACK_HOST, port), StoreHandler)

    def process_request(self, request: _Request, client_address: Any) -> None:
        """Hand the connection to a thread when a slot is free; else answer 503 and close."""
        if not self.handler_slots.acquire(blocking=False):
            # A TCP server's request is its connected socket.
            self.refuse_busy(cast(socket.socket, request))
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            # No thread started, so none will give the slot back.
            self.handler_slots.release()
            raise

    def process_request_thread(self, request: _Request, client_address: Any) -> None:
        """Handle the connection on its thread, then give its slot back."""
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.handler_slots.release()

    def refuse_busy(self, request: socket.socket) -> None:
        """Send the busy answer, bounded in time, log it, and close the connection."""
        try:
            request.settimeout(_BUSY_SEND_TIMEOUT_S)
            request.sendall(_BUSY_ANSWER)
        except OSError as error:
            self.write_log(error_line(error))
        else:
            self.write_log("busy 503")
        finally:
            self.shutdown_request(request)

    def accepted_hosts(self) -> frozenset[str]:
        """The `Host` values a request may carry: this port on loopback, by either name."""
        port = self.server_address[1]
        return frozenset({f"{LOOPBACK_HOST}:{port}", f"localhost:{port}"})

    def write_log(self, line: str) -> None:
        """One line on the log stream, whole, whichever request thread writes it."""
        with self.log_lock:
            self.log.write(line + "\n")
            self.log.flush()

    def handle_error(self, request: object, client_address: object) -> None:
        """Log an unexpected exception's type name only; its message may carry content."""
        self.write_log(error_line(sys.exc_info()[1]))


def error_line(error: BaseException | None) -> str:
    """The log line for an exception a request met: its type name only.

    A client that went away (a reset, a broken pipe, an abort) is an expected event, not
    a fault, so it reads `client gone <type>`, apart from every other `error <type>`. The
    relay's `rl_serving.error_line` is a copy of this function, kept because the relay's
    folder is not on the store's import path: change the two together.
    """
    kind = "client gone" if isinstance(error, ConnectionError) else "error"
    return f"{kind} {type(error).__name__}"


class StoreHandler(store_deadline.DeadlineHandler):
    """One request, its headers under the deadline: check, route, and answer JSON."""

    #: Set on the connection by `StreamRequestHandler.setup`, so every read times out.
    timeout = REQUEST_TIMEOUT_S
    #: The `Server` header: the store's name, never the Python version.
    server_version = "listensmith-store"
    sys_version = ""

    def version_string(self) -> str:
        """The `Server` header's value, without the space the base class joins with."""
        return self.server_version

    def store(self) -> StoreServer:
        """The server this request arrived on."""
        return cast(StoreServer, self.server)

    def route(self) -> str:
        """The request's path without its query or fragment, which are never routed or logged.

        A plain split rather than `urlsplit`, which raises on a target such as `//[x`.
        """
        target: str = getattr(self, "path", "")
        return target.partition("?")[0].partition("#")[0]

    def is_origin_form(self) -> bool:
        """True for a target starting with exactly one `/`; anything else answers 400.

        Read from the request line, because the base class rewrites a leading `//` in
        `self.path` to one `/`, which would route `//evil/1/submit-listens`.
        """
        words = self.requestline.split()
        target = words[1] if len(words) > 1 else ""
        if target.startswith("/") and not target.startswith("//"):
            return True
        self.answer_error(HTTPStatus.BAD_REQUEST, "the target must be an absolute path")
        return False

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        """Method, a known route or `<other>`, and status on the log; never a header or body."""
        command = getattr(self, "command", None)
        method = command if command in _LOGGED_METHODS else _OTHER_METHOD
        route = self.route()
        logged = route if route in _LOGGED_ROUTES else _OTHER_ROUTE
        self.store().write_log(f"{method} {logged} {code}")

    def log_error(self, format: str, *args: object) -> None:  # noqa: A002 - the base class's name
        """Nothing: the base class's messages can quote the raw request line."""

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - the base class's name
        """Nothing beyond `log_request`'s line, which never holds a header or body."""

    def send_json(self, status: int, payload: object, *, close: bool = False) -> None:
        """Answer `status` with `payload` as JSON and the headers every answer carries."""
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", _JSON)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        if close:
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        self.wfile.write(data)

    def parse_request(self) -> bool:
        """The base class's parse, with a two-word (HTTP/0.9) request line refused as 400.

        Refused first, on any Python: 3.12's parse serves a two-word GET as HTTP/0.9,
        awaiting headers the client never sends, and 3.14's serves it headerless.
        """
        raw = cast(bytes, self.raw_requestline)  # typeshed omits this attribute
        if len(str(raw, "iso-8859-1").split()) != _HTTP_0_9_WORDS:
            return super().parse_request()
        self.reader.lift()  # no headers follow, and the answer keeps the full timeout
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
        self.send_json(
            code, {"code": code, "error": HTTPStatus(code).phrase.lower()}, close=True
        )

    def answer_error(
        self, status: HTTPStatus, error: str, *, close: bool = False
    ) -> None:
        """A ListenBrainz-style error body: the code and a fixed message."""
        self.send_json(status, {"code": int(status), "error": error}, close=close)

    def host_is_loopback(self) -> bool:
        """True for this server's own origin; anything else answers 403 (DNS rebinding)."""
        if self.headers.get("Host", "") in self.store().accepted_hosts():
            return True
        self.answer_error(
            HTTPStatus.FORBIDDEN, "host is not this server's loopback origin"
        )
        return False

    def authorization(self) -> str:
        """The `Authorization` value both token checks read, one rule for both.

        Stripped of the optional whitespace (spaces and tabs) HTTP allows around a field
        value, and nothing more: the token itself follows exactly one space after
        `Token`. The shape gate in `read_body` and `token_is_valid` both read this, so
        a header is never valid on one path and refused on the other.
        """
        return self.headers.get("Authorization", "").strip(_FIELD_WHITESPACE)

    def token_is_valid(self) -> bool:
        """True when `Authorization` carries the store's token, compared in constant time."""
        header = self.authorization()
        if not header.startswith(_TOKEN_PREFIX):
            return False
        given = header[len(_TOKEN_PREFIX) :]
        # Header text is decoded as Latin-1, so every character encodes; compare_digest
        # takes bytes here because it raises on a non-ASCII str.
        return hmac.compare_digest(given.encode("latin-1"), self.store().token)

    def dispatch(self, routes: dict[str, Callable[[], None]]) -> None:
        """Run the route for this path, 405 for another method's path, and 404 for the rest."""
        if not (self.is_origin_form() and self.host_is_loopback()):
            return
        path = self.route()
        if path in routes:
            routes[path]()
        elif path in (SUBMIT_PATH, VALIDATE_PATH):
            self.answer_error(HTTPStatus.METHOD_NOT_ALLOWED, "method not allowed")
        else:
            self.answer_error(HTTPStatus.NOT_FOUND, "no such path")

    def do_GET(self) -> None:  # noqa: N802 - the base class's dispatch name
        """GET: the token check."""
        self.dispatch({VALIDATE_PATH: self.validate_token})

    def do_POST(self) -> None:  # noqa: N802 - the base class's dispatch name
        """POST: a submission."""
        self.dispatch({SUBMIT_PATH: self.submit_listens})

    def refuse_method(self) -> None:
        """Any method but GET and POST: 405 on every path, after the host check."""
        self.dispatch({})

    def __getattr__(self, name: str) -> Callable[[], None]:
        """Route every other `do_<METHOD>` the base class looks up to `refuse_method`."""
        if name.startswith("do_"):
            return self.refuse_method
        raise AttributeError(name)

    def validate_token(self) -> None:
        """200 either way, as ListenBrainz answers, with `valid` saying which."""
        valid = self.token_is_valid()
        message = "Token valid." if valid else "Token invalid."
        self.send_json(HTTPStatus.OK, {"code": 200, "message": message, "valid": valid})

    def read_body(self) -> bytes | None:
        """The body, or None after answering a length that is missing, bad, or over the cap.

        The cap is checked before a byte is read. Under an `Authorization` header with
        the token's shape, the body is read before the token is checked, so a client
        with a wrong token reliably receives its 401 rather than a connection reset over
        unread bytes; under any other header, or none, the answer is 401 and the
        connection closes with the body unread.
        """
        # The connection closes after every refusal here: an unread body, or a chunked
        # one with no length, must never parse as a second request.
        if self.headers.get("Transfer-Encoding") is not None:
            # Never decoded, and never read beside a Content-Length: the two together
            # are how a request is smuggled past a proxy that frames it the other way.
            self.answer_error(
                HTTPStatus.BAD_REQUEST, "Transfer-Encoding is not accepted", close=True
            )
            return None
        lengths = self.headers.get_all("Content-Length") or []
        if len(lengths) != 1 or _LENGTH.fullmatch(lengths[0]) is None:
            self.answer_error(
                HTTPStatus.BAD_REQUEST,
                "a numeric Content-Length is required",
                close=True,
            )
            return None
        digits = lengths[0]
        if len(digits) > _MAX_LENGTH_DIGITS or int(digits) > MAX_BODY_BYTES:
            self.answer_error(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "body too large", close=True
            )
            return None
        if _TOKEN_SHAPE.fullmatch(self.authorization()) is None:
            # No client of this store sends such a header, so no reliable 401 is owed:
            # refuse before reading, so a stranger cannot make the server read a body.
            self.answer_error(
                HTTPStatus.UNAUTHORIZED, "missing or invalid token", close=True
            )
            return None
        size = int(digits)
        body = self.rfile.read(size)
        if len(body) != size:
            self.answer_error(
                HTTPStatus.BAD_REQUEST,
                "body shorter than its Content-Length",
                close=True,
            )
            return None
        return body

    def submit_listens(self) -> None:
        """Read, authenticate, then ingest one body; 503 when the store fails."""
        body = self.read_body()
        if body is None:
            return
        if not self.token_is_valid():
            self.answer_error(HTTPStatus.UNAUTHORIZED, "missing or invalid token")
            return
        try:
            result = self.ingest(body)
        except _STORE_FAILURES as error:
            self.store().write_log(f"error {type(error).__name__}")
            self.answer_error(HTTPStatus.SERVICE_UNAVAILABLE, "store unavailable")
            return
        self.answer_result(result)

    def ingest(self, body: bytes) -> store_ingest.IngestResult:
        """Ingest `body` on a connection opened for this request alone."""
        server = self.store()
        with closing(store_db.connect(server.database)) as conn:
            return store_ingest.ingest(
                conn, body, now=int(server.clock()), registry=server.registry
            )

    def answer_result(self, result: store_ingest.IngestResult) -> None:
        """400 with the findings for a refused body, else 200 with the counts."""
        if result.refused:
            findings = [{"path": f.path, "message": f.message} for f in result.findings]
            self.send_json(
                HTTPStatus.BAD_REQUEST,
                {"code": 400, "error": "invalid listen record", "findings": findings},
            )
            return
        self.send_json(
            HTTPStatus.OK,
            {
                "status": "ok",
                "accepted": result.accepted,
                "repeats": result.repeats,
                "conflicts": result.conflicts,
            },
        )


def make_server(
    *,
    port: int,
    token: str,
    database: Path,
    log: TextIO,
    clock: Callable[[], float] = time.time,
) -> StoreServer:
    """Open the store once, so any migration runs now, then bind the server."""
    store_db.open_store(database).close()
    return StoreServer(port, token=token, database=database, log=log, clock=clock)


def stop_on_signal(server: StoreServer) -> Callable[[int, FrameType | None], None]:
    """A signal handler that shuts `server` down from a helper thread.

    `shutdown` waits for `serve_forever` to return, and the handler runs on the thread
    serving, so calling it there would wait forever.
    """

    def handler(_signum: int, _frame: FrameType | None) -> None:
        threading.Thread(target=server.shutdown, daemon=True).start()

    return handler


def serve_until_stopped(server: StoreServer, *, out: TextIO) -> int:
    """Serve until SIGTERM or SIGINT, then close the socket and restore the handlers."""
    handler = stop_on_signal(server)
    previous = {number: signal.signal(number, handler) for number in _STOP_SIGNALS}
    try:
        out.write(
            f"listensmith store: listening on {LOOPBACK_HOST}:{server.server_address[1]}\n"
        )
        out.flush()
        server.serve_forever(poll_interval=_POLL_INTERVAL_S)
    finally:
        server.server_close()
        for number, old in previous.items():
            signal.signal(number, old)
    return 0
