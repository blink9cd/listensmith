"""Hardening regression tests for `lfm_http`, `lfm_cache`, and `lfm_bridge`."""

from __future__ import annotations

import contextlib
import http.client
import io
import json
import sqlite3
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

_SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import lfm_libs  # noqa: E402, F401 - bootstraps store, insights, and utilities
import atomic_write  # noqa: E402
import contract  # noqa: E402
import lfm_bridge  # noqa: E402
import lfm_cache  # noqa: E402
import lfm_http  # noqa: E402
import store_db  # noqa: E402
import store_ingest  # noqa: E402

_DUMMY_KEY = "placeholder-key"


def _seed_store(db_path: Path, count: int = 1) -> None:
    record: dict[str, object] = {
        "listen_type": "import",
        "payload": [
            {
                "listened_at": 1742041800 + idx * 120,
                "track_metadata": {
                    "artist_name": "Glass Harbor",
                    "track_name": f"Harbor Lights {idx}" if idx else "Harbor Lights",
                    "additional_info": {
                        "submission_client": "listensmith_import_spotify",
                        "submission_client_version": "0.1.0",
                    },
                },
            }
            for idx in range(count)
        ],
    }
    body = json.dumps(record).encode("utf-8")
    with contextlib.closing(store_db.open_store(db_path)) as conn:
        store_ingest.ingest_decoded(
            conn, body, record, now=1742050000, registry=contract.load_registry()
        )


