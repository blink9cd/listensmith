"""`store_server`: the loopback submit endpoint, its token check, and its answers.

Each test starts a real server on port 0 on a daemon thread, and
talks to it over a socket. The token is invented per test, the store lives in a
temporary folder, and the log stream is a `StringIO` the tests read back to prove no
token, listen content, or finding message reaches it.
"""

from __future__ import annotations

import http.client
import io
import json
import secrets
import signal
import socket
import sqlite3
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_fixtures as fixtures  # noqa: E402 - the suite's bootstrap
from _store_fixtures import PLAY_A, PLAY_B  # noqa: E402
import store_db  # noqa: E402 - on sys.path once fixtures is imported
import store_ingest  # noqa: E402 - on sys.path once fixtures is imported
import store_server  # noqa: E402 - on sys.path once fixtures is imported

#: An invented artist the log stream must never show.
ARTIST = "The Quiet Semaphores"
#: A short poll, so each test's shutdown returns quickly.
POLL_S = 0.02
SAMPLE = fixtures.record(fixtures.listen(play_id=PLAY_A, artist=ARTIST))


class ServerCase(unittest.TestCase):
    """A running server with a fresh token, store, and log stream per test."""

    def setUp(self) -> None:
        self.token = secrets.token_hex(32)
        self.database = fixtures.store_path(self)
        self.log = io.StringIO()
        self.server = store_server.make_server(
            port=0,
            token=self.token,
            database=self.database,
            log=self.log,
            clock=lambda: fixtures.NOW,
        )
        self.port = self.server.server_address[1]
        thread = threading.Thread(
            target=self.server.serve_forever, args=(POLL_S,), daemon=True
        )
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(
        self,
        method: str,
        path: str,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], dict[str, object]]:
        """One request; answers the status, the headers, and the JSON body."""
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(connection.close)
        sent = {"Host": f"127.0.0.1:{self.port}"}
        sent.update(headers or {})
        connection.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        for name, value in sent.items():
            connection.putheader(name, value)
        if body is not None and "Content-Length" not in sent:
            connection.putheader("Content-Length", str(len(body)))
        connection.endheaders(body)
        response = connection.getresponse()
        payload = json.loads(response.read().decode("utf-8"))
        return response.status, dict(response.getheaders()), payload

    def submit(
        self, body: bytes, token: str | None = None, **headers: str
    ) -> tuple[int, dict[str, object]]:
        """POST `body` to the submit path with the server's token unless one is given."""
        sent = dict(headers)
        sent["Authorization"] = f"Token {self.token if token is None else token}"
        status, _, payload = self.call("POST", store_server.SUBMIT_PATH, body, sent)
        return status, payload

    def stored(self) -> int:
        """The number of submissions the store holds."""
        conn = store_db.connect(self.database)
        self.addCleanup(conn.close)
        return int(conn.execute("SELECT count(*) FROM submissions").fetchone()[0])

    def patch_ingest(self, error: Exception) -> None:
        """Make `ingest` raise `error`, restored when the test ends."""

        def failing(*_args: object, **_kwargs: object) -> store_ingest.IngestResult:
            raise error

        original = store_server.store_ingest.ingest
        store_server.store_ingest.ingest = failing  # type: ignore[assignment]
        self.addCleanup(setattr, store_server.store_ingest, "ingest", original)

    def tearDown(self) -> None:
        """No secret or content ever reaches the log stream, whatever the test did."""
        text = self.log.getvalue()
        self.assertNotIn(self.token, text)
        self.assertNotIn(ARTIST, text)
        self.assertNotIn(store_ingest.PLAYING_NOW_MESSAGE, text)


