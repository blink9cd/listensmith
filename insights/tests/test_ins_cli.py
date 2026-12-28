"""CLI, renderer, and live subprocess smoke tests for `insights.py`."""

from __future__ import annotations

import contextlib
import datetime
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_ROLE_DIR = Path(__file__).resolve().parents[1]
if str(_ROLE_DIR) not in sys.path:
    sys.path.insert(0, str(_ROLE_DIR))

import insights  # noqa: E402
import contract  # noqa: E402
import ins_cleanup  # noqa: E402
import ins_discover  # noqa: E402
import ins_render  # noqa: E402
import store_config  # noqa: E402
import store_db  # noqa: E402
import store_ingest  # noqa: E402
import store_libs  # noqa: E402

sys.path.append(
    str(store_libs.root_library("bounded_run", Path(store_libs.__file__).resolve()))
)
import bounded_run  # noqa: E402 - import follows sys.path bootstrap above

_DISPATCHER = _ROLE_DIR.parent / "listensmith.py"


def _run_cli(argv: list[str]) -> tuple[int, str, str]:
    """Run `insights.main` capturing stdout and stderr."""
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = insights.main(argv, prog="python listensmith.py insights")
    return code, out.getvalue(), err.getvalue()


def _seed_store(db_path: Path) -> None:
    """Populate a temporary store with invented plays covering every insights view."""
    payload: list[dict[str, object]] = [
        # Remaster + feat. + cross-player duplicate
        {
            "listened_at": 1742041800,  # 2025-03-15
            "track_metadata": {
                "artist_name": "Glass Harbor",
                "track_name": "Harbor Lights (2011 Remaster)",
                "release_name": "Tidepool [Deluxe Edition]",
                "additional_info": {
                    "submission_client": "scrobbler",
                    "submission_client_version": "0.1.0",
                    "ls_play_id": "11111111-1111-4111-8111-111111111111",
                    "duration_ms": 200000,
                    "duration_played_ms": 195000,
                },
            },
        },
        {
            "listened_at": 1742041830,  # duplicate from import within 120s
            "track_metadata": {
                "artist_name": "Glass Harbor",
                "track_name": "Harbor Lights",
                "release_name": "Tidepool",
                "additional_info": {
                    "submission_client": "listensmith_import_lastfm",
                    "submission_client_version": "0.1.0",
                },
            },
        },
        {
            "listened_at": 1742042500,
            "track_metadata": {
                "artist_name": "Glass Harbor feat. Static Meadow",
                "track_name": "Driftwood",
                "release_name": "Tidepool",
                "additional_info": {
                    "submission_client": "scrobbler",
                    "submission_client_version": "0.1.0",
                    "ls_play_id": "22222222-2222-4222-8222-222222222222",
                    "duration_ms": 200000,
                    "duration_played_ms": 190000,
                },
            },
        },
        # Full-album session (4 consecutive tracks from Winter Roads in 2024-03-15)
        *[
            {
                "listened_at": 1710504000 + idx * 240,  # 2024-03-15
                "track_metadata": {
                    "artist_name": "Northbound",
                    "track_name": f"Track {idx + 1}",
                    "release_name": "Winter Roads",
                    "additional_info": {
                        "submission_client": "scrobbler",
                        "submission_client_version": "0.1.0",
                        "ls_play_id": f"33333333-3333-4333-8333-33333333330{idx}",
                        "duration_ms": 210000,
                        "duration_played_ms": 205000,
                    },
                },
            }
            for idx in range(4)
        ],
        # Skipped plays on same track (3 attempts, 2 skips)
        *[
            {
                "listened_at": 1742050000 + idx * 60,
                "track_metadata": {
                    "artist_name": "Amber Circuit",
                    "track_name": "False Start",
                    "additional_info": {
                        "submission_client": "scrobbler",
                        "submission_client_version": "0.1.0",
                        "ls_play_id": f"44444444-4444-4444-8444-44444444440{idx}",
                        "duration_ms": 200000,
                        "duration_played_ms": 15000 if idx < 2 else 190000,
                    },
                },
            }
            for idx in range(3)
        ],
    ]
    record: dict[str, object] = {"listen_type": "import", "payload": payload}
    body = json.dumps(record).encode("utf-8")
    with contextlib.closing(store_db.open_store(db_path)) as conn:
        res = store_ingest.ingest_decoded(
            conn, body, record, now=1742060000, registry=contract.load_registry()
        )
        assert res.accepted == len(payload)


