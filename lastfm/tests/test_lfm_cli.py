"""CLI and dispatcher smoke tests for `lastfm.py`."""

from __future__ import annotations

import contextlib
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

import lastfm  # noqa: E402
import contract  # noqa: E402
import lfm_bridge  # noqa: E402
import lfm_cache  # noqa: E402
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
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = lastfm.main(argv, prog="python listensmith.py lastfm")
    return code, out.getvalue(), err.getvalue()


def _seed_store(db_path: Path) -> None:
    record: dict[str, object] = {
        "listen_type": "import",
        "payload": [
            {
                "listened_at": 1742041800,
                "track_metadata": {
                    "artist_name": "Glass Harbor",
                    "track_name": "Harbor Lights",
                    "release_name": "Tidepool",
                    "additional_info": {
                        "submission_client": "listensmith_import_spotify",
                        "submission_client_version": "0.1.0",
                    },
                },
            }
        ],
    }
    body = json.dumps(record).encode("utf-8")
    with contextlib.closing(store_db.open_store(db_path)) as conn:
        store_ingest.ingest_decoded(
            conn, body, record, now=1742050000, registry=contract.load_registry()
        )


class LastfmCliTest(unittest.TestCase):
    """CLI tests covering enrich, stats, bridge, error paths, and smoke run."""

    def test_enrich_requires_key_and_renders_text_and_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            _seed_store(db_path)
            with mock.patch.dict(os.environ, {}, clear=True):
                code, _, err = _run_cli(["enrich", "--store", str(db_path)])
            self.assertEqual(code, lastfm.EXIT_ERROR)
            self.assertIn("--api-key", err)

            fake = lfm_cache.EnrichResult(
                checked=1, fetched=1, cached=0, failed=0, errors=()
            )
            with mock.patch.object(
                lfm_cache, "enrich_store_artists", return_value=fake
            ):
                c1, o1, _ = _run_cli(
                    ["enrich", "--store", str(db_path), "--api-key", "fake"]
                )
                c2, o2, _ = _run_cli(
                    [
                        "enrich",
                        "--store",
                        str(db_path),
                        "--api-key",
                        "fake",
                        "--format",
                        "json",
                    ]
                )
            self.assertEqual(c1, lastfm.EXIT_OK)
            self.assertIn("1 fetched", o1)
            self.assertEqual(c2, lastfm.EXIT_OK)
            self.assertEqual(json.loads(o2)["fetched"], 1)

            partial = lfm_cache.EnrichResult(
                checked=1,
                fetched=0,
                cached=0,
                failed=1,
                errors=("Glass Harbor: timeout",),
            )
            with mock.patch.object(
                lfm_cache, "enrich_store_artists", return_value=partial
            ):
                c3, o3, _ = _run_cli(
                    ["enrich", "--store", str(db_path), "--api-key", "fake"]
                )
            self.assertEqual(c3, lastfm.EXIT_PARTIAL)
            self.assertIn("error: Glass Harbor: timeout", o3)

    def test_stats_offline_empty_populated_json_and_out_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "listens.sqlite3"
            cache_path = root / "enrichment.sqlite3"
            _seed_store(db_path)

            c_empty, o_empty, _ = _run_cli(
                ["stats", "--store", str(db_path), "--cache", str(cache_path)]
            )
            self.assertEqual(c_empty, lastfm.EXIT_PARTIAL)
            self.assertIn("No Cached Data", o_empty)

            with contextlib.closing(lfm_cache.open_cache(cache_path)) as conn:
                lfm_cache.upsert_artist(
                    conn,
                    lfm_cache.ArtistMeta(
                        artist_name="Glass Harbor",
                        listeners=2500,
                        playcount=75000,
                        tags=("shoegaze", "dream pop"),
                        similar=("Static Meadow",),
                        fetched_at=1742050000,
                    ),
                )

            c_ok, o_ok, _ = _run_cli(
                ["stats", "--store", str(db_path), "--cache", str(cache_path)]
            )
            self.assertEqual(c_ok, lastfm.EXIT_OK)
            self.assertIn("Listensmith Obscurity & Genre Stats", o_ok)
            self.assertIn("shoegaze", o_ok)
            self.assertIn("Glass Harbor", o_ok)

            out_file = root / "out" / "stats.json"
            c_out, o_out, _ = _run_cli(
                [
                    "stats",
                    "--store",
                    str(db_path),
                    "--cache",
                    str(cache_path),
                    "--format",
                    "json",
                    "--out",
                    str(out_file),
                ]
            )
            self.assertEqual(c_out, lastfm.EXIT_OK)
            self.assertEqual(o_out, "")
            self.assertEqual(
                json.loads(out_file.read_text(encoding="utf-8"))["covered_artists"], 1
            )

    def test_bridge_validation_dry_run_and_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            _seed_store(db_path)

            with mock.patch.dict(os.environ, {}, clear=True):
                c_none, _, e_none = _run_cli(["bridge", "--store", str(db_path)])
                self.assertEqual(c_none, lastfm.EXIT_ERROR)
                self.assertIn("ERROR:", e_none)

                c_half, _, e_half = _run_cli(
                    ["bridge", "--store", str(db_path), "--api-key", "only-key"]
                )
                self.assertEqual(c_half, lastfm.EXIT_ERROR)
                self.assertIn("requires all three", e_half)

            c_naive, _, e_naive = _run_cli(
                [
                    "bridge",
                    "--store",
                    str(db_path),
                    "--lb-token",
                    "tok",
                    "--since",
                    "2025-01-01T00:00:00",
                    "--dry-run",
                ]
            )
            self.assertEqual(c_naive, lastfm.EXIT_ERROR)
            self.assertIn("timezone-aware", e_naive)

            c_dry, o_dry, _ = _run_cli(
                [
                    "bridge",
                    "--store",
                    str(db_path),
                    "--api-key",
                    "k",
                    "--api-secret",
                    "s",
                    "--session-key",
                    "sk",
                    "--lb-token",
                    "tok",
                    "--since",
                    "2025-01-01T00:00:00Z",
                    "--dry-run",
                ]
            )
            self.assertEqual(c_dry, lastfm.EXIT_OK)
            self.assertIn("(dry-run)", o_dry)
            self.assertIn("lastfm: 1 pending", o_dry)
            self.assertIn("listenbrainz: 1 pending", o_dry)

            fake_err = lfm_bridge.BridgeResult(
                dry_run=False,
                targets=(
                    lfm_bridge.BridgeTargetResult(
                        target="lastfm",
                        pending=1,
                        sent=0,
                        queued_retry=1,
                        errors=("HTTP 500",),
                    ),
                ),
            )
            with mock.patch.object(lfm_bridge, "sync_bridge", return_value=fake_err):
                c_p, o_p, _ = _run_cli(
                    [
                        "bridge",
                        "--store",
                        str(db_path),
                        "--lb-token",
                        "tok",
                    ]
                )
                c_pj, o_pj, _ = _run_cli(
                    [
                        "bridge",
                        "--store",
                        str(db_path),
                        "--lb-token",
                        "tok",
                        "--format",
                        "json",
                    ]
                )
            self.assertEqual(c_p, lastfm.EXIT_PARTIAL)
            self.assertIn("error: HTTP 500", o_p)
            self.assertEqual(c_pj, lastfm.EXIT_PARTIAL)
            self.assertEqual(json.loads(o_pj)["targets"][0]["queued_retry"], 1)

            with mock.patch.object(
                lastfm,
                "_resolve_store",
                side_effect=store_config.ConfigError("bad cfg"),
            ):
                c_cfg, _, e_cfg = _run_cli(["stats"])
            self.assertEqual(c_cfg, lastfm.EXIT_ERROR)
            self.assertIn("bad cfg", e_cfg)

            with mock.patch.object(
                lfm_cache,
                "compute_enrichment_stats",
                side_effect=sqlite3.OperationalError("locked"),
            ):
                c_sql, _, e_sql = _run_cli(["stats", "--store", str(db_path)])
            self.assertEqual(c_sql, lastfm.EXIT_ERROR)
            self.assertIn("locked", e_sql)

    def test_live_dispatcher_smoke_stats(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            _seed_store(db_path)
            proc = bounded_run.run_bounded(
                [
                    sys.executable,
                    str(_DISPATCHER),
                    "lastfm",
                    "stats",
                    "--store",
                    str(db_path),
                    "--format",
                    "json",
                ],
                env={**os.environ, "HOME": tmp},
                timeout=30,
            )
            self.assertEqual(proc.returncode, 1, proc.stderr)
            self.assertEqual(json.loads(proc.stdout)["total_artists"], 1)

    def test_bridge_ignores_partial_lastfm_env_when_lb_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            _seed_store(db_path)

            # LASTFM_API_KEY alone in env must not block ListenBrainz-only bridge.
            with mock.patch.dict(
                os.environ, {"LASTFM_API_KEY": "only-key"}, clear=True
            ):
                code, out, err = _run_cli(
                    [
                        "bridge",
                        "--store",
                        str(db_path),
                        "--lb-token",
                        "tok",
                        "--dry-run",
                    ]
                )
            self.assertEqual(code, lastfm.EXIT_OK, err)
            self.assertIn("listenbrainz: 1 pending", out)
            self.assertNotIn("lastfm:", out)

            # Explicit Last.fm flag with partial env still fails cleanly.
            with mock.patch.dict(
                os.environ, {"LASTFM_API_KEY": "only-key"}, clear=True
            ):
                c_exp, _, e_exp = _run_cli(
                    [
                        "bridge",
                        "--store",
                        str(db_path),
                        "--lb-token",
                        "tok",
                        "--api-key",
                        "explicit",
                        "--dry-run",
                    ]
                )
            self.assertEqual(c_exp, lastfm.EXIT_ERROR)
            self.assertIn("requires all three", e_exp)

            # All three Last.fm env vars present enables both targets alongside --lb-token.
            full_env = {
                "LASTFM_API_KEY": "k",
                "LASTFM_API_SECRET": "s",
                "LASTFM_SESSION_KEY": "sk",
            }
            with mock.patch.dict(os.environ, full_env, clear=True):
                c_both, o_both, e_both = _run_cli(
                    [
                        "bridge",
                        "--store",
                        str(db_path),
                        "--lb-token",
                        "tok",
                        "--dry-run",
                    ]
                )
            self.assertEqual(c_both, lastfm.EXIT_OK, e_both)
            self.assertIn("lastfm: 1 pending", o_both)
            self.assertIn("listenbrainz: 1 pending", o_both)

    def test_bridge_rejects_out_of_range_since_and_enrich_strips_api_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            _seed_store(db_path)

            code, _, err = _run_cli(
                [
                    "bridge",
                    "--store",
                    str(db_path),
                    "--lb-token",
                    "tok",
                    "--since",
                    "2000-01-01T00:00:00Z",
                    "--dry-run",
                ]
            )
            self.assertEqual(code, lastfm.EXIT_ERROR)
            self.assertIn("outside the valid contract range", err)

            fake_res = lfm_cache.EnrichResult(1, 1, 0, 0, ())
            with (
                mock.patch.dict(os.environ, {"LASTFM_API_KEY": "env-key"}, clear=True),
                mock.patch.object(
                    lfm_cache, "enrich_store_artists", return_value=fake_res
                ) as enrich_mock,
            ):
                c_enr, _, e_enr = _run_cli(
                    ["enrich", "--store", str(db_path), "--api-key", "   "]
                )
            self.assertEqual(c_enr, lastfm.EXIT_OK, e_enr)
            self.assertEqual(enrich_mock.call_args.kwargs["api_key"], "env-key")

    def test_bridge_strips_whitespace_cli_creds_and_parses_max_iso_exact(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            _seed_store(db_path)
            # Whitespace-only --api-key does not trigger explicit_lfm; --lb-token falls back to env.
            env = {"LASTFM_API_KEY": "only-key", "LISTENBRAINZ_TOKEN": "env-lb-tok"}
            with mock.patch.dict(os.environ, env, clear=True):
                code, out, err = _run_cli(
                    [
                        "bridge",
                        "--store",
                        str(db_path),
                        "--api-key",
                        "   ",
                        "--lb-token",
                        "  ",
                        "--dry-run",
                    ]
                )
            self.assertEqual(code, lastfm.EXIT_OK, err)
            self.assertIn("listenbrainz: 1 pending", out)
            self.assertNotIn("lastfm:", out)
            self.assertEqual(
                lastfm._parse_iso("9999-12-31T23:59:59Z"), lastfm.MAX_LISTENED_AT
            )


if __name__ == "__main__":  # pragma: no cover - direct unittest entry point
    unittest.main()
