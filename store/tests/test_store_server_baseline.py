"""`store_server`: the loopback `POST /1/submit-baseline` endpoint."""

from __future__ import annotations

import json
import sqlite3
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_fixtures as fixtures  # noqa: E402, F401 - the suite's bootstrap
import store_db  # noqa: E402 - on sys.path once fixtures is imported
import store_server  # noqa: E402 - on sys.path once fixtures is imported
from test_store_server import ARTIST, ServerCase  # noqa: E402 - shared server harness

#: Invented track title that must never reach the server log.
TRACK = "Signal Over Copper"

BASELINE: dict[str, object] = {
    "baseline_type": "play_counts",
    "captured_at": fixtures.NOW,
    "submission_client": "play_count_baseline",
    "submission_client_version": "0.1.0",
    "tracks": [
        {
            "artist_name": ARTIST,
            "track_name": TRACK,
            "ls_persistent_id": "0A1B2C3D4E5F6071",
            "play_count": 7,
        }
    ],
}
BASELINE_BODY = json.dumps(BASELINE).encode("utf-8")


class SubmitBaselineTest(ServerCase):
    """POST /1/submit-baseline: stored, deduplicated, refused, or unavailable."""

    def submit_baseline(
        self, body: bytes, token: str | None = None, **headers: str
    ) -> tuple[int, dict[str, object]]:
        """POST `body` to the baseline endpoint with the server's token unless given."""
        sent = dict(headers)
        sent["Authorization"] = f"Token {self.token if token is None else token}"
        status, _, payload = self.call(
            "POST", store_server.SUBMIT_BASELINE_PATH, body, sent
        )
        return status, payload

    def baselines_count(self) -> int:
        """The number of rows held in the `baselines` table."""
        conn = store_db.connect(self.database)
        self.addCleanup(conn.close)
        return int(conn.execute("SELECT count(*) FROM baselines").fetchone()[0])

    def test_post_baseline_loads_and_deduplicates(self) -> None:
        status, payload = self.submit_baseline(BASELINE_BODY)
        self.assertEqual(status, 200)
        self.assertEqual(payload, {"status": "ok", "result": "loaded"})

        status, payload = self.submit_baseline(BASELINE_BODY)
        self.assertEqual(status, 200)
        self.assertEqual(payload, {"status": "ok", "result": "already held"})
        self.assertEqual(self.baselines_count(), 1)

    def test_post_baseline_rejects_bad_token(self) -> None:
        status, _, payload = self.call(
            "POST", store_server.SUBMIT_BASELINE_PATH, BASELINE_BODY
        )
        self.assertEqual(status, 401)
        self.assertEqual(payload, {"code": 401, "error": "missing or invalid token"})

        status, payload = self.submit_baseline(BASELINE_BODY, token="f" * 64)
        self.assertEqual(status, 401)
        self.assertEqual(payload, {"code": 401, "error": "missing or invalid token"})
        self.assertEqual(self.baselines_count(), 0)

    def test_post_baseline_rejects_invalid_schema(self) -> None:
        missing_tracks = dict(BASELINE)
        del missing_tracks["tracks"]
        body = json.dumps(missing_tracks).encode("utf-8")
        status, payload = self.submit_baseline(body)
        self.assertEqual(status, 400)
        self.assertEqual(payload["code"], 400)
        self.assertEqual(payload["error"], "invalid baseline")
        findings = payload["findings"]
        self.assertIsInstance(findings, list)
        assert isinstance(findings, list)
        self.assertGreater(len(findings), 0)
        self.assertIn("path", findings[0])
        self.assertIn("message", findings[0])
        self.assertEqual(self.baselines_count(), 0)

    def test_get_submit_baseline_returns_405(self) -> None:
        status, _, payload = self.call("GET", store_server.SUBMIT_BASELINE_PATH)
        self.assertEqual(status, 405)
        self.assertEqual(payload["code"], 405)

    def test_post_baseline_logs_route_not_content(self) -> None:
        status, _ = self.submit_baseline(BASELINE_BODY)
        self.assertEqual(status, 200)
        log = self.log.getvalue()
        self.assertIn(f"POST {store_server.SUBMIT_BASELINE_PATH} 200", log)
        self.assertNotIn(ARTIST, log)
        self.assertNotIn(TRACK, log)

    def test_post_baseline_store_error_returns_503(self) -> None:
        for error, name in (
            (store_db.StoreError("store detail " + TRACK), "StoreError"),
            (sqlite3.OperationalError("disk I/O " + TRACK), "OperationalError"),
        ):
            with self.subTest(error=name):
                with mock.patch.object(
                    store_server.store_import, "load_baseline", side_effect=error
                ):
                    status, payload = self.submit_baseline(BASELINE_BODY)
                self.assertEqual(status, 503)
                self.assertEqual(payload, {"code": 503, "error": "store unavailable"})
                log = self.log.getvalue()
                self.assertIn(f"error {name}", log)
                self.assertNotIn(TRACK, log)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
