"""Unit tests for `st_api`: Studio JSON API handlers for Phases 1 and 2."""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

_SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import st_libs  # noqa: E402, F401 - bootstraps sibling roles and shared libraries
import imp_lastfm  # noqa: E402
import imp_pipeline  # noqa: E402
import lfm_cache  # noqa: E402
import st_api  # noqa: E402


class StudioApiTest(unittest.TestCase):
    """Studio API handlers provide full parity for importers and insights."""

    def test_health_reports_missing_and_populated_store(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            empty = st_api.handle_health(db_path)
            self.assertEqual(empty.status, 200)
            self.assertFalse(empty.body["store_exists"])
            self.assertEqual(empty.body["play_count"], 0)

            sp_bytes = json.dumps(
                [
                    {
                        "ts": "2025-03-15T12:00:00Z",
                        "ms_played": 180000,
                        "master_metadata_track_name": "Harbor Lights",
                        "master_metadata_album_artist_name": "Glass Harbor",
                        "master_metadata_album_album_name": "Tidepool",
                    }
                ]
            ).encode("utf-8")
            imp = st_api.handle_import_upload(
                db_path,
                source="spotify",
                filename="Streaming_History_Audio_2025_0.json",
                raw_bytes=sp_bytes,
            )
            self.assertEqual(imp.status, 200)
            self.assertEqual(imp.body["accepted"], 1)

            after = st_api.handle_health(db_path)
            self.assertEqual(after.status, 200)
            self.assertTrue(after.body["store_exists"])
            self.assertEqual(after.body["play_count"], 1)

            conn = sqlite3.connect(db_path)
            try:
                conn.execute(
                    "INSERT INTO corrections (id, submission_client, play_id, kind, amend, made_at) "
                    "VALUES ('c1', 'scrobbler', 'p1', 'amend', '[1,2]', 1)"
                )
                conn.commit()
            finally:
                conn.close()
            self.assertEqual(st_api.handle_health(db_path).status, 500)

    def test_import_upload_supports_all_four_sources_zip_and_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "listens.sqlite3"

            # Spotify ZIP
            sp_zip = root / "sp.zip"
            with zipfile.ZipFile(sp_zip, "w") as zf:
                zf.writestr(
                    "Spotify Extended Streaming History/Streaming_History_Audio_2025_0.json",
                    json.dumps(
                        [
                            {
                                "ts": "2025-03-15T10:00:00Z",
                                "ms_played": 190000,
                                "master_metadata_track_name": "Harbor Lights (2011 Remaster)",
                                "master_metadata_album_artist_name": "Glass Harbor",
                                "master_metadata_album_album_name": "Tidepool",
                            }
                        ]
                    ),
                )
            res_sp = st_api.handle_import_upload(
                db_path,
                source="spotify",
                filename="export.zip",
                raw_bytes=sp_zip.read_bytes(),
                dry_run=True,
            )
            self.assertEqual(res_sp.status, 200)
            self.assertTrue(res_sp.body["dry_run"])
            self.assertEqual(res_sp.body["accepted"], 1)

            # Apple Music CSV
            am_csv = (
                "Event Type,Event End Timestamp,Artist Name,Song Name,"
                "Container Name,Media Duration In Milliseconds,"
                "Play Duration Milliseconds\n"
                "PLAY_END,2025-03-15T11:00:00Z,Northbound,Pine Needles,"
                "Winter Roads,210000,205000\n"
            ).encode("utf-8")
            res_am = st_api.handle_import_upload(
                db_path,
                source="apple-music",
                filename="Apple Music Play Activity.csv",
                raw_bytes=am_csv,
            )
            self.assertEqual(res_am.status, 200)
            self.assertEqual(res_am.body["accepted"], 1)

            # Last.fm offline JSON
            lfm_json = json.dumps(
                {
                    "recenttracks": {
                        "track": [
                            {
                                "artist": {"#text": "Static Meadow"},
                                "name": "Copper Wire",
                                "date": {"uts": "1742041800"},
                            }
                        ]
                    }
                }
            ).encode("utf-8")
            res_lfm = st_api.handle_import_upload(
                db_path, source="lastfm", filename="recent.json", raw_bytes=lfm_json
            )
            self.assertEqual(res_lfm.status, 200)
            self.assertEqual(res_lfm.body["accepted"], 1)

            # YTM JSON
            ytm_json = json.dumps(
                [
                    {
                        "header": "YouTube Music",
                        "title": "Watched Velvet Horizon",
                        "subtitles": [{"name": "Amber Circuit - Topic"}],
                        "time": "2025-03-15T13:00:00Z",
                    }
                ]
            ).encode("utf-8")
            res_ytm = st_api.handle_import_upload(
                db_path, source="ytm", filename="watch-history.json", raw_bytes=ytm_json
            )
            self.assertEqual(res_ytm.status, 200)
            self.assertEqual(res_ytm.body["accepted"], 1)

            # Invalid source / negative min_seconds / bad zip
            bad_src = st_api.handle_import_upload(
                db_path, source="unknown", filename="a.json", raw_bytes=b"[]"
            )
            self.assertEqual(bad_src.status, 400)

            bad_min = st_api.handle_import_upload(
                db_path,
                source="spotify",
                filename="a.json",
                raw_bytes=b"[]",
                min_seconds=-1,
            )
            self.assertEqual(bad_min.status, 400)

            bad_zip = st_api.handle_import_upload(
                db_path, source="spotify", filename="broken.zip", raw_bytes=b"notzip"
            )
            self.assertEqual(bad_zip.status, 400)

            # ValueError during upload parse or delivery returns HTTP 400.
            with mock.patch.object(
                st_api, "_parse_uploaded_bytes", side_effect=ValueError("bad value")
            ):
                bad_val = st_api.handle_import_upload(
                    db_path, source="spotify", filename="v.json", raw_bytes=b"[]"
                )
            self.assertEqual(bad_val.status, 400)

    def test_import_lastfm_live_validation_and_success(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            missing = st_api.handle_import_lastfm(db_path, {"username": ""})
            self.assertEqual(missing.status, 400)

            bad_date = st_api.handle_import_lastfm(
                db_path,
                {
                    "username": "demo",
                    "api_key": "fake",
                    "date_from": "not-a-date",
                },
            )
            self.assertEqual(bad_date.status, 400)

            reversed_dates = st_api.handle_import_lastfm(
                db_path,
                {
                    "username": "demo",
                    "api_key": "fake",
                    "date_from": "2025-05-01T00:00:00Z",
                    "date_to": "2025-01-01T00:00:00Z",
                },
            )
            self.assertEqual(reversed_dates.status, 400)

            fake_outcome = imp_pipeline.ParseOutcome(
                source="lastfm",
                listens=(
                    imp_pipeline.build_listen(
                        listened_at=1742041800,
                        artist_name="Glass Harbor",
                        track_name="Harbor Lights",
                        submission_client="listensmith_import_lastfm",
                        submission_client_version="0.1.0",
                    ),
                ),
                skipped={},
                errors=(),
            )
            with mock.patch.object(
                imp_lastfm, "fetch_lastfm_history", return_value=fake_outcome
            ):
                ok = st_api.handle_import_lastfm(
                    db_path,
                    {
                        "username": "demo",
                        "api_key": "fake",
                        "date_from": "2025-01-01T00:00:00Z",
                        "date_to": "2025-12-31T23:59:59Z",
                        "dry_run": True,
                    },
                )
            self.assertEqual(ok.status, 200)
            self.assertEqual(ok.body["accepted"], 1)

    def test_cleanup_preview_apply_and_discover_views(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            sp_bytes = json.dumps(
                [
                    {
                        "ts": "2024-03-15T10:00:00Z",
                        "ms_played": 180000,
                        "master_metadata_track_name": "Harbor Lights (2011 Remaster)",
                        "master_metadata_album_artist_name": "Glass Harbor",
                        "master_metadata_album_album_name": "Tidepool",
                    }
                ]
            ).encode("utf-8")
            st_api.handle_import_upload(
                db_path, source="spotify", filename="a.json", raw_bytes=sp_bytes
            )

            preview = st_api.handle_cleanup_preview(db_path, window_seconds=120)
            self.assertEqual(preview.status, 200)
            self.assertEqual(preview.body["suggestion_count"], 1)

            bad_win = st_api.handle_cleanup_preview(db_path, window_seconds=-1)
            self.assertEqual(bad_win.status, 400)

            # Apply with explicit selection
            suggestions = preview.body["suggestions"]
            assert isinstance(suggestions, list)
            first = suggestions[0]
            assert isinstance(first, dict)
            applied = st_api.handle_cleanup_apply(
                db_path,
                {
                    "window_seconds": 120,
                    "selected": [[first["submission_client"], first["play_id"]]],
                },
            )
            self.assertEqual(applied.status, 200)
            applied_info = applied.body["applied"]
            assert isinstance(applied_info, dict)
            self.assertEqual(applied_info["count"], 1)

            # Discover views
            otd = st_api.handle_discover(
                db_path, "on-this-day", {"date": "2025-03-15", "top": "5"}
            )
            self.assertEqual(otd.status, 200)

            fgt = st_api.handle_discover(
                db_path,
                "forgotten",
                {"date": "2026-06-01", "quiet_days": "365", "min_plays": "1"},
            )
            self.assertEqual(fgt.status, 200)

            alb = st_api.handle_discover(db_path, "albums", {"min_tracks": "4"})
            self.assertEqual(alb.status, 200)

            skp = st_api.handle_discover(db_path, "skips", {"min_attempts": "1"})
            self.assertEqual(skp.status, 200)

            unknown = st_api.handle_discover(db_path, "unknown", {})
            self.assertEqual(unknown.status, 404)

            bad_param = st_api.handle_discover(
                db_path, "albums", {"min_tracks": "not-an-int"}
            )
            self.assertEqual(bad_param.status, 400)

    def test_edge_branches_and_zip_and_validation_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "listens.sqlite3"

            # Corrupt store -> health returns 500
            bad_db = root / "corrupt.sqlite3"
            bad_db.write_bytes(b"not a sqlite database")
            self.assertEqual(st_api.handle_health(bad_db).status, 500)

            # Apple Music ZIP, YTM ZIP, and Last.fm ZIP (refused)
            am_zip = root / "am.zip"
            with zipfile.ZipFile(am_zip, "w") as zf:
                zf.writestr(
                    "Apple Music Play Activity.csv",
                    (
                        "Event Type,Event End Timestamp,Artist Name,Song Name,"
                        "Container Name,Media Duration In Milliseconds,"
                        "Play Duration Milliseconds\n"
                        "PLAY_END,2025-03-15T11:00:00Z,Northbound,Pine Needles,"
                        "Winter Roads,210000,205000\n"
                    ),
                )
            self.assertEqual(
                st_api.handle_import_upload(
                    db_path,
                    source="apple-music",
                    filename="am.zip",
                    raw_bytes=am_zip.read_bytes(),
                ).status,
                200,
            )

            ytm_zip = root / "ytm.zip"
            with zipfile.ZipFile(ytm_zip, "w") as zf:
                zf.writestr(
                    "Takeout/YouTube and YouTube Music/history/watch-history.json",
                    json.dumps(
                        [
                            {
                                "header": "YouTube Music",
                                "title": "Watched Velvet Horizon",
                                "subtitles": [{"name": "Amber Circuit - Topic"}],
                                "time": "2025-03-15T13:00:00Z",
                            }
                        ]
                    ),
                )
            self.assertEqual(
                st_api.handle_import_upload(
                    db_path,
                    source="ytm",
                    filename="ytm.zip",
                    raw_bytes=ytm_zip.read_bytes(),
                ).status,
                200,
            )
            self.assertEqual(
                st_api.handle_import_upload(
                    db_path,
                    source="lastfm",
                    filename="bad.zip",
                    raw_bytes=ytm_zip.read_bytes(),
                ).status,
                400,
            )

            # Last.fm live fetch without dates and dry_run=False
            fake_outcome = imp_pipeline.ParseOutcome(
                source="lastfm",
                listens=(),
                skipped={},
                errors=(),
            )
            with mock.patch.object(
                imp_lastfm, "fetch_lastfm_history", return_value=fake_outcome
            ):
                self.assertEqual(
                    st_api.handle_import_lastfm(
                        db_path, {"username": "demo", "api_key": "fake"}
                    ).status,
                    200,
                )

            # Cleanup apply validation errors & missing store
            self.assertEqual(
                st_api.handle_cleanup_apply(db_path, {"window_seconds": True}).status,
                400,
            )
            self.assertEqual(
                st_api.handle_cleanup_apply(db_path, {"selected": "nope"}).status,
                400,
            )
            self.assertEqual(
                st_api.handle_cleanup_apply(
                    db_path, {"selected": [["only_one"]]}
                ).status,
                400,
            )
            self.assertEqual(
                st_api.handle_cleanup_apply(root / "missing.sqlite3", {}).status,
                400,
            )

            # Discover with default date (no `date` param)
            self.assertEqual(
                st_api.handle_discover(db_path, "on-this-day", {}).status,
                200,
            )

    def test_lastfm_stats_enrich_and_bridge_handlers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "listens.sqlite3"
            sp_bytes = json.dumps(
                [
                    {
                        "ts": "2025-03-15T10:00:00Z",
                        "ms_played": 180000,
                        "master_metadata_track_name": "Harbor Lights",
                        "master_metadata_album_artist_name": "Glass Harbor",
                    }
                ]
            ).encode("utf-8")
            st_api.handle_import_upload(
                db_path, source="spotify", filename="a.json", raw_bytes=sp_bytes
            )

            self.assertEqual(st_api.handle_lastfm_stats(db_path, {}).status, 200)
            self.assertEqual(
                st_api.handle_lastfm_stats(db_path, {"top": "0"}).status, 400
            )

            self.assertEqual(st_api.handle_lastfm_enrich(db_path, {}).status, 400)
            self.assertEqual(
                st_api.handle_lastfm_enrich(
                    db_path, {"api_key": "k", "max_artists": True}
                ).status,
                400,
            )
            fake_enr = lfm_cache.EnrichResult(
                checked=1, fetched=1, cached=0, failed=0, errors=()
            )
            with mock.patch.object(
                lfm_cache, "enrich_store_artists", return_value=fake_enr
            ):
                self.assertEqual(
                    st_api.handle_lastfm_enrich(db_path, {"api_key": "k"}).status, 200
                )
            self.assertEqual(
                st_api.handle_lastfm_enrich(
                    db_path, {"api_key": "k", "max_artists": 0}
                ).status,
                400,
            )

            self.assertEqual(
                st_api.handle_lastfm_bridge(db_path, {"api_key": "only"}).status, 400
            )
            self.assertEqual(st_api.handle_lastfm_bridge(db_path, {}).status, 400)
            self.assertEqual(
                st_api.handle_lastfm_bridge(
                    db_path,
                    {
                        "api_key": "k",
                        "api_secret": "s",
                        "session_key": "sk",
                        "lb_token": "tok",
                        "dry_run": True,
                    },
                ).status,
                200,
            )


if __name__ == "__main__":  # pragma: no cover - direct unittest entry point
    unittest.main()
