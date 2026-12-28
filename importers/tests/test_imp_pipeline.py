"""Unit and property tests for `imp_pipeline`: shared record building, safety, and ingest."""

from __future__ import annotations

import contextlib
import json
import stat
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from typing import cast

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

settings.register_profile(
    "importers_ci",
    derandomize=True,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile("importers_ci")

_SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import imp_libs  # noqa: E402, F401 - bootstraps store, contract, and shared utilities
import imp_pipeline  # noqa: E402
import store_db  # noqa: E402


class ParseHelpersTest(unittest.TestCase):
    """Timestamp, UUID, and listen-building helpers enforce contract bounds."""

    def test_parse_iso_timestamp_accepts_utc_and_offsets(self) -> None:
        self.assertEqual(
            imp_pipeline.parse_iso_timestamp("2025-03-15T12:30:45Z"),
            1742041845,
        )
        self.assertEqual(
            imp_pipeline.parse_iso_timestamp("2025-03-15T14:30:45+02:00"),
            1742041845,
        )
        self.assertEqual(
            imp_pipeline.parse_iso_timestamp("2025-03-15T12:30:45.999Z"),
            1742041845,
        )

    def test_parse_iso_timestamp_rejects_naive_pre_epoch_and_garbage(self) -> None:
        self.assertIsNone(imp_pipeline.parse_iso_timestamp("2025-03-15T12:30:45"))
        self.assertIsNone(imp_pipeline.parse_iso_timestamp("2001-01-01T00:00:00Z"))
        self.assertIsNone(imp_pipeline.parse_iso_timestamp("not-a-date"))
        self.assertIsNone(imp_pipeline.parse_iso_timestamp(""))

    def test_normalize_uuid_accepts_uppercase_and_rejects_invalid(self) -> None:
        raw = "A1B2C3D4-E5F6-4789-ABCD-0123456789EF"
        self.assertEqual(imp_pipeline.normalize_uuid(raw), raw.lower())
        self.assertIsNone(imp_pipeline.normalize_uuid("not-a-uuid"))
        self.assertIsNone(imp_pipeline.normalize_uuid(""))

    @given(st.text())
    def test_fuzz_parse_iso_timestamp(self, raw: str) -> None:
        result = imp_pipeline.parse_iso_timestamp(raw)
        if result is not None:
            self.assertGreaterEqual(result, imp_pipeline.MIN_LISTENED_AT)
            self.assertLessEqual(result, imp_pipeline.MAX_LISTENED_AT)

    def test_build_listen_includes_optional_fields_and_cleans_whitespace(self) -> None:
        listen = imp_pipeline.build_listen(
            listened_at=1742041845,
            artist_name="  The Velvet Signal  ",
            track_name="  Midnight Static  ",
            release_name="  Night Tapes  ",
            submission_client="listensmith_import_spotify",
            submission_client_version="0.1.0",
            extra_info={
                "music_service": "spotify.com",
                "duration_ms": 210000,
                "duration_played_ms": 205000,
                "origin_url": None,
            },
        )
        self.assertEqual(listen["listened_at"], 1742041845)
        meta = listen["track_metadata"]
        assert isinstance(meta, dict)
        self.assertEqual(meta["artist_name"], "The Velvet Signal")
        self.assertEqual(meta["track_name"], "Midnight Static")
        self.assertEqual(meta["release_name"], "Night Tapes")
        info = meta["additional_info"]
        assert isinstance(info, dict)
        self.assertEqual(info["submission_client"], "listensmith_import_spotify")
        self.assertEqual(info["duration_ms"], 210000)

    def test_build_listen_omits_blank_release_name(self) -> None:
        listen = imp_pipeline.build_listen(
            listened_at=1742041845,
            artist_name="A",
            track_name="B",
            release_name="   ",
            submission_client="listensmith_import_ytm",
            submission_client_version="0.1.0",
        )
        meta = listen["track_metadata"]
        assert isinstance(meta, dict)
        self.assertNotIn("release_name", meta)


class SafeReaderTest(unittest.TestCase):
    """Regular-file and ZIP readers guard against oversize files and traversal."""

    def test_read_regular_bytes_reads_normal_file_and_rejects_oversize(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "data.json"
            path.write_bytes(b"hello")
            self.assertEqual(
                imp_pipeline.read_regular_bytes(path, max_bytes=10), b"hello"
            )
            with self.assertRaises(imp_pipeline.InputError):
                imp_pipeline.read_regular_bytes(path, max_bytes=4)

    def test_read_regular_bytes_rejects_missing_and_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(imp_pipeline.InputError):
                imp_pipeline.read_regular_bytes(root / "missing.json")
            with self.assertRaises(imp_pipeline.InputError):
                imp_pipeline.read_regular_bytes(root)

    def test_redact_secret_covers_raw_and_url_encoded_forms(self) -> None:
        self.assertEqual(imp_pipeline.redact_secret("plain text", ""), "plain text")
        sample = "val+a/b c"
        text = "raw=val+a/b c plus=val%2Ba%2Fb+c pct=val%2Ba%2Fb%20c"
        redacted = imp_pipeline.redact_secret(text, sample)
        self.assertEqual(redacted, "raw=<redacted> plus=<redacted> pct=<redacted>")

    def test_iter_zip_members_filters_matches_and_guards_limits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "export.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("folder/data.json", b"[1, 2]")
                zf.writestr("folder/ignore.txt", b"skip")
                zf.writestr("../escape.json", b"bad")
                zf.writestr("/abs.json", b"bad")
                zf.writestr("C:/drive.json", b"bad")
                zf.writestr("d:\\drive2.json", b"bad")
                link_info = zipfile.ZipInfo("folder/link.json")
                link_info.external_attr = (stat.S_IFLNK | 0o777) << 16
                zf.writestr(link_info, b"/etc/passwd")
            items = list(
                imp_pipeline.iter_zip_members(
                    archive, predicate=lambda name: name.endswith(".json")
                )
            )
            self.assertEqual(items, [("folder/data.json", b"[1, 2]")])

    def test_iter_zip_members_rejects_oversize_member(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "big.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("huge.json", b"x" * 20)
            with self.assertRaises(imp_pipeline.InputError):
                list(
                    imp_pipeline.iter_zip_members(
                        archive,
                        predicate=lambda name: name.endswith(".json"),
                        max_member_bytes=10,
                    )
                )

    def test_iter_zip_members_rejects_bad_zip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "broken.zip"
            bad.write_bytes(b"not a zip")
            with self.assertRaises(imp_pipeline.InputError):
                list(imp_pipeline.iter_zip_members(bad, predicate=lambda _: True))

    def test_iter_zip_members_rejects_missing_and_member_and_total_caps(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(imp_pipeline.InputError):
                list(
                    imp_pipeline.iter_zip_members(
                        root / "absent.zip", predicate=lambda _: True
                    )
                )
            archive = root / "many.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("a.json", b"123456")
                zf.writestr("b.json", b"123456")
            with self.assertRaises(imp_pipeline.InputError):
                list(
                    imp_pipeline.iter_zip_members(
                        archive, predicate=lambda _: True, max_members=1
                    )
                )
            with self.assertRaises(imp_pipeline.InputError):
                list(
                    imp_pipeline.iter_zip_members(
                        archive, predicate=lambda _: True, max_total_bytes=10
                    )
                )


class BatchAndDeliverTest(unittest.TestCase):
    """Batching, store ingestion, `--out` export, and `--dry-run` work end to end."""

    def _sample_listens(self, count: int) -> list[dict[str, object]]:
        return [
            imp_pipeline.build_listen(
                listened_at=1742041845 + idx,
                artist_name="The Paper Lanterns",
                track_name=f"Signal {idx}",
                release_name="First Light",
                submission_client="listensmith_import_spotify",
                submission_client_version="0.1.0",
            )
            for idx in range(count)
        ]

    def test_chunk_submissions_splits_at_batch_limit(self) -> None:
        listens = self._sample_listens(5)
        batches = imp_pipeline.chunk_submissions(listens, max_batch=2)
        self.assertEqual(
            [len(cast(list[object], b["payload"])) for b in batches], [2, 2, 1]
        )
        self.assertTrue(all(b["listen_type"] == "import" for b in batches))
        with self.assertRaises(ValueError):
            imp_pipeline.chunk_submissions(listens, max_batch=0)
        with self.assertRaises(ValueError):
            imp_pipeline.chunk_submissions(listens, max_batch=1001)

    def test_deliver_to_store_ingests_and_deduplicates_on_reimport(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            outcome = imp_pipeline.ParseOutcome(
                source="spotify",
                listens=tuple(self._sample_listens(3)),
                skipped={"too_short": 2},
                errors=(),
            )
            first = imp_pipeline.deliver_to_store(outcome, db_path, now=1742050000)
            self.assertEqual(
                (first.accepted, first.repeats, first.conflicts), (3, 0, 0)
            )
            self.assertEqual(first.refused, 0)

            second = imp_pipeline.deliver_to_store(outcome, db_path, now=1742050010)
            self.assertEqual(
                (second.accepted, second.repeats, second.conflicts), (0, 3, 0)
            )

            conn = store_db.open_readonly(db_path, timeout=5.0)
            assert conn is not None
            with contextlib.closing(conn):
                rows = conn.execute("SELECT COUNT(*) FROM listens").fetchone()
            self.assertEqual(rows[0], 3)

    def test_deliver_to_dir_writes_valid_import_json_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "batches"
            outcome = imp_pipeline.ParseOutcome(
                source="ytm",
                listens=tuple(self._sample_listens(3)),
                skipped={},
                errors=(),
            )
            summary = imp_pipeline.deliver_to_dir(outcome, out_dir, max_batch=2)
            self.assertEqual(summary.written_files, 2)
            self.assertEqual(summary.accepted, 3)
            files = sorted(out_dir.glob("*.json"))
            self.assertEqual(len(files), 2)
            first_body = json.loads(files[0].read_text(encoding="utf-8"))
            self.assertEqual(first_body["listen_type"], "import")
            self.assertEqual(len(first_body["payload"]), 2)

    def test_refused_batches_and_summary_formatting(self) -> None:
        bad_listen: dict[str, object] = {
            "listened_at": 100,  # below contract minimum
            "track_metadata": {"artist_name": "A", "track_name": "B"},
        }
        outcome = imp_pipeline.ParseOutcome(
            source="spotify",
            listens=(bad_listen,),
            skipped={"too_short": 0},
            errors=(),
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store_res = imp_pipeline.deliver_to_store(
                outcome, root / "listens.sqlite3", now=1742050000
            )
            self.assertEqual(store_res.refused, 1)
            self.assertTrue(store_res.errors)

            dir_res = imp_pipeline.deliver_to_dir(outcome, root / "out")
            self.assertEqual(dir_res.refused, 1)
            self.assertTrue(dir_res.errors)

        dry_res = imp_pipeline.dry_run_summary(outcome)
        self.assertEqual(dry_res.refused, 1)
        self.assertTrue(dry_res.errors)

        text = imp_pipeline.format_summary(
            imp_pipeline.ImportSummary(
                source="spotify",
                parsed=10,
                accepted=8,
                repeats=2,
                conflicts=0,
                refused=0,
                written_files=2,
                skipped={"too_short": 4, "podcast": 0},
                errors=("batch 1 refused",),
                dry_run=False,
            )
        )
        self.assertIn("spotify", text)
        self.assertIn("8 accepted", text)
        self.assertIn("2 repeats", text)
        self.assertIn("wrote 2 batch file(s)", text)
        self.assertIn("too_short=4", text)
        self.assertNotIn("podcast=0", text)
        self.assertIn("error: batch 1 refused", text)

        no_skips_text = imp_pipeline.format_summary(
            imp_pipeline.ImportSummary(
                source="ytm",
                parsed=1,
                accepted=1,
                repeats=0,
                conflicts=0,
                refused=0,
                written_files=0,
                skipped={"non_ytm": 0},
                errors=(),
                dry_run=True,
            )
        )
        self.assertIn("(dry-run)", no_skips_text)
        self.assertNotIn("skipped:", no_skips_text)

    def test_build_listen_rejects_lone_surrogates_and_iso_max_bound(self) -> None:
        self.assertIsNone(imp_pipeline.clamp_duration_ms(None))
        self.assertIsNone(imp_pipeline.clamp_duration_ms(-1))
        self.assertIsNone(
            imp_pipeline.clamp_duration_ms(imp_pipeline.MAX_DURATION_MS + 1)
        )
        self.assertEqual(
            imp_pipeline.parse_iso_timestamp("9999-12-31T23:59:59Z"),
            imp_pipeline.MAX_LISTENED_AT,
        )
        with self.assertRaises(imp_pipeline.InputError):
            imp_pipeline.build_listen(
                listened_at=1742041800,
                artist_name="Bad\ud800Artist",
                track_name="Track",
                submission_client="c",
                submission_client_version="0.1.0",
            )
        with self.assertRaises(imp_pipeline.InputError):
            imp_pipeline.build_listen(
                listened_at=1742041800,
                artist_name="Artist",
                track_name="Track",
                submission_client="c",
                submission_client_version="0.1.0",
                extra_info={"origin_url": "https://example.org/\ud800"},
            )

    def test_deliver_to_dir_names_written_batches_sequentially_after_refusal(
        self,
    ) -> None:
        bad_listen: dict[str, object] = {
            "listened_at": 100,  # below contract minimum
            "track_metadata": {"artist_name": "A", "track_name": "B"},
        }
        good_one = imp_pipeline.build_listen(
            listened_at=1742041800,
            artist_name="Glass Harbor",
            track_name="Tidepool",
            submission_client="c",
            submission_client_version="0.1.0",
        )
        good_two = imp_pipeline.build_listen(
            listened_at=1742042000,
            artist_name="Glass Harbor",
            track_name="Harbor Lights",
            submission_client="c",
            submission_client_version="0.1.0",
        )
        page1 = imp_pipeline.ParseOutcome("spotify", (bad_listen, good_one), {}, ())
        page2 = imp_pipeline.ParseOutcome("spotify", (good_two,), {}, ())
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "batches"
            res1 = imp_pipeline.deliver_to_dir(page1, out_dir, max_batch=1)
            self.assertEqual(
                (res1.refused, res1.accepted, res1.written_files), (1, 1, 1)
            )
            self.assertIn("batch 1 refused", res1.errors[0])
            first_file = out_dir / "spotify-import-00001.json"
            self.assertTrue(first_file.exists())
            self.assertFalse((out_dir / "spotify-import-00002.json").exists())

            res2 = imp_pipeline.deliver_to_dir(
                page2, out_dir, max_batch=1, start_index=1 + res1.written_files
            )
            self.assertEqual(res2.written_files, 1)
            second_file = out_dir / "spotify-import-00002.json"
            self.assertTrue(second_file.exists())
            self.assertIn("Tidepool", first_file.read_text(encoding="utf-8"))
            self.assertIn("Harbor Lights", second_file.read_text(encoding="utf-8"))


if __name__ == "__main__":  # pragma: no cover - direct unittest entry point
    unittest.main()
