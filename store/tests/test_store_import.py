"""`store_import`: records, folders, baselines and export generations."""

from __future__ import annotations

import json
import stat
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_fixtures as fixtures  # noqa: E402 - the suite's bootstrap
from _store_fixtures import NOW, PLAY_A, PLAY_B, REGISTRY  # noqa: E402
import _store_export_fixtures as gen  # noqa: E402 - after the bootstrap
import contract  # noqa: E402 - on sys.path once fixtures is imported
import store_generation  # noqa: E402 - on sys.path once fixtures is imported
import store_import  # noqa: E402 - on sys.path once fixtures is imported
import store_ingest  # noqa: E402 - on sys.path once fixtures is imported
import store_layout  # noqa: E402 - on sys.path once fixtures is imported

#: A restore's corrections detail: one superseded, and a second restore of the same.
SUPERSEDED_ONE = "corrections: 2 added, 0 already held, 1 superseded"
HELD_AGAIN = "corrections: 0 added, 2 already held, 0 superseded"


class ImportFolderTest(unittest.TestCase):
    """A folder of files: each `*.json` file is one item, decided by its shape."""

    def test_valid_samples_import_and_playing_now_is_refused(self) -> None:
        conn = fixtures.temp_store(self)
        results = gen.import_all(conn, gen.VALID)
        self.assertEqual([r.path for r in results], sorted(gen.VALID.iterdir()))
        for result in results:
            with self.subTest(sample=result.path.name):
                if result.path.name.startswith("playing-now"):
                    self.assertEqual((result.kind, result.ok), ("listens", False))
                    self.assertIn(store_ingest.PLAYING_NOW_MESSAGE, result.detail)
                elif result.path.name.startswith("baseline"):
                    self.assertEqual((result.kind, result.ok), ("baseline", True))
                    self.assertEqual(result.detail, store_import.LOADED)
                else:
                    self.assertEqual((result.kind, result.ok), ("listens", True))
                    self.assertRegex(
                        result.detail, r"^[1-9]\d* accepted, 0 repeats, 0 c"
                    )

    def test_a_second_import_reports_repeats_only(self) -> None:
        conn = fixtures.temp_store(self)
        gen.import_all(conn, gen.VALID)
        before = gen.snapshot(conn)
        results = gen.import_all(conn, gen.VALID)
        self.assertEqual(gen.snapshot(conn), before)
        for result in results:
            with self.subTest(sample=result.path.name):
                if result.kind == "baseline":
                    self.assertEqual(result.detail, store_import.ALREADY_HELD)
                elif result.ok:
                    self.assertRegex(
                        result.detail, r"^0 accepted, [1-9]\d* repeats, 0 c"
                    )

    def test_unknown_files_are_reported_and_the_rest_still_import(self) -> None:
        folder = gen.temp_folder(self)
        (folder / "a.json").write_bytes(
            fixtures.record(fixtures.listen(play_id=PLAY_A))
        )
        (folder / "b.json").write_bytes(b'{"greeting": "invented"}')
        (folder / "c.json").write_bytes(b"\xff not json")
        (folder / "d.json").write_bytes(gen.BASELINE_SAMPLE.read_bytes())
        (folder / "e.txt").write_bytes(b"invented notes")
        (folder / ".DS_Store").write_bytes(b"\0invented")
        (folder / "f").mkdir()
        (folder / "g.json").symlink_to(folder / "a.json")
        special = ("unknown", True, store_import.SKIPPED_SPECIAL)
        expected = {
            "a.json": ("listens", True, "1 accepted, 0 repeats, 0 conflicts"),
            "b.json": ("unknown", False, store_import.UNKNOWN_SHAPE),
            "c.json": ("unknown", False, store_ingest.NOT_JSON_MESSAGE),
            "d.json": ("baseline", True, store_import.LOADED),
            "e.txt": ("unknown", True, store_import.SKIPPED_FILE),
            ".DS_Store": ("unknown", True, store_import.SKIPPED_FILE),
            "f": ("unknown", True, store_import.SKIPPED_FOLDER),
            "g.json": special,
        }
        if sys.platform != "win32":
            gen.make_fifo(self, folder / "h.json")  # read, it would block the import
            expected["h.json"] = special
        results = gen.import_bounded(self, folder)
        found = {r.path.name: (r.kind, r.ok, r.detail) for r in results}
        self.assertEqual(found, expected)
        self.assertEqual([r.path.name for r in results], sorted(found))

    def test_a_named_fifo_or_an_oversized_file_is_refused_unread(self) -> None:
        folder = gen.temp_folder(self)
        (folder / "big.json").write_bytes(b"[" + b" " * 9 + b"]")
        if sys.platform == "win32":
            (folder / "queue.json").write_bytes(b"{}")
            fake_stat = mock.Mock(st_mode=stat.S_IFIFO | 0o600)
            with (
                mock.patch.object(store_generation, "MAX_READ_BYTES", 10),
                mock.patch.object(store_generation.os, "fstat", return_value=fake_stat),
            ):
                [result] = gen.import_bounded(self, folder / "queue.json")
                self.assertEqual((result.kind, result.ok), ("unknown", False))
                self.assertEqual(
                    result.detail,
                    store_import.UNREADABLE + store_generation.NOT_REGULAR,
                )
            with mock.patch.object(store_generation, "MAX_READ_BYTES", 10):
                [result] = gen.import_bounded(self, folder / "big.json")
                self.assertEqual((result.kind, result.ok), ("unknown", False))
                self.assertEqual(
                    result.detail,
                    store_import.UNREADABLE + store_generation.TOO_LARGE,
                )
            return
        gen.make_fifo(self, folder / "queue.json")
        with mock.patch.object(store_generation, "MAX_READ_BYTES", 10):
            for name, reason in (
                ("queue.json", store_generation.NOT_REGULAR),
                ("big.json", store_generation.TOO_LARGE),
            ):
                with self.subTest(name=name):
                    [result] = gen.import_bounded(self, folder / name)
                    self.assertEqual((result.kind, result.ok), ("unknown", False))
                    self.assertEqual(result.detail, store_import.UNREADABLE + reason)

    def test_a_missing_path_is_one_unreadable_item(self) -> None:
        conn = fixtures.temp_store(self)
        missing = gen.temp_folder(self) / "absent.json"
        [result] = gen.import_all(conn, missing)
        self.assertEqual(
            (result.path, result.kind, result.ok), (missing, "unknown", False)
        )
        self.assertTrue(result.detail.startswith(store_import.UNREADABLE))

    def test_a_folder_that_cannot_be_listed_or_searched_is_unreadable(self) -> None:
        if sys.platform == "win32":
            folder = gen.temp_folder(self) / "closed"
            folder.mkdir()
            (folder / "a.json").write_bytes(b"{}")
            with mock.patch.object(
                Path, "iterdir", side_effect=PermissionError("denied")
            ):
                [result] = gen.import_all(fixtures.temp_store(self), folder)
                self.assertEqual((result.kind, result.ok), ("unknown", False))
                self.assertTrue(result.detail.startswith(store_import.UNREADABLE))
            with mock.patch.object(
                Path, "lstat", side_effect=PermissionError("denied")
            ):
                [result] = gen.import_all(fixtures.temp_store(self), folder)
                self.assertEqual((result.kind, result.ok), ("unknown", False))
                self.assertTrue(result.detail.startswith(store_import.UNREADABLE))
            return
        for mode in (0, 0o400):  # neither listed nor searched, then listed only
            with self.subTest(mode=oct(mode)):
                folder = gen.temp_folder(self) / "closed"
                folder.mkdir()
                (folder / "a.json").write_bytes(b"{}")
                folder.chmod(mode)
                self.addCleanup(folder.chmod, 0o700)
                [result] = gen.import_all(fixtures.temp_store(self), folder)
                self.assertEqual((result.kind, result.ok), ("unknown", False))
                self.assertTrue(result.detail.startswith(store_import.UNREADABLE))

    def test_a_refused_record_reports_its_findings(self) -> None:
        entry = fixtures.listen(play_id=PLAY_A)
        metadata = entry["track_metadata"]
        assert isinstance(metadata, dict)
        del metadata["track_name"]
        path = gen.temp_folder(self) / "invalid.json"
        path.write_bytes(fixtures.record(entry))
        [result] = gen.import_all(fixtures.temp_store(self), path)
        self.assertEqual((result.kind, result.ok), ("listens", False))
        self.assertIn("payload/0/track_metadata", result.detail)
        self.assertIn("track_name", result.detail)