class InsightsCliTest(unittest.TestCase):
    """End-to-end CLI tests across all 5 subcommands in text, json, and `--out`."""

    def test_cleanup_preview_and_apply_and_recheck(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            _seed_store(db_path)

            code, out, err = _run_cli(["cleanup", "--store", str(db_path)])
            self.assertEqual(code, insights.EXIT_OK, err)
            self.assertIn("Listensmith Cleanup Suggestions", out)
            self.assertIn("cross_player_duplicate", out)
            self.assertIn("remaster_track", out)

            code_apply, out_apply, err_apply = _run_cli(
                ["cleanup", "--store", str(db_path), "--apply", "--format", "json"]
            )
            self.assertEqual(code_apply, insights.EXIT_OK, err_apply)
            parsed = json.loads(out_apply)
            self.assertGreaterEqual(parsed["applied"]["count"], 3)

            # Second run should have zero remaining suggestions.
            code_after, out_after, _ = _run_cli(
                ["cleanup", "--store", str(db_path), "--format", "json"]
            )
            self.assertEqual(code_after, insights.EXIT_OK)
            self.assertEqual(json.loads(out_after)["suggestion_count"], 0)

    def test_cleanup_apply_partial_failure_returns_exit_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            _seed_store(db_path)
            fake_apply = ins_cleanup.ApplyResult(
                applied=0, applied_ids=(), failed=("refused: test",)
            )
            with mock.patch.object(
                ins_cleanup, "apply_suggestions", return_value=fake_apply
            ):
                code, out, _ = _run_cli(["cleanup", "--store", str(db_path), "--apply"])
            self.assertEqual(code, insights.EXIT_EMPTY)
            self.assertIn("failed: refused: test", out)

    def test_on_this_day_text_json_and_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            _seed_store(db_path)

            code, out, _ = _run_cli(
                ["on-this-day", "--store", str(db_path), "--date", "2025-03-15"]
            )
            self.assertEqual(code, insights.EXIT_OK)
            self.assertIn("## 2024", out)
            self.assertIn("Northbound", out)

            code_j, out_j, _ = _run_cli(
                [
                    "on-this-day",
                    "--store",
                    str(db_path),
                    "--date",
                    "2025-03-15",
                    "--format",
                    "json",
                ]
            )
            self.assertEqual(code_j, insights.EXIT_OK)
            self.assertEqual(json.loads(out_j)["years"][0]["year"], 2024)

            code_empty, out_empty, _ = _run_cli(
                ["on-this-day", "--store", str(db_path), "--date", "2025-11-11"]
            )
            self.assertEqual(code_empty, insights.EXIT_EMPTY)
            self.assertIn("No plays recorded on this date.", out_empty)
            self.assertNotIn("in prior years", out_empty)

    def test_forgotten_text_json_and_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            _seed_store(db_path)

            code, out, _ = _run_cli(
                [
                    "forgotten",
                    "--store",
                    str(db_path),
                    "--date",
                    "2026-06-01",
                    "--quiet-days",
                    "365",
                    "--min-plays",
                    "4",
                ]
            )
            self.assertEqual(code, insights.EXIT_OK)
            self.assertIn("Northbound", out)
            self.assertIn("Winter Roads", out)

            code_j, out_j, _ = _run_cli(
                [
                    "forgotten",
                    "--store",
                    str(db_path),
                    "--date",
                    "2026-06-01",
                    "--quiet-days",
                    "365",
                    "--min-plays",
                    "4",
                    "--format",
                    "json",
                ]
            )
            self.assertEqual(code_j, insights.EXIT_OK)
            self.assertEqual(json.loads(out_j)["artists"][0]["artist"], "Northbound")

            code_empty, out_empty, _ = _run_cli(
                [
                    "forgotten",
                    "--store",
                    str(db_path),
                    "--date",
                    "2025-04-01",
                    "--quiet-days",
                    "500",
                    "--min-plays",
                    "10",
                ]
            )
            self.assertEqual(code_empty, insights.EXIT_EMPTY)
            self.assertIn("No forgotten favorites", out_empty)

    def test_albums_and_skips_and_out_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "listens.sqlite3"
            _seed_store(db_path)
            out_file = root / "sub" / "albums.md"

            code, _, _ = _run_cli(
                ["albums", "--store", str(db_path), "--out", str(out_file)]
            )
            self.assertEqual(code, insights.EXIT_OK)
            content = out_file.read_text(encoding="utf-8")
            self.assertIn("Winter Roads", content)

            code_j, out_j, _ = _run_cli(
                ["albums", "--store", str(db_path), "--format", "json"]
            )
            self.assertEqual(code_j, insights.EXIT_OK)
            self.assertEqual(json.loads(out_j)["session_count"], 1)

            code_s, out_s, _ = _run_cli(
                ["skips", "--store", str(db_path), "--min-attempts", "3"]
            )
            self.assertEqual(code_s, insights.EXIT_OK)
            self.assertIn("False Start", out_s)
            self.assertIn("Amber Circuit", out_s)

            code_sj, out_sj, _ = _run_cli(
                [
                    "skips",
                    "--store",
                    str(db_path),
                    "--min-attempts",
                    "3",
                    "--format",
                    "json",
                ]
            )
            self.assertEqual(code_sj, insights.EXIT_OK)
            self.assertEqual(json.loads(out_sj)["skipped_plays"], 2)

    def test_default_date_and_error_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            code_missing, _, err_missing = _run_cli(
                ["albums", "--store", str(root / "missing.sqlite3")]
            )
            self.assertEqual(code_missing, insights.EXIT_ERROR)
            self.assertIn("ERROR:", err_missing)

            db_path = root / "empty.sqlite3"
            with contextlib.closing(store_db.open_store(db_path)):
                pass
            code_bad_date, _, err_date = _run_cli(
                ["on-this-day", "--store", str(db_path), "--date", "not-a-date"]
            )
            self.assertEqual(code_bad_date, insights.EXIT_ERROR)
            self.assertIn("ERROR:", err_date)

            with mock.patch.object(
                insights, "_today_utc", return_value=datetime.date(2025, 3, 15)
            ):
                code_today, _, _ = _run_cli(["on-this-day", "--store", str(db_path)])
            self.assertEqual(code_today, insights.EXIT_EMPTY)

            code_alb_empty, _, _ = _run_cli(["albums", "--store", str(db_path)])
            self.assertEqual(code_alb_empty, insights.EXIT_EMPTY)

            code_skp_empty, _, _ = _run_cli(["skips", "--store", str(db_path)])
            self.assertEqual(code_skp_empty, insights.EXIT_EMPTY)

            with mock.patch.object(
                insights,
                "_default_store_path",
                side_effect=store_config.ConfigError("bad cfg"),
            ):
                code_cfg, _, err_cfg = _run_cli(["albums"])
            self.assertEqual(code_cfg, insights.EXIT_ERROR)
            self.assertIn("bad cfg", err_cfg)

            with mock.patch.object(
                insights.ins_read,
                "load_plays",
                side_effect=sqlite3.OperationalError("locked"),
            ):
                code_sql, _, err_sql = _run_cli(["albums", "--store", str(db_path)])
            self.assertEqual(code_sql, insights.EXIT_ERROR)
            self.assertIn("locked", err_sql)

    def test_render_edge_branches_without_optional_sections(self) -> None:
        empty_cleanup = ins_cleanup.CleanupReport(
            total_plays=0, suggestions=(), counts_by_rule={}
        )
        self.assertIn("Suggestions:** 0", ins_render.render_cleanup(empty_cleanup))

        yr_empty = ins_discover.OnThisDayReport(
            month=3,
            day=15,
            target_year=2025,
            years=(
                ins_discover.OnThisDayYear(
                    year=2024, total_plays=0, top_artists=(), top_tracks=()
                ),
            ),
        )
        self.assertIn("## 2024", ins_render.render_on_this_day(yr_empty))

        only_artists = ins_discover.ForgottenReport(
            reference_date=datetime.date(2026, 1, 1),
            quiet_days=365,
            min_plays=10,
            artists=(
                ins_discover.ForgottenArtist(
                    artist="Solo",
                    lifetime_plays=12,
                    last_played_date=datetime.date(2024, 1, 1),
                    days_since=731,
                ),
            ),
            albums=(),
        )
        self.assertNotIn("## Albums", ins_render.render_forgotten(only_artists))

        only_albums = ins_discover.ForgottenReport(
            reference_date=datetime.date(2026, 1, 1),
            quiet_days=365,
            min_plays=10,
            artists=(),
            albums=(
                ins_discover.ForgottenAlbum(
                    artist="Solo",
                    album="Echo",
                    lifetime_plays=12,
                    last_played_date=datetime.date(2024, 1, 1),
                    days_since=731,
                ),
            ),
        )
        self.assertNotIn("## Artists", ins_render.render_forgotten(only_albums))

    def test_live_dispatcher_smoke_insights_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            _seed_store(db_path)
            proc = bounded_run.run_bounded(
                [
                    sys.executable,
                    str(_DISPATCHER),
                    "insights",
                    "cleanup",
                    "--store",
                    str(db_path),
                    "--format",
                    "json",
                ],
                env={**os.environ, "HOME": tmp},
                timeout=30,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(proc.stdout)
            self.assertGreaterEqual(data["suggestion_count"], 3)

    def test_resolve_date_rejects_non_iso_yyyy_mm_dd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            _seed_store(db_path)
            for bad_date in ("20250315", "2025-W11-6", "2025-3-5"):
                code, _, err = _run_cli(
                    [
                        "on-this-day",
                        "--store",
                        str(db_path),
                        "--date",
                        bad_date,
                    ]
                )
                self.assertEqual(code, insights.EXIT_ERROR)
                self.assertIn("YYYY-MM-DD", err)


if __name__ == "__main__":  # pragma: no cover - direct unittest entry point
    unittest.main()