class SubmitTest(ServerCase):
    """POST /1/submit-listens: stored, repeated, refused, or unavailable."""

    def test_a_valid_sample_is_stored(self) -> None:
        status, payload = self.submit(SAMPLE)
        self.assertEqual(status, 200)
        self.assertEqual(
            payload, {"status": "ok", "accepted": 1, "repeats": 0, "conflicts": 0}
        )
        self.assertEqual(self.stored(), 1)

    def test_a_resend_is_a_repeat(self) -> None:
        self.submit(SAMPLE)
        status, payload = self.submit(SAMPLE)
        self.assertEqual((status, payload["accepted"], payload["repeats"]), (200, 0, 1))
        self.assertEqual(self.stored(), 1)

    def test_no_token_is_401_and_nothing_stored(self) -> None:
        status, _, payload = self.call("POST", store_server.SUBMIT_PATH, SAMPLE)
        self.assertEqual(status, 401)
        self.assertEqual(payload, {"code": 401, "error": "missing or invalid token"})
        self.assertEqual(self.stored(), 0)

    def test_a_wrong_token_is_401_and_nothing_stored(self) -> None:
        status, _ = self.submit(SAMPLE, token="f" * 64)
        self.assertEqual(status, 401)
        self.assertEqual(self.stored(), 0)

    def test_a_non_ascii_token_is_401_not_an_error(self) -> None:
        status, _ = self.submit(SAMPLE, token="é" * 64)
        self.assertEqual(status, 401)

    def test_a_scheme_other_than_token_is_401(self) -> None:
        headers = {"Authorization": f"Bearer {self.token}"}
        status, _, _ = self.call("POST", store_server.SUBMIT_PATH, SAMPLE, headers)
        self.assertEqual(status, 401)

    def test_duplicate_authorization_headers_are_401(self) -> None:
        request = (
            f"POST {store_server.SUBMIT_PATH} HTTP/1.0\r\n"
            f"Host: 127.0.0.1:{self.port}\r\n"
            f"Authorization: Token {self.token}\r\n"
            f"Authorization: Token {self.token}\r\n"
            f"Content-Length: {len(SAMPLE)}\r\n\r\n"
        ).encode("ascii") + SAMPLE
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
            sock.sendall(request)
            chunks: list[bytes] = []
            while chunk := sock.recv(4096):
                chunks.append(chunk)
        self.assertIn(b" 401 ", b"".join(chunks).split(b"\r\n")[0])
        self.assertEqual(self.stored(), 0)

    def test_a_foreign_listen_is_accepted_with_200(self) -> None:
        foreign: dict[str, object] = {
            "listened_at": 1793000000,
            "track_metadata": {
                "artist_name": ARTIST,
                "track_name": "Harbor Lights at Noon",
                "additional_info": {"media_player": "Navidrome"},
            },
        }
        status, payload = self.submit(fixtures.record(foreign, listen_type="single"))
        self.assertEqual(status, 200)
        self.assertEqual(
            payload, {"status": "ok", "accepted": 1, "repeats": 0, "conflicts": 0}
        )
        self.assertEqual(self.stored(), 1)

    def test_an_invalid_listen_is_400_with_findings(self) -> None:
        invalid = fixtures.listen(play_id=PLAY_B, artist=ARTIST)
        metadata = invalid["track_metadata"]
        assert isinstance(metadata, dict)
        del metadata["track_name"]
        status, payload = self.submit(fixtures.record(invalid))
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"], "invalid listen record")
        findings = payload["findings"]
        assert isinstance(findings, list)
        self.assertTrue(
            any(
                f["path"] == "payload/0/track_metadata"
                and "track_name" in str(f["message"])
                for f in findings
            )
        )
        self.assertEqual(self.stored(), 0)

    def test_playing_now_is_400(self) -> None:
        body = fixtures.record(
            fixtures.listen(play_id=PLAY_A), listen_type="playing_now"
        )
        status, payload = self.submit(body)
        self.assertEqual((status, payload["code"]), (400, 400))

    def test_a_length_over_the_cap_is_413_without_the_body(self) -> None:
        headers = {"Content-Length": str(store_server.MAX_BODY_BYTES + 1)}
        status, _, payload = self.call(
            "POST",
            store_server.SUBMIT_PATH,
            None,
            {**headers, "Authorization": f"Token {self.token}"},
        )
        self.assertEqual((status, payload["code"]), (413, 413))

    def test_a_missing_length_is_400(self) -> None:
        status, _, payload = self.call(
            "POST", store_server.SUBMIT_PATH, None, {"Authorization": "Token x"}
        )
        self.assertEqual((status, payload["code"]), (400, 400))

    def test_a_non_numeric_length_is_400(self) -> None:
        for value in ("ten", "-5", "1_0", "+5"):
            with self.subTest(length=value):
                status, _ = self.submit(b"", **{"Content-Length": value})
                self.assertEqual(status, 400)

    def test_a_body_shorter_than_its_length_is_400(self) -> None:
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as sock:
            sock.sendall(
                b"POST /1/submit-listens HTTP/1.0\r\n"
                + f"Host: 127.0.0.1:{self.port}\r\n".encode()
                + f"Authorization: Token {self.token}\r\n".encode()
                + b"Content-Length: 100\r\n\r\n{}"
            )
            sock.shutdown(socket.SHUT_WR)
            answer = sock.makefile("rb").read()
        self.assertTrue(answer.startswith(b"HTTP/1.0 400"), answer[:40])

    def test_a_store_error_is_503_and_logs_only_the_type(self) -> None:
        self.patch_ingest(store_db.StoreError("store setting carries " + ARTIST))
        status, payload = self.submit(SAMPLE)
        self.assertEqual(status, 503)
        self.assertEqual(payload, {"code": 503, "error": "store unavailable"})
        self.assertIn("StoreError", self.log.getvalue())

    def test_a_sqlite_error_is_503(self) -> None:
        self.patch_ingest(sqlite3.OperationalError("disk I/O error"))
        status, _ = self.submit(SAMPLE)
        self.assertEqual(status, 503)
        self.assertIn("OperationalError", self.log.getvalue())
        self.assertNotIn("disk I/O error", self.log.getvalue())