class BaselineTest(unittest.TestCase):
    """A baseline is loaded once by its SHA-256 and never becomes a listen."""

    def test_a_baseline_loads_once_then_is_already_held(self) -> None:
        conn = fixtures.temp_store(self)
        body = gen.BASELINE_SAMPLE.read_bytes()
        first = store_import.load_baseline(conn, body, now=NOW, registry=REGISTRY)
        second = store_import.load_baseline(conn, body, now=NOW + 1, registry=REGISTRY)
        self.assertEqual(
            (first, second), (store_import.LOADED, store_import.ALREADY_HELD)
        )
        rows = conn.execute(
            "SELECT body, sha256, captured_at, loaded_at FROM baselines"
        )
        captured = json.loads(body)["captured_at"]
        self.assertEqual(rows.fetchall(), [(body, gen.sha(body), captured, NOW)])

    def test_a_baseline_never_becomes_a_listen(self) -> None:
        conn = fixtures.temp_store(self)
        store_import.load_baseline(
            conn, gen.BASELINE_SAMPLE.read_bytes(), now=NOW, registry=REGISTRY
        )
        for table in ("submissions", "listens"):
            with self.subTest(table=table):
                self.assertIsNone(conn.execute(f"SELECT 1 FROM {table}").fetchone())

    def test_an_invalid_baseline_is_refused_with_its_finding_path(self) -> None:
        conn = fixtures.temp_store(self)
        sample = contract.SAMPLES_DIR / "invalid" / "baseline-negative-count.json"
        body = sample.read_bytes()
        [expected] = contract.validate_baseline(json.loads(body), REGISTRY)
        with self.assertRaises(store_import.BaselineRefused) as caught:
            store_import.load_baseline(conn, body, now=NOW, registry=REGISTRY)
        self.assertEqual(caught.exception.findings, (expected,))
        self.assertEqual(str(caught.exception), store_import.BASELINE_REFUSED)
        [result] = gen.import_all(conn, sample)
        self.assertEqual((result.kind, result.ok), ("baseline", False))
        self.assertIn(f"{expected.path}: ", result.detail)
        self.assertTrue(gen.is_empty(conn))

    def test_a_body_that_is_not_json_is_refused(self) -> None:
        conn = fixtures.temp_store(self)
        with self.assertRaises(store_import.BaselineRefused) as caught:
            store_import.load_baseline(conn, b"\xff", now=NOW, registry=REGISTRY)
        findings = caught.exception.findings
        self.assertEqual(
            findings, (contract.Finding("", store_ingest.NOT_JSON_MESSAGE),)
        )
        described = store_import.describe_findings(findings)
        self.assertIn(f"{store_import.WHOLE_DOCUMENT}: ", described)


