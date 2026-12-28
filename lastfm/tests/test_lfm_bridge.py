"""Unit tests for `lfm_bridge`: outbound Last.fm and ListenBrainz scrobbler."""

from __future__ import annotations

import contextlib
import http.client
import json
import os
import stat
import sys
import tempfile
import unittest
from collections.abc import Mapping
from pathlib import Path

_SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import lfm_libs  # noqa: E402, F401 - bootstraps store, insights, contract, utilities
import atomic_write  # noqa: E402
import contract  # noqa: E402
import lfm_bridge  # noqa: E402
import store_db  # noqa: E402
import store_ingest  # noqa: E402

_DUMMY_LFM = lfm_bridge.LastfmCredentials(
    api_key="<dummy-lfm-key>",
    api_secret="<dummy-lfm-secret>",
    session_key="<dummy-lfm-session>",
)
_DUMMY_LB = lfm_bridge.ListenBrainzCredentials(
    token="<dummy-lb-token>",
)


def _listen_item(
    idx: int,
    listened_at: int,
    *,
    artist: str,
    track: str,
    played_ms: int,
    uuid_prefix: str,
    album: str | None = None,
) -> dict[str, object]:
    meta: dict[str, object] = {
        "artist_name": artist,
        "track_name": track,
        "additional_info": {
            "submission_client": "scrobbler",
            "submission_client_version": "0.1.0",
            "ls_play_id": f"{uuid_prefix}-2222-4333-8444-{idx:012d}",
            "duration_ms": 200000,
            "duration_played_ms": played_ms,
        },
    }
    if album is not None:
        meta["release_name"] = album
    return {"listened_at": listened_at, "track_metadata": meta}


def _seed_store(db_path: Path, count: int, *, skipped: int = 0) -> None:
    """Populate `db_path` with `count` counted plays and `skipped` uncounted plays."""
    base_ts = 1742000000
    payload = [
        _listen_item(
            i,
            base_ts + i * 60,
            artist=f"Artist {i % 5}",
            track=f"Track {i}",
            played_ms=180000,
            uuid_prefix="11111111",
            album=f"Album {i % 3}" if i % 2 == 0 else None,
        )
        for i in range(count)
    ] + [
        _listen_item(
            i,
            base_ts + (count + i) * 60,
            artist="Skip Artist",
            track=f"Skipped {i}",
            played_ms=10000,
            uuid_prefix="22222222",
        )
        for i in range(skipped)
    ]
    record: dict[str, object] = {"listen_type": "import", "payload": payload}
    body = json.dumps(record).encode("utf-8")
    with contextlib.closing(store_db.open_store(db_path)) as conn:
        res = store_ingest.ingest_decoded(
            conn,
            body,
            record,
            now=base_ts + (count + skipped + 10) * 60,
            registry=contract.load_registry(),
        )
        assert res.accepted == count + skipped


