"""Schema v3 (`device`/`device_type`), handoff export (`--output`/`--since`), and undo merge."""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_cli_fixtures as cli  # noqa: E402 - the suite's bootstrap
import _store_export_fixtures as gen  # noqa: E402
import _store_fixtures as fixtures  # noqa: E402
import _store_host_fixtures as kits  # noqa: E402
from _store_fixtures import NOW, PLAY_A, PLAY_B, PLAY_C, REGISTRY, listen, record  # noqa: E402
import store_baselines  # noqa: E402 - on sys.path once fixtures is imported
import store_config  # noqa: E402 - on sys.path once fixtures is imported
import store_correct  # noqa: E402 - on sys.path once fixtures is imported
import store_db  # noqa: E402 - on sys.path once fixtures is imported
import store_export  # noqa: E402 - on sys.path once fixtures is imported
import store_generation  # noqa: E402 - on sys.path once fixtures is imported
import store_handoff  # noqa: E402 - on sys.path once fixtures is imported
import store_import  # noqa: E402 - on sys.path once fixtures is imported
import store_ingest  # noqa: E402 - on sys.path once fixtures is imported

CORRECTION_A = "3d4e5f60-7182-4d9e-bf0a-2b3c4d5e6f70"
CORRECTION_B = "4e5f6071-8293-4eaf-801b-3c4d5e6f7081"


def _ingest(conn: sqlite3.Connection, body: bytes, now: int = NOW) -> None:
    """Ingest `body`, failing the test when it is refused."""
    result = store_ingest.ingest(conn, body, now=now, registry=REGISTRY)
    assert not result.refused, result.findings


class DeviceSchemaTests(unittest.TestCase):
    """Schema v3 stores nullable `device` and `device_type` on `listens`."""

    def test_schema_version_is_3_and_device_columns_exist(self) -> None:
        conn = fixtures.temp_store(self)
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        self.assertEqual(version, 3)
        columns = [
            row[1] for row in conn.execute("PRAGMA table_info(listens)").fetchall()
        ]
        self.assertIn("device", columns)
        self.assertIn("device_type", columns)

    def test_device_fields_indexed_and_body_preserved_verbatim(self) -> None:
        conn = fixtures.temp_store(self)
        body = record(
            listen(
                play_id=PLAY_A,
                ls_device="Studio Desktop",
                ls_device_type="desktop",
            ),
            listen(play_id=PLAY_B),
        )
        _ingest(conn, body)
        rows = conn.execute(
            "SELECT play_id, device, device_type FROM listens ORDER BY id"
        ).fetchall()
        self.assertEqual(
            rows,
            [
                (PLAY_A, "Studio Desktop", "desktop"),
                (PLAY_B, None, None),
            ],
        )
        stored_body = conn.execute("SELECT body FROM submissions").fetchone()[0]
        self.assertEqual(stored_body, body)

    def test_non_string_or_blank_device_normalizes_to_none(self) -> None:
        conn = fixtures.temp_store(self)
        body = record(
            listen(play_id=PLAY_A, ls_device="   ", ls_device_type=123),
        )
        with store_db.immediate(conn):
            store_ingest.store(conn, body, NOW)
        row = conn.execute("SELECT device, device_type FROM listens").fetchone()
        self.assertEqual(row, (None, None))

    def test_v2_database_auto_migrates_to_v3_with_device_populated(self) -> None:
        path = fixtures.store_path(self)
        conn = store_db.open_store(path)
        _ingest(
            conn,
            record(
                listen(
                    play_id=PLAY_A,
                    ls_device="Studio Laptop",
                    ls_device_type="laptop",
                )
            ),
        )
        # Simulate a v2 database lacking device and device_type columns.
        conn.execute("DROP TABLE conflicts")
        conn.execute("DROP TABLE listens")
        conn.execute(
            """
            CREATE TABLE listens (
                id INTEGER PRIMARY KEY,
                submission_id INTEGER NOT NULL REFERENCES submissions(id),
                payload_index INTEGER NOT NULL,
                submission_client TEXT NOT NULL,
                play_id TEXT NOT NULL,
                piece INTEGER NOT NULL,
                listened_at INTEGER NOT NULL,
                artist_name TEXT NOT NULL,
                track_name TEXT NOT NULL,
                release_name TEXT,
                media_type TEXT NOT NULL,
                source TEXT,
                length_ms INTEGER,
                heard_ms INTEGER,
                UNIQUE (submission_client, play_id, piece)
            )
            """
        )
        conn.execute("PRAGMA user_version = 2")
        conn.close()

        reopened = store_db.open_store(path)
        self.addCleanup(reopened.close)
        self.assertEqual(int(reopened.execute("PRAGMA user_version").fetchone()[0]), 3)
        row = reopened.execute(
            "SELECT play_id, device, device_type FROM listens"
        ).fetchone()
        self.assertEqual(row, (PLAY_A, "Studio Laptop", "laptop"))