class RestoreTest(unittest.TestCase):
    """An export generation restores exactly, and only when every hash matches."""

    def test_a_generation_restores_into_an_empty_store(self) -> None:
        source = gen.populated(self)
        generation = gen.write_generation(source, gen.temp_folder(self))
        target = fixtures.temp_store(self)
        results = gen.import_all(target, generation)
        self.assertTrue(all(r.ok for r in results), results)
        kinds = ["listens"] * 3 + ["generation", "baseline"]
        self.assertEqual([r.kind for r in results], kinds)
        self.assertEqual(gen.snapshot(target), gen.snapshot(source))

    def test_restoring_again_changes_nothing(self) -> None:
        generation = gen.write_generation(gen.populated(self), gen.temp_folder(self))
        target = fixtures.temp_store(self)
        gen.restore(target, generation)
        before = gen.snapshot(target)
        details = [r.detail for r in gen.restore(target, generation)]
        self.assertEqual(gen.snapshot(target), before)
        self.assertTrue(all(d.startswith("0 accepted") for d in details[:3]), details)
        self.assertEqual(details[3:], [HELD_AGAIN, store_import.ALREADY_HELD])

    def test_export_and_restore_with_native_and_foreign_listens_is_idempotent(
        self,
    ) -> None:
        source = gen.populated(self)
        minimal_foreign: dict[str, object] = {
            "listened_at": 1793001000,
            "track_metadata": {
                "artist_name": "The Paper Lanterns",
                "track_name": "Harbor Lights at Noon",
            },
        }
        player_foreign: dict[str, object] = {
            "listened_at": 1793002000,
            "track_metadata": {
                "artist_name": "The Paper Lanterns",
                "track_name": "Lantern Rain",
                "additional_info": {"media_player": "Navidrome"},
            },
        }
        store_ingest.ingest(
            source,
            fixtures.record(minimal_foreign, player_foreign),
            now=NOW + 10,
            registry=REGISTRY,
        )
        generation = gen.write_generation(source, gen.temp_folder(self))
        before = gen.snapshot(source)
        results = gen.restore(source, generation)
        self.assertEqual(gen.snapshot(source), before)
        listen_results = [r for r in results if r.kind == "listens"]
        self.assertEqual(len(listen_results), 4)
        for item in listen_results:
            self.assertTrue(item.ok, item)
            self.assertRegex(item.detail, r"^0 accepted, [1-9]\d* repeats, 0 c")

    def test_a_restore_leaves_one_active_correction_per_play(self) -> None:
        generation = gen.write_generation(gen.populated(self), gen.temp_folder(self))
        later = [(gen.FIX_1, NOW + 5), (gen.FIX_2, None), (gen.FIX_3, NOW + 5)]
        tie = [(gen.FIX_1, NOW + 5), (gen.FIX_2, NOW + 5), (gen.FIX_3, None)]
        for own_made_at, expected in ((NOW + 1, later), (NOW + 5, tie)):
            with self.subTest(own_made_at=own_made_at):
                target = fixtures.temp_store(self)
                body = fixtures.record(fixtures.listen(play_id=PLAY_A))
                store_ingest.ingest(target, body, now=NOW, registry=REGISTRY)
                gen.correct(target, gen.FIX_3, own_made_at)
                details = [r.detail for r in gen.restore(target, generation)]
                self.assertIn(SUPERSEDED_ONE, details)
                self.assertEqual(gen.undone_by_id(target), expected)
                before = gen.snapshot(target)
                details = [r.detail for r in gen.restore(target, generation)]
                self.assertIn(HELD_AGAIN, details)
                self.assertEqual(gen.snapshot(target), before)

    def test_listens_files_restore_in_submission_id_order(self) -> None:
        generation = gen.temp_folder(self) / "gen"
        names = ["listens/99999999.json", "listens/100000000.json"]
        files = {
            names[0]: fixtures.record(fixtures.listen(play_id=PLAY_A)),
            names[1]: fixtures.record(fixtures.listen(play_id=PLAY_A, heard=12)),
            store_layout.SIDECAR_NAME: gen.sidecar_of([], []),
        }
        gen.write_layout(generation, files)
        results = gen.restore(fixtures.temp_store(self), generation)
        self.assertEqual([r.path for r in results[:2]], [generation / n for n in names])
        first, second = (r.detail for r in results[:2])
        self.assertEqual((first[0], second[0], second[-11:]), ("1", "0", "1 conflicts"))

    def test_a_baseline_whose_captured_at_differs_is_refused(self) -> None:
        generation = gen.temp_folder(self) / "gen"
        body = gen.BASELINE_SAMPLE.read_bytes()
        entry = gen.baseline_entry(body, NOW, shift=1)
        files = gen.baseline_files(body)
        files[store_layout.SIDECAR_NAME] = gen.sidecar_of([], [entry])
        gen.write_layout(generation, files, baselines=1)
        target = fixtures.temp_store(self)
        [_, baseline] = gen.restore(target, generation)
        self.assertEqual((baseline.kind, baseline.ok), ("baseline", False))
        self.assertEqual(baseline.path, generation / next(iter(files)))
        self.assertEqual(baseline.detail, store_import.CAPTURED_MISMATCH)
        self.assertTrue(gen.is_empty(target))

    def test_a_refused_listens_file_and_a_bad_baseline_do_not_stop_the_rest(
        self,
    ) -> None:
        generation = gen.temp_folder(self) / "gen"
        playing = fixtures.record(
            fixtures.listen(play_id=PLAY_A), listen_type="playing_now"
        )
        good = fixtures.record(fixtures.listen(play_id=PLAY_B))
        sample = gen.BASELINE_SAMPLE.read_bytes()
        bodies = (sample + b" ", sample)  # two baselines; the first states a wrong time
        wrong = gen.baseline_entry(bodies[0], NOW, shift=1)
        baselines = [wrong, gen.baseline_entry(bodies[1], NOW)]
        files = {
            "listens/00000001.json": playing,
            "listens/00000002.json": good,
            store_layout.SIDECAR_NAME: gen.sidecar_of([], baselines),
            **gen.baseline_files(*bodies),
        }
        gen.write_layout(generation, files, baselines=2)
        results = gen.restore(fixtures.temp_store(self), generation)
        self.assertEqual([r.ok for r in results], [False, True, True, False, True])
        self.assertEqual(results[3].detail, store_import.CAPTURED_MISMATCH)
        self.assertEqual(results[4].detail, store_import.LOADED)

    def test_an_invalid_baseline_in_a_generation_is_refused_alone(self) -> None:
        generation = gen.temp_folder(self) / "gen"
        body = b'{"baseline_type": "play_counts"}'
        entry = {"sha256": gen.sha(body), "captured_at": NOW, "loaded_at": NOW}
        files = gen.baseline_files(body)
        files[store_layout.SIDECAR_NAME] = gen.sidecar_of([], [entry])
        gen.write_layout(generation, files, baselines=1)
        [corrections, baseline] = gen.restore(fixtures.temp_store(self), generation)
        self.assertTrue(corrections.ok)
        self.assertEqual((baseline.kind, baseline.ok), ("baseline", False))
        self.assertTrue(baseline.detail.startswith(store_import.REFUSED))


class SummaryTest(unittest.TestCase):
    """`summary_lines`: one line per item, then the totals."""

    def test_one_line_per_item_then_the_totals(self) -> None:
        item = store_import.ItemResult
        results = [
            item(Path("a.json"), "listens", True, "1 accepted, 0 repeats, 0 conflicts"),
            item(Path("b.json"), "unknown", False, store_import.UNKNOWN_SHAPE),
            item(Path("c.json"), "baseline", True, store_import.LOADED),
        ]
        lines = store_import.summary_lines(results)
        self.assertEqual(len(lines), 4)
        for line, result in zip(lines, results, strict=False):
            with self.subTest(path=str(result.path)):
                self.assertIn(str(result.path), line)
                self.assertIn(result.detail, line)
        self.assertEqual(lines[-1], "3 items: 2 ok, 1 refused")
        self.assertEqual(store_import.summary_lines([]), ["0 items: 0 ok, 0 refused"])


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
