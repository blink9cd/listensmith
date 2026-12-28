"""Unit tests for `ins_read`: read-only play loading from `listens.sqlite3`."""

from __future__ import annotations

import contextlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

_SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import ins_libs  # noqa: E402, F401 - bootstraps store, contract, and shared utilities
import contract  # noqa: E402
import ins_read  # noqa: E402
import store_db  # noqa: E402
import store_ingest  # noqa: E402


class ReadPlaysTest(unittest.TestCase):
    """`load_plays` reads counted and skipped plays and rejects missing/bad stores."""

    def test_load_plays_returns_counted_and_skipped_plays(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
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
                                "submission_client": "scrobbler",
                                "submission_client_version": "0.1.0",
                                "ls_play_id": "11111111-2222-4333-8444-555555555555",
                                "duration_ms": 200000,
                                "duration_played_ms": 180000,
                            },
                        },
                    },
                    {
                        "listened_at": 1742042000,
                        "track_metadata": {
                            "artist_name": "Glass Harbor",
                            "track_name": "Quick Bail",
                            "additional_info": {
                                "submission_client": "scrobbler",
                                "submission_client_version": "0.1.0",
                                "ls_play_id": "22222222-2222-4333-8444-555555555555",
                                "duration_ms": 200000,
                                "duration_played_ms": 15000,
                            },
                        },
                    },
                ],
            }
            body = json.dumps(record).encode("utf-8")
            with contextlib.closing(store_db.open_store(db_path)) as conn:
                res = store_ingest.ingest_decoded(
                    conn,
                    body,
                    record,
                    now=1742050000,
                    registry=contract.load_registry(),
                )
                self.assertEqual(res.accepted, 2)

            plays = ins_read.load_plays(db_path)
            self.assertEqual(len(plays), 2)
            self.assertTrue(plays[0].counted)
            self.assertEqual(plays[0].artist, "Glass Harbor")
            self.assertEqual(plays[0].album, "Tidepool")
            self.assertFalse(plays[1].counted)
            self.assertIsNone(plays[1].album)
            self.assertEqual(plays[1].heard_ms, 15000)

    def test_load_plays_raises_store_error_when_missing_or_newer_schema(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(store_db.StoreError):
                ins_read.load_plays(root / "missing.sqlite3")

            db_path = root / "future.sqlite3"
            with contextlib.closing(store_db.open_store(db_path)) as conn:
                conn.execute(f"PRAGMA user_version = {store_db.SCHEMA_VERSION + 1}")
            with self.assertRaises(store_db.StoreError):
                ins_read.load_plays(db_path)

    def test_norm_text_folds_case_nfkc_and_whitespace(self) -> None:
        self.assertEqual(
            ins_read.norm_text("  The  Velvet\tSignal "), "the velvet signal"
        )
        self.assertEqual(
            ins_read.norm_text("Caf\u00e9  \uff21\uff22\uff23"),
            ins_read.norm_text("Cafe\u0301 abc"),
        )


if __name__ == "__main__":  # pragma: no cover - direct unittest entry point
    unittest.main()