class ParseSinceTests(unittest.TestCase):
    """`parse_since` accepts YYYY-MM-DD, RFC 3339, and Unix seconds."""

    def test_bare_date_is_utc_midnight(self) -> None:
        expected = int(datetime(2026, 12, 25, 0, 0, 0, tzinfo=timezone.utc).timestamp())
        self.assertEqual(store_handoff.parse_since("2026-12-25"), expected)

    def test_rfc3339_z_and_offset_and_fractional(self) -> None:
        expected = int(
            datetime(2026, 12, 25, 12, 30, 0, tzinfo=timezone.utc).timestamp()
        )
        self.assertEqual(store_handoff.parse_since("2026-12-25T12:30:00Z"), expected)
        self.assertEqual(
            store_handoff.parse_since("2026-12-25T07:30:00-05:00"), expected
        )
        self.assertEqual(
            store_handoff.parse_since("2026-12-25T12:30:00.500Z"), expected
        )

    def test_unix_integer_seconds(self) -> None:
        self.assertEqual(store_handoff.parse_since("1793000000"), 1793000000)
        self.assertEqual(store_handoff.parse_since("0"), 0)

    def test_invalid_values_raise_export_error(self) -> None:
        for bad in (
            "",
            "   ",
            "not-a-date",
            "2026-02-30",
            "2026-12-25T12:30:00",
            "2026-12-25T25:00:00Z",
            str(2**64),
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(store_export.ExportError):
                    store_handoff.parse_since(bad)


class HandoffExportTests(unittest.TestCase):
    """`store export --output DIR [--since VALUE]` writes a self-contained bundle."""

    def setUp(self) -> None:
        self.kit = kits.make_kit(self)
        # Deliberately omit export_destination to prove --output never needs it.
        self.config = cli.write_config(self.kit, destination=None)
        self.db_path = store_config.database_path(self.config)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()

    def _seed_store(self) -> None:
        conn = store_db.open_store(self.db_path)
        self.addCleanup(conn.close)
        # Old listen (1793001000) and new listen (1793002000)
        _ingest(
            conn,
            record(
                listen(
                    play_id=PLAY_A,
                    listened_at=1793001000,
                    ls_device="Old Mac",
                    ls_device_type="laptop",
                )
            ),
            now=1793001000,
        )
        _ingest(
            conn,
            record(
                listen(
                    play_id=PLAY_B,
                    listened_at=1793002000,
                    ls_device="Gaming PC",
                    ls_device_type="desktop",
                )
            ),
            now=1793002000,
        )
        # Old baseline (1793001000) and new baseline (1793002000)
        old_base = json.dumps(
            {
                "baseline_type": "play_counts",
                "captured_at": 1793001000,
                "submission_client": "play_count_baseline",
                "submission_client_version": "0.1.0",
                "tracks": [
                    {
                        "artist_name": "The Paper Lanterns",
                        "track_name": "Harbor Lights at Noon",
                        "ls_persistent_id": "0A1B2C3D4E5F6071",
                        "play_count": 3,
                    }
                ],
            }
        ).encode("utf-8")
        new_base = json.dumps(
            {
                "baseline_type": "play_counts",
                "captured_at": 1793002000,
                "submission_client": "play_count_baseline",
                "submission_client_version": "0.1.0",
                "tracks": [
                    {
                        "artist_name": "The Paper Lanterns",
                        "track_name": "Harbor Lights at Noon",
                        "ls_persistent_id": "0A1B2C3D4E5F6071",
                        "play_count": 5,
                    }
                ],
            }
        ).encode("utf-8")
        store_import.load_baseline(conn, old_base, now=1793001000, registry=REGISTRY)
        store_import.load_baseline(conn, new_base, now=1793002000, registry=REGISTRY)
        # Old correction made at 1793001000, never undone
        store_correct.make_correction(
            conn,
            client="scrobbler",
            play_id=PLAY_A,
            kind=store_correct.IGNORE,
            amend=None,
            now=1793001000,
            new_id=CORRECTION_A,
            registry=REGISTRY,
        )
        # Old correction made at 1793001000, undone at 1793002500 -> included by --since 1793001500
        store_correct.make_correction(
            conn,
            client="scrobbler",
            play_id=PLAY_B,
            kind=store_correct.IGNORE,
            amend=None,
            now=1793001000,
            new_id=CORRECTION_B,
            registry=REGISTRY,
        )
        store_correct.undo_correction(conn, CORRECTION_B, now=1793002500)

    def test_output_exports_full_generation_without_destination_or_last_json(
        self,
    ) -> None:
        self._seed_store()
        out_dir = self.root / "handoff-full"
        ran = cli.run_cli(self.kit, "export", "--output", str(out_dir))
        self.assertEqual(ran.code, 0, ran.err)
        self.assertIn(f"export written: {out_dir}", ran.out)
        checked = store_generation.checked_generation(out_dir)
        self.assertEqual(len(checked.listens), 2)
        self.assertEqual(len(checked.sidecar.baselines), 2)
        self.assertEqual(len(checked.sidecar.corrections), 2)
        state = store_config.state_dir(self.config)
        self.assertFalse((state / store_export.LAST_NAME).exists())

    def test_output_into_existing_empty_directory_succeeds(self) -> None:
        self._seed_store()
        out_dir = self.root / "empty-dir"
        out_dir.mkdir()
        ran = cli.run_cli(self.kit, "export", "--output", str(out_dir))
        self.assertEqual(ran.code, 0, ran.err)
        self.assertEqual(len(store_generation.checked_generation(out_dir).listens), 2)

    def test_output_with_since_filters_listens_baselines_and_corrections(self) -> None:
        self._seed_store()
        out_dir = self.root / "handoff-since"
        ran = cli.run_cli(
            self.kit, "export", "--output", str(out_dir), "--since", "1793001500"
        )
        self.assertEqual(ran.code, 0, ran.err)
        checked = store_generation.checked_generation(out_dir)
        self.assertEqual(len(checked.listens), 1)
        self.assertEqual(len(checked.sidecar.baselines), 1)
        self.assertEqual(checked.sidecar.baselines[0].captured_at, 1793002000)
        self.assertEqual(len(checked.sidecar.corrections), 1)
        self.assertEqual(checked.sidecar.corrections[0][0], CORRECTION_B)

    def test_cli_flag_combinations_and_non_empty_output_exit_2(self) -> None:
        non_empty = self.root / "non-empty"
        non_empty.mkdir()
        (non_empty / "keep.txt").write_bytes(b"do not overwrite")
        not_a_dir = self.root / "file.txt"
        not_a_dir.write_bytes(b"file")

        cases = [
            ("export", "--since", "2026-12-25"),
            ("export", "--if-due", "--output", str(self.root / "a")),
            ("export", "--if-due", "--output", str(self.root / "b"), "--since", "100"),
            ("export", "--output", str(non_empty)),
            ("export", "--output", str(not_a_dir)),
            ("export", "--output", str(self.root / "c"), "--since", "bad-date"),
        ]
        for argv in cases:
            with self.subTest(argv=argv):
                ran = cli.run_cli(self.kit, *argv)
                self.assertEqual(ran.code, 2)
        self.assertEqual((non_empty / "keep.txt").read_bytes(), b"do not overwrite")

    def test_handoff_os_error_exits_2(self) -> None:
        out_dir = self.root / "fail-os"
        with mock.patch.object(
            store_handoff,
            "write_handoff",
            side_effect=PermissionError(13, "Permission denied"),
        ):
            ran = cli.run_cli(self.kit, "export", "--output", str(out_dir))
        self.assertEqual(ran.code, 2)
        self.assertIn("PermissionError", ran.err)


class CrossMachineMergeTests(unittest.TestCase):
    """Cross-machine handoff merges listens, devices, and correction undos cleanly."""

    def test_merge_deduplicates_preserves_devices_and_propagates_undo(self) -> None:
        machine_a = fixtures.temp_store(self)
        machine_b = fixtures.temp_store(self)
        folder = gen.temp_folder(self)
        now_dt = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)

        shared = record(
            listen(
                play_id=PLAY_A,
                listened_at=1793001000,
                ls_device="MacBook",
                ls_device_type="laptop",
            )
        )
        win_only = record(
            listen(
                play_id=PLAY_B,
                listened_at=1793002000,
                ls_device="Gaming PC",
                ls_device_type="desktop",
            )
        )
        phone_only = record(
            listen(
                play_id=PLAY_C,
                listened_at=1793001500,
                ls_device="Phone",
                ls_device_type="phone",
            )
        )
        _ingest(machine_a, shared, now=1793001000)
        _ingest(machine_a, win_only, now=1793002000)
        _ingest(machine_b, shared, now=1793001000)
        _ingest(machine_b, phone_only, now=1793001500)

        # Machine A makes a correction and exports handoff #1.
        store_correct.make_correction(
            machine_a,
            client="scrobbler",
            play_id=PLAY_A,
            kind=store_correct.IGNORE,
            amend=None,
            now=1793002100,
            new_id=CORRECTION_A,
            registry=REGISTRY,
        )
        bundle_1 = folder / "bundle-1"
        store_handoff.write_handoff(machine_a, output=bundle_1, now=now_dt, since=None)

        results_1 = store_import.import_path(
            machine_b, bundle_1, now=1793002200, registry=REGISTRY
        )
        self.assertTrue(all(r.ok for r in results_1), results_1)
        self.assertEqual(
            machine_b.execute("SELECT count(*) FROM conflicts").fetchone()[0], 0
        )
        devices = {
            r[0]: (r[1], r[2])
            for r in machine_b.execute(
                "SELECT play_id, device, device_type FROM listens"
            ).fetchall()
        }
        self.assertEqual(
            devices,
            {
                PLAY_A: ("MacBook", "laptop"),
                PLAY_B: ("Gaming PC", "desktop"),
                PLAY_C: ("Phone", "phone"),
            },
        )
        undone_before = machine_b.execute(
            "SELECT undone_at FROM corrections WHERE id = ?", (CORRECTION_A,)
        ).fetchone()[0]
        self.assertIsNone(undone_before)

        # Machine A undoes the correction and exports a --since bundle after made_at.
        store_correct.undo_correction(machine_a, CORRECTION_A, now=1793003000)
        bundle_2 = folder / "bundle-2"
        store_handoff.write_handoff(
            machine_a, output=bundle_2, now=now_dt, since=1793002500
        )

        results_2 = store_import.import_path(
            machine_b, bundle_2, now=1793003100, registry=REGISTRY
        )
        self.assertTrue(all(r.ok for r in results_2), results_2)
        undone_after = machine_b.execute(
            "SELECT undone_at FROM corrections WHERE id = ?", (CORRECTION_A,)
        ).fetchone()[0]
        self.assertEqual(undone_after, 1793003000)

        # Re-importing the older bundle (with undone_at=None) must NOT revert the undo.
        store_import.import_path(machine_b, bundle_1, now=1793003200, registry=REGISTRY)
        undone_still = machine_b.execute(
            "SELECT undone_at FROM corrections WHERE id = ?", (CORRECTION_A,)
        ).fetchone()[0]
        self.assertEqual(undone_still, 1793003000)

    def test_baseline_reconcile_edge_branches(self) -> None:
        conn = fixtures.temp_store(self)
        t0, t1 = 1793001000, 1793002000
        for captured_at, count in ((t0, 1), (t1, 2)):
            body = json.dumps(
                {
                    "baseline_type": "play_counts",
                    "captured_at": captured_at,
                    "submission_client": "play_count_baseline",
                    "submission_client_version": "0.1.0",
                    "tracks": [
                        {
                            "artist_name": "The Paper Lanterns",
                            "track_name": "Harbor Lights at Noon",
                            "ls_persistent_id": "0A1B2C3D4E5F6071",
                            "play_count": count,
                        }
                    ],
                }
            ).encode("utf-8")
            store_import.load_baseline(conn, body, now=captured_at, registry=REGISTRY)
        # Play outside (t0, t1] and unmatched play inside (t0, t1].
        _ingest(
            conn,
            record(
                listen(play_id=PLAY_A, listened_at=t0 - 10),
                listen(
                    play_id=PLAY_B,
                    listened_at=t0 + 50,
                    artist="Other Artist",
                    track="Other Track",
                ),
            ),
            now=t1,
        )
        self.assertEqual(
            len(store_baselines.reconcile(conn, coupled_clients=frozenset())), 1
        )
        self.assertEqual(len(store_baselines.reconcile(conn)), 1)


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