class SyncBridgeTest(unittest.TestCase):
    """End-to-end sync behavior with fake HTTP sender and sleeper."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db_path = self.root / "listens.sqlite3"
        self.state_path = self.root / "bridge_state.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_requires_at_least_one_target_and_valid_retries(self) -> None:
        with self.assertRaises(ValueError):
            lfm_bridge.sync_bridge(self.db_path, self.state_path)
        with self.assertRaises(ValueError):
            lfm_bridge.sync_bridge(
                self.db_path, self.state_path, lastfm_creds=_DUMMY_LFM, max_retries=0
            )
        with self.assertRaises(ValueError):
            lfm_bridge.ListenBrainzCredentials(
                token="demo", endpoint="http://insecure.example/1/submit-listens"
            )
        for bad_kw in (
            {"timeout_s": float("nan")},
            {"timeout_s": 0.0},
            {"sleep_s": -0.1},
            {"sleep_s": float("inf")},
        ):
            with self.assertRaises(ValueError):
                lfm_bridge.sync_bridge(
                    self.db_path,
                    self.state_path,
                    lastfm_creds=_DUMMY_LFM,
                    **bad_kw,  # type: ignore[arg-type]
                )

    def test_dry_run_counts_only_counted_plays_and_respects_since(self) -> None:
        _seed_store(self.db_path, count=4, skipped=2)
        called: list[str] = []

        def fake_sender(
            url: str, body: bytes, headers: Mapping[str, str], timeout_s: float
        ) -> tuple[int, bytes]:
            called.append(url)
            return 200, b"{}"

        result = lfm_bridge.sync_bridge(
            self.db_path,
            self.state_path,
            lastfm_creds=_DUMMY_LFM,
            lb_creds=_DUMMY_LB,
            dry_run=True,
            since=1742000120,
            sender=fake_sender,
            sleeper=lambda _: None,
        )
        self.assertTrue(result.dry_run)
        self.assertEqual(called, [])
        self.assertFalse(self.state_path.exists())
        # Plays at +0, +60 excluded by since=+120; +120 and +180 included.
        self.assertEqual(
            result.targets,
            (
                lfm_bridge.BridgeTargetResult("lastfm", 2, 0, 0, ()),
                lfm_bridge.BridgeTargetResult("listenbrainz", 2, 0, 0, ()),
            ),
        )
        as_dict = result.to_dict()
        self.assertTrue(as_dict["dry_run"])
        self.assertEqual(len(as_dict["targets"]), 2)  # type: ignore[arg-type]

    def test_batching_state_persistence_and_idempotency(self) -> None:
        state_path = self.root / "nested" / "bridge_state.json"
        _seed_store(self.db_path, count=105, skipped=3)
        calls: list[tuple[str, bytes, dict[str, str], float]] = []

        def fake_sender(
            url: str, body: bytes, headers: Mapping[str, str], timeout_s: float
        ) -> tuple[int, bytes]:
            if len(calls) == 1:
                # State is persisted atomically after batch 1 before batch 2 runs.
                self.assertTrue(state_path.exists())
            calls.append((url, body, dict(headers), timeout_s))
            batch_n = body.count(b"artist%5B") or 1
            return 200, f'{{"scrobbles":{{"@attr":{{"accepted":{batch_n}}}}}}}'.encode()

        first = lfm_bridge.sync_bridge(
            self.db_path,
            state_path,
            lastfm_creds=_DUMMY_LFM,
            lb_creds=_DUMMY_LB,
            timeout_s=9.5,
            sender=fake_sender,
            sleeper=lambda _: None,
        )
        self.assertFalse(first.dry_run)
        self.assertEqual(
            first.targets,
            (
                lfm_bridge.BridgeTargetResult("lastfm", 105, 105, 0, ()),
                lfm_bridge.BridgeTargetResult("listenbrainz", 105, 105, 0, ()),
            ),
        )
        # 105 plays -> 3 Last.fm batches (50, 50, 5) + 2 LB batches (100, 5).
        lfm_calls = [c for c in calls if c[0] == lfm_bridge.LASTFM_ENDPOINT]
        lb_calls = [c for c in calls if c[0] == lfm_bridge.LISTENBRAINZ_ENDPOINT]
        self.assertEqual(len(lfm_calls), 3)
        self.assertEqual(len(lb_calls), 2)
        self.assertTrue(all(c[3] == 9.5 for c in calls))
        self.assertEqual(lb_calls[0][2]["Authorization"], f"Token {_DUMMY_LB.token}")
        self.assertEqual(len(json.loads(lb_calls[0][1])["payload"]), 100)
        self.assertEqual(len(json.loads(lb_calls[1][1])["payload"]), 5)

        self.assertTrue(state_path.exists())
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(state_path.stat().st_mode), 0o600)

        # Second run is completely idempotent: zero pending, zero HTTP calls.
        calls.clear()
        second = lfm_bridge.sync_bridge(
            self.db_path,
            state_path,
            lastfm_creds=_DUMMY_LFM,
            lb_creds=_DUMMY_LB,
            sender=fake_sender,
            sleeper=lambda _: None,
        )
        self.assertEqual(calls, [])
        for target_res in second.targets:
            self.assertEqual((target_res.pending, target_res.sent), (0, 0))

    def test_retry_queue_recovery_and_backoff_and_secret_redaction(self) -> None:
        # 52 plays -> Last.fm batch 1 (50 plays) + batch 2 (2 plays).
        _seed_store(self.db_path, count=52)
        sleeps: list[float] = []
        attempt_counts = {"lfm_b1": 0, "lfm_b2": 0, "lb": 0}

        def failing_first_batch(
            url: str, body: bytes, headers: Mapping[str, str], timeout_s: float
        ) -> tuple[int, bytes]:
            if url == lfm_bridge.LASTFM_ENDPOINT:
                text = body.decode("utf-8")
                if "Track+0&" in text or "Track%200" in text:
                    attempt_counts["lfm_b1"] += 1
                    if attempt_counts["lfm_b1"] == 1:
                        raise OSError(
                            f"conn reset for {_DUMMY_LFM.api_key} / {_DUMMY_LFM.api_secret}"
                        )
                    err_body = {
                        "error": 9,
                        "message": f"bad sk {_DUMMY_LFM.session_key}",
                    }
                    return 200, json.dumps(err_body).encode("utf-8")
                attempt_counts["lfm_b2"] += 1
                return 200, b'{"scrobbles": {}}'
            attempt_counts["lb"] += 1
            if attempt_counts["lb"] == 1:
                return 503, f"down for {_DUMMY_LB.token}".encode("utf-8")
            return 200, b'{"status": "ok"}'

        first = lfm_bridge.sync_bridge(
            self.db_path,
            self.state_path,
            lastfm_creds=_DUMMY_LFM,
            lb_creds=_DUMMY_LB,
            sleep_s=0.5,
            sender=failing_first_batch,
            sleeper=sleeps.append,
        )
        lfm_res, lb_res = first.targets
        self.assertEqual((lfm_res.sent, lfm_res.queued_retry), (2, 50))
        err_msg = lfm_res.errors[0]
        self.assertNotIn(_DUMMY_LFM.api_key, err_msg)
        self.assertNotIn(_DUMMY_LFM.api_secret, err_msg)
        self.assertNotIn(_DUMMY_LFM.session_key, err_msg)
        self.assertIn("[REDACTED]", err_msg)
        self.assertEqual((lb_res.sent, lb_res.queued_retry, lb_res.errors), (52, 0, ()))
        self.assertEqual(sleeps, [0.5, 1.0, 0.5])

        # Second run retries the 50 queued Last.fm plays even though older than watermark.
        retried_urls: list[str] = []

        def recover_sender(
            url: str, body: bytes, headers: Mapping[str, str], timeout_s: float
        ) -> tuple[int, bytes]:
            retried_urls.append(url)
            return 200, b'{"scrobbles": {}}'

        second = lfm_bridge.sync_bridge(
            self.db_path,
            self.state_path,
            lastfm_creds=_DUMMY_LFM,
            lb_creds=_DUMMY_LB,
            sender=recover_sender,
            sleeper=lambda _: None,
        )
        self.assertEqual(
            second.targets,
            (
                lfm_bridge.BridgeTargetResult("lastfm", 50, 50, 0, ()),
                lfm_bridge.BridgeTargetResult("listenbrainz", 0, 0, 0, ()),
            ),
        )
        self.assertEqual(retried_urls, [lfm_bridge.LASTFM_ENDPOINT])
        saved = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["targets"]["lastfm"]["retry_keys"], [])

    def test_http_error_redacts_listenbrainz_token_and_rejects_bad_lastfm_200(
        self,
    ) -> None:
        _seed_store(self.db_path, count=1)
        lb_attempts = 0
        lfm_attempts = 0
        sleeps: list[float] = []

        def lb_fail_sender(
            url: str, body: bytes, headers: Mapping[str, str], timeout_s: float
        ) -> tuple[int, bytes]:
            nonlocal lb_attempts, lfm_attempts
            if url == lfm_bridge.LASTFM_ENDPOINT:
                lfm_attempts += 1
                return (200, b"OK") if lfm_attempts == 1 else (200, b"[1, 2]")
            lb_attempts += 1
            return 401, f"invalid token {_DUMMY_LB.token}".encode("utf-8")

        res = lfm_bridge.sync_bridge(
            self.db_path,
            self.state_path,
            lastfm_creds=_DUMMY_LFM,
            lb_creds=_DUMMY_LB,
            max_retries=2,
            sleep_s=0.5,
            sender=lb_fail_sender,
            sleeper=sleeps.append,
        )
        lfm_res, lb_res = res.targets
        self.assertEqual((lfm_res.sent, lfm_res.queued_retry), (0, 1))
        self.assertEqual(lfm_attempts, 2)
        self.assertIn("non-object JSON", lfm_res.errors[0])
        self.assertEqual((lb_res.sent, lb_res.queued_retry), (0, 1))
        # Non-429 4xx must not be retried or slept on; Last.fm retried once.
        self.assertEqual(lb_attempts, 1)
        self.assertEqual(sleeps, [0.5])
        self.assertNotIn(_DUMMY_LB.token, lb_res.errors[0])
        self.assertIn("[REDACTED]", lb_res.errors[0])
        saved = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["targets"]["lastfm"]["last_listened_at"], 0)

    def test_retries_429_and_http_exception_and_surfaces_ignored_and_oversize(
        self,
    ) -> None:
        _seed_store(self.db_path, count=1)
        attempts = 0
        sleeps: list[float] = []

        def retry_429_sender(
            url: str, body: bytes, headers: Mapping[str, str], timeout_s: float
        ) -> tuple[int, bytes]:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                return 429, b"rate limited"
            if attempts == 2:
                raise http.client.HTTPException("bad chunk")
            return 200, b'{"scrobbles": {"@attr": {"accepted": "1"}}}'

        res = lfm_bridge.sync_bridge(
            self.db_path,
            self.state_path,
            lastfm_creds=_DUMMY_LFM,
            sleep_s=0.0,
            sender=retry_429_sender,
            sleeper=sleeps.append,
        )
        self.assertEqual(res.targets[0].sent, 1)
        self.assertEqual(attempts, 3)
        self.assertEqual(sleeps, [])

        # All-ignored Last.fm response is non-retryable and does not replay forever.
        self.state_path.unlink()
        ignored_calls = 0
        ignored_sleeps: list[float] = []

        def ignored_sender(*_args: object) -> tuple[int, bytes]:
            nonlocal ignored_calls
            ignored_calls += 1
            return 200, b'{"scrobbles": {"@attr": {"accepted": "0", "ignored": "1"}}}'

        ignored_res = lfm_bridge.sync_bridge(
            self.db_path,
            self.state_path,
            lastfm_creds=_DUMMY_LFM,
            max_retries=3,
            sleep_s=0.5,
            sender=ignored_sender,
            sleeper=ignored_sleeps.append,
        )
        self.assertEqual(ignored_calls, 1)
        self.assertEqual(ignored_sleeps, [])
        self.assertEqual(
            (ignored_res.targets[0].sent, ignored_res.targets[0].queued_retry), (0, 0)
        )
        self.assertIn("ignored 1 scrobble(s)", ignored_res.targets[0].errors[0])
        replay = lfm_bridge.sync_bridge(
            self.db_path,
            self.state_path,
            lastfm_creds=_DUMMY_LFM,
            sender=ignored_sender,
            sleeper=ignored_sleeps.append,
        )
        self.assertEqual(ignored_calls, 1)
        self.assertEqual(replay.targets[0].pending, 0)

        # Oversize response fails fast.
        self.state_path.unlink()
        big_res = lfm_bridge.sync_bridge(
            self.db_path,
            self.state_path,
            lb_creds=_DUMMY_LB,
            sender=lambda *_: (200, b"x" * (lfm_bridge.MAX_RESPONSE_BYTES + 1)),
            sleeper=lambda _: None,
        )
        self.assertEqual(big_res.targets[0].queued_retry, 1)
        self.assertIn("exceeds", big_res.targets[0].errors[0])

    def test_state_truncates_sent_keys_and_rejects_corrupt_state(self) -> None:
        _seed_store(self.db_path, count=2)
        existing = {
            "targets": {
                "listenbrainz": {
                    "last_listened_at": 0,
                    "sent_keys": [f"old:{i}" for i in range(lfm_bridge.MAX_SENT_KEYS)],
                    "retry_keys": [],
                }
            }
        }
        atomic_write.replace_text(self.state_path, json.dumps(existing), mode=0o600)
        res = lfm_bridge.sync_bridge(
            self.db_path,
            self.state_path,
            lb_creds=_DUMMY_LB,
            sender=lambda *_: (200, b"{}"),
            sleeper=lambda _: None,
        )
        self.assertEqual(res.targets[0].sent, 2)
        saved = json.loads(self.state_path.read_text(encoding="utf-8"))
        sent_keys = saved["targets"]["listenbrainz"]["sent_keys"]
        self.assertEqual(len(sent_keys), lfm_bridge.MAX_SENT_KEYS)
        self.assertEqual(sent_keys[0], "old:2")

        for bad in (
            "{not-json",
            "[]",
            json.dumps({"targets": {"lb": {"last_listened_at": True}}}),
            json.dumps({"targets": {"lb": {"last_listened_at": "1"}}}),
            json.dumps({"targets": {"lb": {"sent_keys": "not-a-list"}}}),
            json.dumps({"targets": {"lb": {"sent_keys": [123]}}}),
            json.dumps({"targets": {"lb": {"retry_keys": [None]}}}),
        ):
            atomic_write.replace_text(self.state_path, bad, mode=0o600)
            with self.assertRaises(ValueError):
                lfm_bridge.sync_bridge(
                    self.db_path, self.state_path, lb_creds=_DUMMY_LB, dry_run=True
                )

    def test_lastfm_only_watermark_skips_old_plays_and_deduplicates_retry_keys(
        self,
    ) -> None:
        _seed_store(self.db_path, count=3)
        seeded = {
            "targets": {
                "lastfm": {
                    "last_listened_at": 1742000120,
                    "sent_keys": [],
                    "retry_keys": [],
                },
            }
        }
        atomic_write.replace_text(self.state_path, json.dumps(seeded), mode=0o600)
        for _ in range(2):
            res = lfm_bridge.sync_bridge(
                self.db_path,
                self.state_path,
                lastfm_creds=_DUMMY_LFM,
                max_retries=1,
                sender=lambda *_: (500, b"boom"),
                sleeper=lambda _: None,
            )
            self.assertEqual(len(res.targets), 1)
            self.assertEqual(
                (res.targets[0].pending, res.targets[0].queued_retry), (1, 1)
            )
        saved = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertEqual(len(saved["targets"]["lastfm"]["retry_keys"]), 1)


if __name__ == "__main__":  # pragma: no cover - direct unittest entry point
    unittest.main()