class ValidateTokenTest(ServerCase):
    """GET /1/validate-token answers 200 either way, as ListenBrainz does."""

    def test_a_valid_token(self) -> None:
        headers = {"Authorization": f"Token {self.token}"}
        status, _, payload = self.call("GET", store_server.VALIDATE_PATH, None, headers)
        self.assertEqual(status, 200)
        self.assertEqual(
            payload, {"code": 200, "message": "Token valid.", "valid": True}
        )

    def test_an_invalid_token(self) -> None:
        headers = {"Authorization": "Token " + "e" * 64}
        status, _, payload = self.call("GET", store_server.VALIDATE_PATH, None, headers)
        self.assertEqual(status, 200)
        self.assertEqual(
            payload, {"code": 200, "message": "Token invalid.", "valid": False}
        )

    def test_a_query_string_is_ignored(self) -> None:
        headers = {"Authorization": f"Token {self.token}"}
        path = store_server.VALIDATE_PATH + "?token=" + self.token
        status, _, payload = self.call("GET", path, None, headers)
        self.assertEqual((status, payload["valid"]), (200, True))


class RoutingTest(ServerCase):
    """Host check, unknown paths and methods, and the headers on every answer."""

    def test_a_foreign_host_is_403(self) -> None:
        for method in ("GET", "POST"):
            with self.subTest(method=method):
                status, _, payload = self.call(
                    method, store_server.SUBMIT_PATH, None, {"Host": "example.invalid"}
                )
                self.assertEqual((status, payload["code"]), (403, 403))

    def test_localhost_is_accepted(self) -> None:
        headers = {"Host": f"localhost:{self.port}"}
        status, _, _ = self.call("GET", store_server.VALIDATE_PATH, None, headers)
        self.assertEqual(status, 200)

    def test_accepted_hosts(self) -> None:
        self.assertEqual(
            self.server.accepted_hosts(),
            frozenset({f"127.0.0.1:{self.port}", f"localhost:{self.port}"}),
        )

    def test_the_server_binds_loopback_only(self) -> None:
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_an_unknown_path_is_404(self) -> None:
        for method in ("GET", "POST"):
            with self.subTest(method=method):
                status, _, _ = self.call(method, "/1/user/listens")
                self.assertEqual(status, 404)

    def test_the_wrong_method_on_a_known_path_is_405(self) -> None:
        cases = (
            ("GET", store_server.SUBMIT_PATH),
            ("POST", store_server.VALIDATE_PATH),
        )
        for method, path in cases:
            with self.subTest(method=method):
                status, _, _ = self.call(method, path)
                self.assertEqual(status, 405)

    def test_any_other_method_is_405(self) -> None:
        for method in ("PUT", "DELETE", "PATCH", "BREW"):
            with self.subTest(method=method):
                status, _, payload = self.call(method, store_server.SUBMIT_PATH)
                self.assertEqual((status, payload["code"]), (405, 405))

    def test_a_malformed_request_gets_json(self) -> None:
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as sock:
            sock.sendall(b"GET /x HTTP/9.9\r\n\r\n")
            answer = sock.makefile("rb").read()
        head, _, body = answer.partition(b"\r\n\r\n")
        self.assertIn(b"application/json", head)
        self.assertEqual(json.loads(body)["code"], 505)

    def test_every_answer_carries_the_safety_headers(self) -> None:
        _, headers, _ = self.call("GET", "/nowhere")
        self.assertEqual(headers["Content-Type"], "application/json")
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(headers["Cache-Control"], "no-store")

    def test_the_log_shows_method_path_and_status(self) -> None:
        self.submit(SAMPLE)
        self.assertIn(f"POST {store_server.SUBMIT_PATH} 200", self.log.getvalue())

    def test_every_socket_read_has_a_timeout(self) -> None:
        self.assertEqual(
            store_server.StoreHandler.timeout, store_server.REQUEST_TIMEOUT_S
        )

    def test_an_unexpected_error_logs_only_its_type(self) -> None:
        self.patch_ingest(RuntimeError("carries " + ARTIST))
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as sock:
            sock.sendall(self.request_bytes())
            sock.shutdown(socket.SHUT_WR)
            sock.makefile("rb").read()
        self.assertIn("RuntimeError", self.log.getvalue())

    def test_a_non_connection_error_is_logged_as_an_error(self) -> None:
        self.patch_ingest(RuntimeError("carries " + ARTIST))
        self.send_and_drain()
        self.assertIn("error RuntimeError", self.log.getvalue().splitlines())

    def test_a_reset_is_logged_as_a_client_gone(self) -> None:
        self.patch_ingest(ConnectionResetError("carries " + ARTIST))
        self.send_and_drain()
        lines = self.log.getvalue().splitlines()
        self.assertIn("client gone ConnectionResetError", lines)
        self.assertNotIn("error ConnectionResetError", lines)

    def send_and_drain(self) -> None:
        """Send one valid submit, then read until the server closes the connection."""
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as sock:
            sock.sendall(self.request_bytes())
            sock.shutdown(socket.SHUT_WR)
            sock.makefile("rb").read()

    def request_bytes(self) -> bytes:
        """A whole valid submit request, as raw bytes."""
        return (
            b"POST /1/submit-listens HTTP/1.0\r\n"
            + f"Host: 127.0.0.1:{self.port}\r\n".encode()
            + f"Authorization: Token {self.token}\r\n".encode()
            + f"Content-Length: {len(SAMPLE)}\r\n\r\n".encode()
            + SAMPLE
        )


