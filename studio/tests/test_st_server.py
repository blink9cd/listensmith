"""Unit tests for `st_server.dispatch` and `st_ui`."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

_SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import st_libs  # noqa: E402, F401 - bootstraps sibling roles and shared libraries
import st_server  # noqa: E402


class StudioRouterTest(unittest.TestCase):
    """Pure router tests exercising every GET/POST route and security guard."""

    def test_ui_health_upload_cleanup_discover_and_guards(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"

            # HTML page & external JS bundle (M6)
            page = st_server.dispatch(db_path, method="GET", target="/")
            self.assertEqual(page.status, 200)
            self.assertIn(b"Listensmith Studio", page.body)
            self.assertIn(b'<script src="/studio.js" defer></script>', page.body)
            self.assertNotIn(b"renderDiscoverView", page.body)
            self.assertIn("text/html", page.content_type)

            js = st_server.dispatch(db_path, method="GET", target="/studio.js")
            self.assertEqual(js.status, 200)
            self.assertEqual(js.content_type, "application/javascript; charset=utf-8")
            self.assertIn(b"renderDiscoverView", js.body)

            # Health
            self.assertFalse(st_server.is_loopback_origin(""))
            health = st_server.dispatch(db_path, method="GET", target="/api/health")
            self.assertEqual(health.status, 200)
            self.assertFalse(json.loads(health.body)["store_exists"])

            # Upload Spotify JSON
            sp_body = json.dumps(
                [
                    {
                        "ts": "2024-03-15T10:00:00Z",
                        "ms_played": 190000,
                        "master_metadata_track_name": "Harbor Lights (2011 Remaster)",
                        "master_metadata_album_artist_name": "Glass Harbor",
                        "master_metadata_album_album_name": "Tidepool",
                    }
                ]
            ).encode("utf-8")
            up = st_server.dispatch(
                db_path,
                method="POST",
                target="/api/import/upload?source=spotify&filename=sp.json",
                origin="http://127.0.0.1:47833",
                body=sp_body,
            )
            self.assertEqual(up.status, 200)
            self.assertEqual(json.loads(up.body)["accepted"], 1)

            # Cleanup preview + apply
            cln = st_server.dispatch(
                db_path, method="GET", target="/api/insights/cleanup"
            )
            self.assertEqual(cln.status, 200)
            self.assertEqual(json.loads(cln.body)["suggestion_count"], 1)

            applied = st_server.dispatch(
                db_path,
                method="POST",
                target="/api/insights/cleanup/apply",
                body=json.dumps({"window_seconds": 120}).encode("utf-8"),
            )
            self.assertEqual(applied.status, 200)
            self.assertEqual(json.loads(applied.body)["applied"]["count"], 1)

            # Discover
            alb = st_server.dispatch(
                db_path, method="GET", target="/api/insights/albums"
            )
            self.assertEqual(alb.status, 200)
            self.assertEqual(json.loads(alb.body)["total_counted_plays"], 1)

            # Last.fm Studio routes
            self.assertEqual(
                st_server.dispatch(
                    db_path, method="GET", target="/api/lastfm/stats"
                ).status,
                200,
            )
            self.assertEqual(
                st_server.dispatch(
                    db_path, method="POST", target="/api/lastfm/enrich", body=b"{}"
                ).status,
                400,
            )
            self.assertEqual(
                st_server.dispatch(
                    db_path,
                    method="POST",
                    target="/api/lastfm/bridge",
                    body=b'{"lb_token":"tok","dry_run":true}',
                ).status,
                200,
            )

            # Security & error paths
            csrf = st_server.dispatch(
                db_path,
                method="POST",
                target="/api/insights/cleanup/apply",
                origin="https://evil.example",
                body=b"{}",
            )
            self.assertEqual(csrf.status, 403)

            big = st_server.dispatch(
                db_path,
                method="POST",
                target="/api/import/upload?source=spotify",
                body=b"x" * 100,
                max_body_bytes=50,
            )
            self.assertEqual(big.status, 413)

            self.assertEqual(
                st_server.dispatch(
                    db_path,
                    method="GET",
                    target="/api/insights/cleanup?window_seconds=abc",
                ).status,
                400,
            )
            self.assertEqual(
                st_server.dispatch(
                    db_path,
                    method="POST",
                    target="/api/import/upload?source=spotify&min_seconds=abc",
                    body=b"[]",
                ).status,
                400,
            )
            self.assertEqual(
                st_server.dispatch(
                    db_path, method="POST", target="/api/import/lastfm", body=b"{bad"
                ).status,
                400,
            )
            self.assertEqual(
                st_server.dispatch(
                    db_path, method="POST", target="/api/import/lastfm", body=b"[]"
                ).status,
                400,
            )
            self.assertEqual(
                st_server.dispatch(
                    db_path,
                    method="POST",
                    target="/api/import/lastfm",
                    body=b'{"username":""}',
                ).status,
                400,
            )
            self.assertEqual(
                st_server.dispatch(db_path, method="GET", target="/nope").status, 404
            )
            self.assertEqual(
                st_server.dispatch(db_path, method="POST", target="/nope").status, 404
            )
            self.assertEqual(
                st_server.dispatch(db_path, method="DELETE", target="/").status, 405
            )

    def test_host_origin_sec_fetch_site_and_corrections_routes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"

            # Strict bound_port Host/Origin/Sec-Fetch-Site validation.
            ok_host = st_server.dispatch(
                db_path,
                method="GET",
                target="/api/health",
                host="127.0.0.1:47833",
                origin="http://127.0.0.1:47833",
                sec_fetch_site="same-origin",
                bound_port=47833,
            )
            self.assertEqual(ok_host.status, 200)
            self.assertEqual(
                st_server.dispatch(
                    db_path,
                    method="GET",
                    target="/api/health",
                    host="evil.example:47833",
                    bound_port=47833,
                ).status,
                403,
            )
            self.assertEqual(
                st_server.dispatch(
                    db_path,
                    method="GET",
                    target="/api/health",
                    host="127.0.0.1:47833",
                    origin="http://127.0.0.1:9999",
                    bound_port=47833,
                ).status,
                403,
            )
            self.assertEqual(
                st_server.dispatch(
                    db_path,
                    method="GET",
                    target="/api/health",
                    host="127.0.0.1:47833",
                    origin="https://127.0.0.1:47833",
                    bound_port=47833,
                ).status,
                403,
            )
            self.assertEqual(
                st_server.dispatch(
                    db_path,
                    method="GET",
                    target="/api/health",
                    host="127.0.0.1:47833",
                    sec_fetch_site="cross-site",
                    bound_port=47833,
                ).status,
                403,
            )
            self.assertEqual(
                st_server.dispatch(
                    db_path,
                    method="GET",
                    target="/api/health",
                    host="127.0.0.1:47833",
                    sec_fetch_site="same-site",
                    bound_port=47833,
                ).status,
                403,
            )
            self.assertEqual(
                st_server.dispatch(
                    db_path,
                    method="GET",
                    target="/api/health",
                    host="127.0.0.1:47833",
                    sec_fetch_site="none",
                    bound_port=47833,
                ).status,
                200,
            )

            # Corrections list on missing store returns empty list; undo returns 400.
            empty_cor = st_server.dispatch(
                db_path, method="GET", target="/api/corrections"
            )
            self.assertEqual(empty_cor.status, 200)
            self.assertEqual(json.loads(empty_cor.body)["corrections"], [])
            self.assertEqual(
                st_server.dispatch(
                    db_path,
                    method="POST",
                    target="/api/corrections/undo",
                    body=b"{}",
                ).status,
                400,
            )
            self.assertEqual(
                st_server.dispatch(
                    db_path,
                    method="POST",
                    target="/api/corrections/undo",
                    body=b'{"id":"00000000-0000-4000-8000-000000000001"}',
                ).status,
                400,
            )

            # Upload, apply cleanup, list corrections, and undo it.
            sp_body = json.dumps(
                [
                    {
                        "ts": "2024-03-15T10:00:00Z",
                        "ms_played": 190000,
                        "master_metadata_track_name": "Harbor Lights (2011 Remaster)",
                        "master_metadata_album_artist_name": "Glass Harbor",
                        "master_metadata_album_album_name": "Tidepool",
                    }
                ]
            ).encode("utf-8")
            self.assertEqual(
                st_server.dispatch(
                    db_path,
                    method="POST",
                    target="/api/import/upload?source=spotify&filename=sp.json",
                    body=sp_body,
                ).status,
                200,
            )
            self.assertEqual(
                st_server.dispatch(
                    db_path,
                    method="POST",
                    target="/api/insights/cleanup/apply",
                    body=b'{"window_seconds":120}',
                ).status,
                200,
            )
            listed = st_server.dispatch(
                db_path, method="GET", target="/api/corrections"
            )
            self.assertEqual(listed.status, 200)
            items = json.loads(listed.body)["corrections"]
            self.assertEqual(len(items), 1)
            cor_id = items[0]["id"]
            self.assertIsNone(items[0]["undone_at"])

            undone = st_server.dispatch(
                db_path,
                method="POST",
                target="/api/corrections/undo",
                body=json.dumps({"id": cor_id}).encode("utf-8"),
            )
            self.assertEqual(undone.status, 200)
            self.assertIsNotNone(json.loads(undone.body)["undone"]["undone_at"])

            # Undoing an already-undone correction returns 400.
            again = st_server.dispatch(
                db_path,
                method="POST",
                target="/api/corrections/undo",
                body=json.dumps({"id": cor_id}).encode("utf-8"),
            )
            self.assertEqual(again.status, 400)

            # Corrupt amend JSON (non-object or invalid JSON) returns 400 on list & undo.
            import sqlite3

            for bad_amend in ("[1,2]", "{not-json"):
                with sqlite3.connect(db_path) as conn:
                    conn.execute(
                        "UPDATE corrections SET amend = ?, undone_at = NULL WHERE id = ?",
                        (bad_amend, cor_id),
                    )
                self.assertEqual(
                    st_server.dispatch(
                        db_path, method="GET", target="/api/corrections"
                    ).status,
                    400,
                )
                self.assertEqual(
                    st_server.dispatch(
                        db_path,
                        method="POST",
                        target="/api/corrections/undo",
                        body=json.dumps({"id": cor_id}).encode("utf-8"),
                    ).status,
                    400,
                )

            # Corrupt DB returns 400 on GET /api/corrections.
            corrupt = Path(tmp) / "corrupt.sqlite3"
            corrupt.write_bytes(b"not a db")
            self.assertEqual(
                st_server.dispatch(
                    corrupt, method="GET", target="/api/corrections"
                ).status,
                400,
            )

    def test_api_dry_run_strict_bool_max_bytes_and_env_fallbacks(self) -> None:
        import os
        from unittest import mock
        import st_api
        import st_compare_api

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            # handle_import_upload enforces max_bytes directly.
            over = st_api.handle_import_upload(
                db_path,
                source="spotify",
                filename="a.json",
                raw_bytes=b"0123456789",
                max_bytes=5,
            )
            self.assertEqual(over.status, 413)

            # Non-boolean dry_run returns 400 (not truthy string "false").
            bad_lfm = st_api.handle_import_lastfm(
                db_path,
                {"username": "u", "api_key": "k", "dry_run": "false"},
            )
            self.assertEqual(bad_lfm.status, 400)
            self.assertIn("boolean", str(bad_lfm.body["error"]))

            bad_brg = st_api.handle_lastfm_bridge(
                db_path,
                {"lb_token": "tok", "dry_run": "false"},
            )
            self.assertEqual(bad_brg.status, 400)
            self.assertIn("boolean", str(bad_brg.body["error"]))

            # Env-var fallback for LISTENBRAINZ_TOKEN and LASTFM_API_KEY.
            with mock.patch.dict(
                os.environ, {"LISTENBRAINZ_TOKEN": "tok"}, clear=False
            ):
                brg = st_api.handle_lastfm_bridge(db_path, {"dry_run": True})
                self.assertEqual(brg.status, 400)  # missing store, passed cred check
                self.assertNotIn("requires", str(brg.body["error"]))

            expected_key = "k"
            with mock.patch.dict(
                os.environ, {"LASTFM_API_KEY": expected_key}, clear=False
            ):
                with mock.patch.object(
                    st_compare_api.cmp_card,
                    "fetch_lastfm_taste_card",
                    side_effect=ValueError("reached-with-env-key"),
                ) as fetch_lfm:
                    with self.assertRaisesRegex(ValueError, "reached-with-env-key"):
                        st_compare_api._resolve_right_card({"lastfm_username": "alice"})
                    fetch_lfm.assert_called_once_with("alice", api_key=expected_key)


if __name__ == "__main__":  # pragma: no cover - direct unittest entry point
    unittest.main()