class LastfmHardeningTest(unittest.TestCase):
    """Regression tests for H2, M2, and L5/L6 in `lastfm/src`."""

    def test_no_redirect_handler_refuses_redirects(self) -> None:
        opener = lfm_http.build_no_redirect_opener()
        self.assertIsInstance(opener, urllib.request.OpenerDirector)
        handler = lfm_http._NoRedirectHandler()
        req = urllib.request.Request("https://ws.audioscrobbler.com/2.0/")
        stream = io.BytesIO(b"body")
        hdrs, dest = http.client.HTTPMessage(), "http://127.0.0.1/leak"
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            handler.redirect_request(req, stream, 301, "Moved Permanently", hdrs, dest)
        self.assertTrue(stream.closed)
        self.assertIsNot(ctx.exception.fp, stream)
        ctx.exception.close()
        self.assertEqual(ctx.exception.code, 301)
        self.assertIn("Redirect refused", str(ctx.exception))
        with self.assertRaises(urllib.error.HTTPError) as ctx_none:
            handler.redirect_request(req, None, 302, "Found", hdrs, dest)
        ctx_none.exception.close()

    def test_redact_secrets_skips_empty_entries(self) -> None:
        self.assertEqual(
            lfm_http.redact_secrets("token=abc123", ("", "abc123")),
            "token=[REDACTED]",
        )

    def test_load_all_cached_propagates_non_missing_table_operational_error(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            empty_db = Path(tmp) / "empty.sqlite3"
            with contextlib.closing(sqlite3.connect(empty_db, timeout=5.0)) as conn:
                conn.execute("CREATE TABLE other (id INTEGER)")
            self.assertEqual(lfm_cache.load_all_cached(empty_db), {})

            with (
                mock.patch.object(
                    lfm_cache,
                    "_load_cached_from_conn",
                    side_effect=sqlite3.OperationalError("database is locked"),
                ),
                self.assertRaises(sqlite3.OperationalError),
            ):
                lfm_cache.load_all_cached(empty_db)

    def test_open_cache_closes_connection_on_init_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "cache.sqlite3"
            fake_conn = mock.MagicMock(spec=sqlite3.Connection)
            fake_conn.execute.side_effect = sqlite3.DatabaseError("file is not a db")
            with (
                mock.patch.object(sqlite3, "connect", return_value=fake_conn),
                self.assertRaises(sqlite3.DatabaseError),
            ):
                lfm_cache.open_cache(cache_path)
            fake_conn.close.assert_called_once()

    def test_enrich_does_not_retry_permanent_4xx_but_retries_429(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "listens.sqlite3"
            cache_path = root / "enrichment.sqlite3"
            _seed_store(db_path)

            attempts = 0
            sleeps: list[float] = []

            def fail_404(url: str, timeout: float) -> bytes:
                nonlocal attempts
                attempts += 1
                raise urllib.error.HTTPError(
                    url, 404, "Not Found", http.client.HTTPMessage(), None
                )

            res = lfm_cache.enrich_store_artists(
                db_path,
                cache_path,
                api_key=_DUMMY_KEY,
                sleep_s=0.5,
                fetcher=fail_404,
                sleeper=sleeps.append,
            )
            self.assertEqual(res.failed, 1)
            self.assertEqual(attempts, 1)
            self.assertEqual(sleeps, [])

            attempts_429 = 0
            sleeps_429: list[float] = []

            def fail_429(url: str, timeout: float) -> bytes:
                nonlocal attempts_429
                attempts_429 += 1
                raise urllib.error.HTTPError(
                    url, 429, "Too Many Requests", http.client.HTTPMessage(), None
                )

            res_429 = lfm_cache.enrich_store_artists(
                db_path,
                cache_path,
                api_key=_DUMMY_KEY,
                sleep_s=0.5,
                fetcher=fail_429,
                sleeper=sleeps_429.append,
            )
            self.assertEqual(res_429.failed, 1)
            self.assertEqual(attempts_429, lfm_cache.DEFAULT_MAX_RETRIES)
            self.assertEqual(sleeps_429, [0.5, 1.0])

    def test_3xx_redirect_is_permanent_in_cache_and_bridge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "listens.sqlite3"
            cache_path = root / "enrichment.sqlite3"
            state_path = root / "bridge_state.json"
            _seed_store(db_path)

            cache_attempts = 0
            cache_sleeps: list[float] = []

            def fail_302(url: str, _timeout: float) -> bytes:
                nonlocal cache_attempts
                cache_attempts += 1
                raise urllib.error.HTTPError(
                    url, 302, "Redirect refused", http.client.HTTPMessage(), None
                )

            res = lfm_cache.enrich_store_artists(
                db_path,
                cache_path,
                api_key=_DUMMY_KEY,
                sleep_s=0.5,
                fetcher=fail_302,
                sleeper=cache_sleeps.append,
            )
            self.assertEqual(res.failed, 1)
            self.assertEqual(cache_attempts, 1)
            self.assertEqual(cache_sleeps, [])

            bridge_attempts = 0
            bridge_sleeps: list[float] = []

            def send_302(*_args: object) -> tuple[int, bytes]:
                nonlocal bridge_attempts
                bridge_attempts += 1
                return 302, b"Redirect refused"

            lb_creds = lfm_bridge.ListenBrainzCredentials(token="tok")
            b_res = lfm_bridge.sync_bridge(
                db_path,
                state_path,
                lb_creds=lb_creds,
                sleep_s=0.5,
                sender=send_302,
                sleeper=bridge_sleeps.append,
            )
            self.assertEqual(b_res.targets[0].queued_retry, 1)
            self.assertEqual(bridge_attempts, 1)
            self.assertEqual(bridge_sleeps, [])

    def test_load_all_cached_works_in_readonly_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ro_dir = Path(tmp) / "ro_cache"
            ro_dir.mkdir()
            cache_path = ro_dir / "enrichment.sqlite3"
            meta = lfm_cache.ArtistMeta("Glass Harbor", 500, 2000, ("indie",), (), 100)
            with contextlib.closing(lfm_cache.open_cache(cache_path)) as conn:
                lfm_cache.upsert_artist(conn, meta)
            ro_dir.chmod(0o555)
            try:
                loaded = lfm_cache.load_all_cached(cache_path)
            finally:
                ro_dir.chmod(0o755)
            self.assertEqual(loaded, {"glass harbor": meta})

    def test_bridge_response_and_state_hardening(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "listens.sqlite3"
            state_path = root / "bridge_state.json"
            _seed_store(db_path, count=3)
            lfm_creds = lfm_bridge.LastfmCredentials(
                _DUMMY_KEY, "placeholder-secret", "placeholder-session"
            )
            lb_creds = lfm_bridge.ListenBrainzCredentials(token="placeholder-tok")

            r1 = lfm_bridge.sync_bridge(
                db_path,
                state_path,
                lastfm_creds=lfm_creds,
                max_retries=1,
                sender=lambda *_: (200, b"{}"),
                sleeper=lambda _: None,
            )
            self.assertIn("missing 'scrobbles'", r1.targets[0].errors[0])

            # Partial ignored (> 0 even when accepted > 0) surfaces error, does not retry or replay.
            state_path.unlink()
            partial_calls = 0
            partial_sleeps: list[float] = []

            def partial_sender(*_args: object) -> tuple[int, bytes]:
                nonlocal partial_calls
                partial_calls += 1
                return (
                    200,
                    b'{"scrobbles": {"@attr": {"accepted": "1", "ignored": "2"}}}',
                )

            r2 = lfm_bridge.sync_bridge(
                db_path,
                state_path,
                lastfm_creds=lfm_creds,
                max_retries=3,
                sleep_s=0.5,
                sender=partial_sender,
                sleeper=partial_sleeps.append,
            )
            self.assertEqual(partial_calls, 1)
            self.assertEqual(partial_sleeps, [])
            self.assertEqual((r2.targets[0].sent, r2.targets[0].queued_retry), (1, 0))
            self.assertIn("ignored 2 scrobble(s)", r2.targets[0].errors[0])
            r2_again = lfm_bridge.sync_bridge(
                db_path,
                state_path,
                lastfm_creds=lfm_creds,
                sender=partial_sender,
                sleeper=partial_sleeps.append,
            )
            self.assertEqual(partial_calls, 1)
            self.assertEqual(r2_again.targets[0].pending, 0)

            # Secret crossing the 200-char HTTP error body limit is redacted before slicing.
            state_path.unlink()
            secret_tok = "tok-crossing-boundary-99999"
            boundary_lb = lfm_bridge.ListenBrainzCredentials(token=secret_tok)
            body_crossing = ("a" * 190 + secret_tok + "tail").encode("utf-8")
            r_sec = lfm_bridge.sync_bridge(
                db_path,
                state_path,
                lb_creds=boundary_lb,
                max_retries=1,
                sender=lambda *_: (500, body_crossing),
                sleeper=lambda _: None,
            )
            self.assertNotIn(secret_tok[:5], r_sec.targets[0].errors[0])
            self.assertIn("[REDACTED]", r_sec.targets[0].errors[0])

            # ListenBrainz HTTP 200 with HTML captive portal fails.
            state_path.unlink()
            r3 = lfm_bridge.sync_bridge(
                db_path,
                state_path,
                lb_creds=lb_creds,
                max_retries=1,
                sender=lambda *_: (200, b"<html>login</html>"),
                sleeper=lambda _: None,
            )
            self.assertIn("ListenBrainz returned invalid", r3.targets[0].errors[0])

            # Deeply nested bridge state JSON triggers RecursionError -> ValueError.
            atomic_write.replace_text(state_path, "[" * 5000 + "]" * 5000)
            with self.assertRaises(ValueError):
                lfm_bridge.sync_bridge(
                    db_path, state_path, lb_creds=lb_creds, dry_run=True
                )

    def test_open_cache_migrates_wal_mode_to_delete(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "wal_cache.sqlite3"
            with contextlib.closing(sqlite3.connect(cache_path, timeout=5.0)) as conn:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("CREATE TABLE t (x INTEGER)")
                conn.commit()
            with contextlib.closing(lfm_cache.open_cache(cache_path)) as conn:
                mode = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
            self.assertEqual(mode, "delete")

    def test_parse_artist_info_rejects_surrogates_and_clamps_int64(self) -> None:
        bad_name = b'{"artist":{"name":"Bad\\uD800Artist"}}'
        self.assertIsNone(lfm_cache.parse_artist_info_bytes(bad_name))

        huge = 2**80
        payload = (
            '{"artist":{"name":"Glass Harbor",'
            f'"stats":{{"listeners":"{huge}","playcount":{huge}}},'
            '"tags":{"tag":[{"name":"ambient"},{"name":"bad\\uD800tag"}]},'
            '"similar":{"artist":[{"name":"Cedar"},{"name":"bad\\uD800sim"}]}}}'
        ).encode("utf-8")
        meta = lfm_cache.parse_artist_info_bytes(payload, fetched_at=1742041800)
        self.assertIsNotNone(meta)
        assert meta is not None
        self.assertEqual(meta.listeners, store_db.INT64_MAX)
        self.assertEqual(meta.playcount, store_db.INT64_MAX)
        self.assertEqual(meta.tags, ("ambient",))
        self.assertEqual(meta.similar, ("Cedar",))
        with tempfile.TemporaryDirectory() as tmp:
            with contextlib.closing(
                lfm_cache.open_cache(Path(tmp) / "cache.sqlite3")
            ) as conn:
                lfm_cache.upsert_artist(conn, meta)

    def test_bridge_clamps_partial_accepted_rejects_bad_target_and_non_ascii(
        self,
    ) -> None:
        self.assertEqual(lfm_http.as_nonneg_int("\u0663"), 0)
        self.assertEqual(lfm_http.as_nonneg_int("\u00b2"), 0)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "listens.sqlite3"
            state_path = root / "bridge_state.json"
            _seed_store(db_path)
            lfm_creds = lfm_bridge.LastfmCredentials(
                _DUMMY_KEY, "placeholder-secret", "placeholder-session"
            )
            res = lfm_bridge.sync_bridge(
                db_path,
                state_path,
                lastfm_creds=lfm_creds,
                sender=lambda *_: (
                    200,
                    b'{"scrobbles":{"@attr":{"accepted":"999","ignored":"1"}}}',
                ),
                sleeper=lambda _: None,
            )
            self.assertEqual(res.targets[0].sent, 0)
            self.assertIn("(0 accepted)", res.targets[0].errors[0])

            atomic_write.replace_text(
                state_path, json.dumps({"targets": {"lastfm": "not-a-dict"}})
            )
            with self.assertRaises(ValueError) as ctx:
                lfm_bridge._load_state(state_path)
            self.assertIn("invalid bridge state structure", str(ctx.exception))

    def test_round6_oversized_ints_api_error_and_http_error_close(self) -> None:
        huge = "9" * 5000
        self.assertEqual(lfm_http.as_nonneg_int(huge), 0)
        self.assertEqual(lfm_http.as_nonneg_int(huge, max_value=100), 100)
        self.assertIsNone(
            lfm_cache.parse_artist_info_bytes(
                b'{"error":6,"artist":{"name":"Ghost Artist"}}'
            )
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "listens.sqlite3"
            cache_path = root / "enrichment.sqlite3"
            state_path = root / "bridge_state.json"
            _seed_store(db_path)

            atomic_write.replace_text(state_path, f'{{"targets":{huge}}}')
            with self.assertRaises(ValueError):
                lfm_bridge._load_state(state_path)

            streams: list[io.BytesIO] = []
            closed_before_sleep: list[bool] = []

            def fail_500(url: str, _timeout: float) -> bytes:
                fp = io.BytesIO(b"err")
                streams.append(fp)
                raise urllib.error.HTTPError(
                    url, 500, "Server Error", http.client.HTTPMessage(), fp
                )

            def check_sleep(_delay: float) -> None:
                closed_before_sleep.append(streams[-1].closed)

            res = lfm_cache.enrich_store_artists(
                db_path,
                cache_path,
                api_key=_DUMMY_KEY,
                sleep_s=0.1,
                fetcher=fail_500,
                sleeper=check_sleep,
            )
            self.assertEqual(res.failed, 1)
            self.assertTrue(all(s.closed for s in streams))
            self.assertEqual(closed_before_sleep, [True, True])

    def test_round7_oversized_ignored_accepted_clamp_and_nan_rejection(self) -> None:
        huge = "9" * 5000
        self.assertIsNone(lfm_http.decode_json_object(b'{"x": NaN}'))
        self.assertIsNone(lfm_http.decode_json_object(b'{"x": Infinity}'))
        creds = lfm_bridge.LastfmCredentials(_DUMMY_KEY, "sec", "sess")
        cases = (
            (
                1,
                f'{{"scrobbles":{{"@attr":{{"accepted":"0","ignored":"{huge}"}}}}}}'.encode(),
                0,
                "Last.fm ignored 1 scrobble(s) (0 accepted)",
            ),
            (
                5,
                b'{"scrobbles":{"@attr":{"accepted":"5","ignored":"2"}}}',
                3,
                "Last.fm ignored 2 scrobble(s) (3 accepted)",
            ),
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for count, body, exp_sent, exp_err in cases:
                db, st = root / f"c{count}.sqlite3", root / f"s{count}.json"
                _seed_store(db, count=count)
                res = lfm_bridge.sync_bridge(
                    db,
                    st,
                    lastfm_creds=creds,
                    sender=lambda *_, b=body: (200, b),
                    sleeper=lambda _: None,
                )
                self.assertEqual(res.targets[0].sent, exp_sent)
                self.assertIn(exp_err, res.targets[0].errors[0])

            st_bad = root / "bad.json"
            atomic_write.replace_text(
                st_bad, '{"targets":{"lastfm":{"last_listened_at":NaN}}}'
            )
            with self.assertRaises(ValueError) as ctx:
                lfm_bridge._load_state(st_bad)
            self.assertIn("invalid bridge state JSON", str(ctx.exception))

    def test_round8_truncated_accepted_with_zero_ignored(self) -> None:
        truncated = b'{"scrobbles":{"@attr":{"accepted":"1","ignored":"0"}}}'
        self.assertEqual(
            lfm_bridge._check_response("lastfm", 200, truncated, (), 3),
            ("Last.fm accepted 1 of 3 scrobble(s) (0 ignored)", 1),
        )
        no_accepted = b'{"scrobbles":{"@attr":{"ignored":"0"}}}'
        self.assertEqual(
            lfm_bridge._check_response("lastfm", 200, no_accepted, (), 2),
            (None, None),
        )


if __name__ == "__main__":  # pragma: no cover - direct unittest entry point
    unittest.main()