class LimitsTest(unittest.TestCase):
    """The pinned limits."""

    def test_the_body_cap_follows_the_listen_cap(self) -> None:
        self.assertEqual(store_server.MAX_LISTENS_PER_REQUEST, 1000)
        self.assertEqual(
            store_server.MAX_BODY_BYTES,
            1000 * store_server.contract.MAX_LISTEN_SIZE + 64 * 1024,
        )


class _FlushSignal(io.StringIO):
    """An output stream that sets an event on each flush, so a test knows a line is out."""

    def __init__(self) -> None:
        super().__init__()
        self.flushed = threading.Event()

    def flush(self) -> None:
        super().flush()
        self.flushed.set()


class ServeUntilStoppedTest(unittest.TestCase):
    """`serve_until_stopped` prints its line, stops on a signal, and restores handlers."""

    def test_a_signal_stops_it_and_it_returns_zero(self) -> None:
        server = store_server.make_server(
            port=0,
            token="a" * 64,
            database=fixtures.store_path(self),
            log=io.StringIO(),
        )
        out = _FlushSignal()
        before = signal.getsignal(signal.SIGINT)

        def interrupt() -> None:
            out.flushed.wait(timeout=10)
            signal.raise_signal(signal.SIGINT)

        threading.Thread(target=interrupt, daemon=True).start()
        self.assertEqual(store_server.serve_until_stopped(server, out=out), 0)
        port = server.server_address[1]
        self.assertEqual(
            out.getvalue(), f"listensmith store: listening on 127.0.0.1:{port}\n"
        )
        self.assertIs(signal.getsignal(signal.SIGINT), before)
        self.assertEqual(server.socket.fileno(), -1)


class MakeServerTest(unittest.TestCase):
    """`make_server` opens the store once, so migration happens at start."""

    def test_the_store_exists_before_any_request(self) -> None:
        database = fixtures.store_path(self)
        server = store_server.make_server(
            port=0, token="a" * 64, database=database, log=io.StringIO()
        )
        self.addCleanup(server.server_close)
        conn = store_db.connect(database)
        self.addCleanup(conn.close)
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        self.assertEqual(version, store_db.SCHEMA_VERSION)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
