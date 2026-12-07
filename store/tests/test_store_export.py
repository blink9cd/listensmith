"""`store_export`: the daily export of seven restorable generations."""

from __future__ import annotations

import json
import os
import sqlite3
import stat
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_fixtures as fixtures  # noqa: E402 - the suite's bootstrap
from _store_fixtures import NOW, PLAY_A, PLAY_B, REGISTRY  # noqa: E402
import _store_export_fixtures as gen  # noqa: E402 - after the bootstrap
import atomic_write  # noqa: E402 - on sys.path once fixtures is imported
import run_lock  # noqa: E402 - on sys.path once fixtures is imported
import store_export  # noqa: E402 - on sys.path once fixtures is imported
import store_generation  # noqa: E402 - on sys.path once fixtures is imported
import store_import  # noqa: E402 - on sys.path once fixtures is imported
import store_ingest  # noqa: E402 - on sys.path once fixtures is imported
import store_layout  # noqa: E402 - on sys.path once fixtures is imported

#: The invented export time every single-run test uses, and its generation's name.
WHEN = datetime(2026, 11, 9, 5, 40, tzinfo=timezone.utc)
WHEN_NAME = "listensmith-export-20261109T054000"
#: A local zone eight hours behind UTC, for the local-date rule.
WEST = timezone(timedelta(hours=-8))
LAST = "last.json"
PRIVATE_FILE = 0o600
PRIVATE_FOLDER = 0o700


def two_listen_store(test: unittest.TestCase) -> sqlite3.Connection:
    """A store holding two submissions, a correction and a baseline."""
    conn = fixtures.temp_store(test)
    for play_id in (PLAY_A, PLAY_B):
        body = fixtures.record(fixtures.listen(play_id=play_id), listen_type="single")
        store_ingest.ingest(conn, body, now=NOW, registry=REGISTRY)
    gen.correct(conn, gen.FIX_1, NOW)
    store_import.load_baseline(
        conn, gen.BASELINE_SAMPLE.read_bytes(), now=NOW + 9, registry=REGISTRY
    )
    return conn


def files_under(folder: Path) -> set[str]:
    """Every file under `folder` by its relative POSIX name."""
    return {
        path.relative_to(folder).as_posix()
        for path in folder.rglob("*")
        if path.is_file()
    }


def mode_of(path: Path) -> int:
    """The permission bits of `path`."""
    return stat.S_IMODE(path.stat().st_mode)


def run(
    conn: sqlite3.Connection,
    destination: Path,
    state: Path,
    now: datetime = WHEN,
    *,
    if_due: bool = False,
) -> store_export.ExportResult:
    """`run_export` with the test's folders."""
    return store_export.run_export(
        conn, destination=destination, state_dir=state, now=now, if_due=if_due
    )


def make_generation(destination: Path, name: str) -> Path:
    """A complete generation folder named `name`: just a valid-format manifest."""
    folder = destination / name
    gen.write_layout(folder, {store_layout.SIDECAR_NAME: gen.sidecar_of([], [])})
    return folder


class GenerationTest(unittest.TestCase):
    """`write_generation` writes the export layout, privately, and import restores it."""

    def setUp(self) -> None:
        self.conn = two_listen_store(self)
        self.destination = gen.temp_folder(self)
        self.generation = store_export.write_generation(
            self.conn, self.destination, WHEN
        )

    def test_the_generation_has_the_layout_and_private_modes(self) -> None:
        self.assertEqual(self.generation, self.destination / WHEN_NAME)
        names = files_under(self.generation)
        listens = {
            f"{store_layout.LISTENS_DIR}/{store_layout.LISTEN_FILE_FORMAT.format(i)}"
            for i in (1, 2)
        }
        body = gen.BASELINE_SAMPLE.read_bytes()
        expected = {store_layout.MANIFEST_NAME, store_layout.SIDECAR_NAME} | listens
        self.assertEqual(names, expected | set(gen.baseline_files(body)))
        if os.name == "posix":
            for name in names:
                with self.subTest(file=name):
                    self.assertEqual(mode_of(self.generation / name), PRIVATE_FILE)
            inner = (store_layout.LISTENS_DIR, store_layout.BASELINES_DIR)
            for folder in (
                self.generation,
                *(self.generation / name for name in inner),
            ):
                self.assertEqual(mode_of(folder), PRIVATE_FOLDER)
        self.assertEqual(sorted(self.destination.iterdir()), [self.generation])

    def test_each_listens_file_is_its_submission_body(self) -> None:
        rows = self.conn.execute("SELECT id, body FROM submissions ORDER BY id")
        for submission_id, body in rows:
            name = store_layout.LISTEN_FILE_FORMAT.format(submission_id)
            path = self.generation / store_layout.LISTENS_DIR / name
            self.assertEqual(path.read_bytes(), body)

    def test_the_manifest_and_sidecar_parse_with_their_counts(self) -> None:
        manifest = store_layout.parse_manifest(
            (self.generation / store_layout.MANIFEST_NAME).read_bytes()
        )
        self.assertEqual(manifest.counts, (2, 1, 1))
        self.assertEqual(
            set(manifest.files), files_under(self.generation) - {"manifest.json"}
        )
        document = json.loads(
            (self.generation / store_layout.MANIFEST_NAME).read_text()
        )
        self.assertEqual(document["created_at"], int(WHEN.timestamp()))
        sidecar = store_layout.parse_sidecar(
            (self.generation / store_layout.SIDECAR_NAME).read_bytes()
        )
        self.assertEqual(len(sidecar.corrections), 1)
        body = gen.BASELINE_SAMPLE.read_bytes()
        [(name, written)] = gen.baseline_files(body).items()
        self.assertEqual(sidecar.baselines[0].sha256, gen.sha(body))
        self.assertEqual((self.generation / name).read_bytes(), written)

    def test_import_restores_the_generation_into_an_empty_store(self) -> None:
        target = fixtures.temp_store(self)
        results = store_import.import_path(
            target, self.generation, now=NOW + 100, registry=REGISTRY
        )
        self.assertTrue(all(result.ok for result in results))
        before, after = gen.snapshot(self.conn), gen.snapshot(target)
        for table in ("listens", "conflicts", "corrections", "baselines"):
            with self.subTest(table=table):
                self.assertEqual(after[table], before[table])
        held = "SELECT id, body FROM submissions ORDER BY id"
        self.assertEqual(
            target.execute(held).fetchall(), self.conn.execute(held).fetchall()
        )

    def test_an_existing_generation_folder_is_never_replaced(self) -> None:
        with self.assertRaises(store_export.ExportError):
            store_export.write_generation(self.conn, self.destination, WHEN)
        self.assertEqual(sorted(self.destination.iterdir()), [self.generation])


class ReservationTest(unittest.TestCase):
    """The final name is reserved by an exclusive mkdir before the build, never raced."""

    def setUp(self) -> None:
        self.conn = two_listen_store(self)
        self.destination = gen.temp_folder(self)
        self.final = self.destination / WHEN_NAME
        self.real_build = store_export.build

    def write(self) -> None:
        """`write_generation` at `WHEN` into the test's destination."""
        store_export.write_generation(self.conn, self.destination, WHEN)

    def test_an_empty_folder_at_the_name_is_refused_and_left(self) -> None:
        self.final.mkdir()
        with self.assertRaises(store_export.ExportError):
            self.write()
        self.assertEqual(list(self.final.iterdir()), [])
        self.assertEqual(list(self.destination.iterdir()), [self.final])

    def test_the_name_is_held_while_the_generation_builds(self) -> None:
        held: list[bool] = []

        def watching(
            conn: sqlite3.Connection, staging: Path, now: datetime
        ) -> dict[str, str]:
            held.append(self.final.is_dir())
            return self.real_build(conn, staging, now)

        with mock.patch.object(store_export, "build", watching):
            self.write()
        self.assertEqual(held, [True])
        self.assertTrue(store_generation.is_generation(self.final))

    def test_a_reservation_filled_by_another_writer_is_left(self) -> None:
        def intruding(
            conn: sqlite3.Connection, staging: Path, now: datetime
        ) -> dict[str, str]:
            (self.final / "theirs").write_bytes(b"")
            return self.real_build(conn, staging, now)

        with mock.patch.object(store_export, "build", intruding):
            with self.assertRaises(store_export.ExportError):
                self.write()
        self.assertEqual(files_under(self.final), {"theirs"})

    def test_an_unwritable_destination_is_refused(self) -> None:
        if sys.platform == "win32":
            with mock.patch("os.mkdir", side_effect=PermissionError("denied")):
                self.assertRaises(store_export.ExportError, self.write)
        else:
            self.destination.chmod(0o500)
            self.addCleanup(self.destination.chmod, PRIVATE_FOLDER)
            self.assertRaises(store_export.ExportError, self.write)
        self.assertEqual(list(self.destination.iterdir()), [])


class RefusalTest(unittest.TestCase):
    """What `write_generation` and `run_export` refuse, leaving no success behind."""

    def setUp(self) -> None:
        self.conn = two_listen_store(self)
        self.destination = gen.temp_folder(self)
        self.state = gen.temp_folder(self) / "state"

    def test_a_missing_destination_raises_and_writes_no_last_json(self) -> None:
        with self.assertRaises(store_export.ExportError):
            run(self.conn, self.destination / "absent", self.state)
        self.assertFalse((self.state / LAST).exists())

    def test_a_destination_that_is_a_file_is_refused(self) -> None:
        not_folder = self.destination / "a-file"
        not_folder.write_bytes(b"")
        with self.assertRaises(store_export.ExportError):
            store_export.write_generation(self.conn, not_folder, WHEN)

    def test_a_naive_time_is_refused(self) -> None:
        naive = WHEN.replace(tzinfo=None)
        for call in (
            lambda: store_export.generation_name(naive),
            lambda: store_export.write_generation(self.conn, self.destination, naive),
            lambda: run(self.conn, self.destination, self.state, naive),
        ):
            with self.subTest(call=call), self.assertRaises(ValueError):
                call()
        self.assertEqual(list(self.destination.iterdir()), [])
        self.assertFalse(self.state.exists())

    def test_a_failed_manifest_write_leaves_only_staging(self) -> None:
        for day in range(7):
            run(self.conn, self.destination, self.state, WHEN + timedelta(days=day))
        # An eighth, older generation and a stale staging folder: both are what a
        # successful run would prune, so their survival proves nothing was pruned.
        older = make_generation(self.destination, "listensmith-export-20261101T000000")
        stale = self.destination / ".incoming-listensmith-export-20261101T000000"
        stale.mkdir()
        before = sorted(self.destination.iterdir())
        last_before = (self.state / LAST).read_bytes()
        real = atomic_write.replace_bytes

        def failing(path: Path, data: bytes, *, mode: int | None) -> bool:
            if path.name == store_layout.MANIFEST_NAME:
                raise OSError("injected")
            return real(path, data, mode=mode)

        later = WHEN + timedelta(days=7)
        with mock.patch.object(atomic_write, "replace_bytes", failing):
            with self.assertRaises(store_export.ExportError):
                run(self.conn, self.destination, self.state, later)
        staging = store_export.STAGING_PREFIX + store_export.generation_name(later)
        after = sorted(self.destination.iterdir())
        self.assertEqual(after, sorted([*before, self.destination / staging]))
        self.assertTrue(older.is_dir() and stale.is_dir())
        self.assertEqual((self.state / LAST).read_bytes(), last_before)

    def test_a_file_that_reads_back_wrong_is_refused(self) -> None:
        real = atomic_write.replace_bytes

        def corrupting(path: Path, data: bytes, *, mode: int | None) -> bool:
            if path.name == store_layout.SIDECAR_NAME:
                data = data + b" "
            return real(path, data, mode=mode)

        with mock.patch.object(atomic_write, "replace_bytes", corrupting):
            with self.assertRaises(store_export.ExportError):
                store_export.write_generation(self.conn, self.destination, WHEN)
        self.assertFalse((self.destination / WHEN_NAME).exists())

    def test_a_store_the_import_would_refuse_is_not_exported(self) -> None:
        self.conn.execute(
            "UPDATE corrections SET undone_at = made_at - 1 WHERE id = ?", (gen.FIX_1,)
        )
        with self.assertRaises(store_export.ExportError) as caught:
            store_export.write_generation(self.conn, self.destination, WHEN)
        self.assertNotIn(PLAY_A, str(caught.exception))
        self.assertNotIn(gen.FIX_1, str(caught.exception))
        self.assertFalse((self.destination / WHEN_NAME).exists())

    def test_a_baseline_whose_body_does_not_match_its_digest_is_refused(self) -> None:
        self.conn.execute(
            "INSERT INTO baselines (body, sha256, captured_at, loaded_at)"
            " VALUES (?, ?, ?, ?)",
            (gen.BASELINE_SAMPLE.read_bytes() + b" ", "1" * 64, NOW, NOW),
        )
        with self.assertRaises(store_export.ExportError):
            store_export.write_generation(self.conn, self.destination, WHEN)
        self.assertFalse((self.destination / WHEN_NAME).exists())


class RetentionTest(unittest.TestCase):
    """Seven generations kept, pruning after success, and only its own folders."""

    def setUp(self) -> None:
        self.conn = two_listen_store(self)
        self.destination = gen.temp_folder(self)
        self.state = gen.temp_folder(self) / "state"

    def test_eight_daily_runs_leave_seven_and_the_newest_is_the_last(self) -> None:
        results = [
            run(self.conn, self.destination, self.state, WHEN + timedelta(days=day))
            for day in range(8)
        ]
        kept = store_export.complete_generations(self.destination)
        self.assertEqual(len(kept), store_export.KEEP_GENERATIONS)
        self.assertEqual(kept[-1], results[-1].generation)
        self.assertEqual(results[-1].status, store_export.WRITTEN)
        self.assertEqual(results[-1].pruned, (results[0].generation,))
        self.assertEqual(results[-1].prune_failed, ())
        self.assertEqual(sorted(self.destination.iterdir()), kept)

    def test_stray_staging_is_pruned_and_other_folders_are_not(self) -> None:
        stray = self.destination / ".incoming-listensmith-export-20261101T000000"
        stray.mkdir()
        others = [
            self.destination / "holiday-photos",
            self.destination / ".incoming-other",
            self.destination / "listensmith-export-20261399T000000",
            self.destination / "listensmith-export-20261102T000000",
        ]
        for folder in others:
            folder.mkdir()
        named_file = self.destination / "listensmith-export-20261103T000000"
        named_file.write_bytes(b"")
        linked = self.destination / ".incoming-listensmith-export-20261104T000000"
        linked.symlink_to(others[0], target_is_directory=True)
        result = run(self.conn, self.destination, self.state)
        self.assertEqual(result.pruned, (stray,))
        self.assertFalse(stray.exists())
        for kept in [*others, named_file, linked, others[0]]:
            self.assertTrue(kept.exists())

    def test_a_wrong_format_manifest_is_not_a_complete_generation(self) -> None:
        good = make_generation(self.destination, "listensmith-export-20261101T000000")
        other = make_generation(self.destination, "listensmith-export-20261102T000000")
        gen.edit_manifest(other, "format", "something-else/1")
        newer = make_generation(self.destination, "listensmith-export-20261103T000000")
        self.assertEqual(
            store_export.complete_generations(self.destination), [good, newer]
        )

    def test_plan_prune_never_returns_the_protected_folder(self) -> None:
        folders = [
            make_generation(self.destination, f"listensmith-export-2026110{day}T000000")
            for day in (1, 2, 3)
        ]
        planned = store_export.plan_prune(
            self.destination, keep=1, protected=folders[0]
        )
        self.assertEqual(planned, [folders[1]])

    def test_plan_prune_keeps_at_least_one(self) -> None:
        with self.assertRaises(ValueError):
            store_export.plan_prune(
                self.destination, keep=0, protected=self.destination
            )

    def test_a_folder_that_will_not_go_is_reported_and_kept(self) -> None:
        stray = self.destination / ".incoming-listensmith-export-20261101T000000"
        stray.mkdir()
        with mock.patch.object(
            store_export.shutil, "rmtree", side_effect=OSError("injected")
        ):
            result = run(self.conn, self.destination, self.state)
        self.assertEqual(result.status, store_export.WRITTEN)
        self.assertEqual((result.pruned, result.prune_failed), ((), (stray,)))
        self.assertTrue(stray.exists())
        self.assertTrue((self.state / LAST).exists())

    def test_a_destination_that_cannot_be_read_to_prune_is_reported(self) -> None:
        with mock.patch.object(
            store_export, "plan_prune", side_effect=OSError("injected")
        ):
            result = run(self.conn, self.destination, self.state)
        self.assertEqual(result.status, store_export.WRITTEN)
        self.assertEqual(result.generation, self.destination / WHEN_NAME)
        self.assertEqual((result.pruned, result.prune_failed), ((), ()))
        self.assertTrue(result.prune_unplanned)
        self.assertTrue((self.state / LAST).exists())


class DueAndLockTest(unittest.TestCase):
    """`export_due` reads `last.json` by local date; the lock and `if_due` skip a run."""

    def setUp(self) -> None:
        self.conn = two_listen_store(self)
        self.destination = gen.temp_folder(self)
        self.state = gen.temp_folder(self) / "state"

    def record(self, document: object) -> None:
        """Write `document` as the state's last.json."""
        self.state.mkdir(parents=True, exist_ok=True)
        (self.state / LAST).write_bytes(json.dumps(document).encode())

    def test_due_with_no_state_and_on_a_later_day_only(self) -> None:
        self.assertTrue(store_export.export_due(self.state, WHEN))
        self.record({"last_success": int(WHEN.timestamp())})
        self.assertFalse(store_export.export_due(self.state, WHEN + timedelta(hours=1)))
        self.assertTrue(store_export.export_due(self.state, WHEN + timedelta(days=1)))

    def test_a_success_dated_in_the_future_counts_as_due(self) -> None:
        # A clock that was once ahead must never stop scheduled exports.
        self.record({"last_success": int((WHEN + timedelta(days=1)).timestamp())})
        self.assertTrue(store_export.export_due(self.state, WHEN))

    def test_the_date_is_now_s_local_date(self) -> None:
        # 07:00 UTC is 23:00 the day before in WEST; 09:00 UTC is 01:00 the same day.
        self.record({"last_success": int(WHEN.replace(hour=7).timestamp())})
        later = WHEN.replace(hour=9)
        self.assertFalse(store_export.export_due(self.state, later))
        self.assertTrue(store_export.export_due(self.state, later.astimezone(WEST)))

    def test_a_naive_time_raises(self) -> None:
        with self.assertRaises(ValueError):
            store_export.export_due(self.state, WHEN.replace(tzinfo=None))

    def test_an_unreadable_record_counts_as_none(self) -> None:
        self.state.mkdir(parents=True)
        (self.state / LAST).write_bytes(b"\xff")
        self.assertTrue(store_export.export_due(self.state, WHEN))
        unreadable: list[object] = [
            {},
            [],
            {"last_success": True},
            {"last_success": "x"},
            {"last_success": 2**62},  # an integer past every calendar
        ]
        for document in unreadable:
            with self.subTest(document=document):
                self.record(document)
                self.assertTrue(store_export.export_due(self.state, WHEN))

    def test_a_record_that_cannot_be_read_counts_as_due(self) -> None:
        # A last.json that is a folder raises on every read: due, while the read itself
        # still raises, so status can say the record is unreadable.
        (self.state / LAST).mkdir(parents=True)
        self.assertTrue(store_export.export_due(self.state, WHEN))
        with self.assertRaises(OSError):
            store_export.read_last_success(self.state)

    def test_a_run_records_its_success_privately(self) -> None:
        result = run(self.conn, self.destination, self.state)
        self.assertEqual(result.generation, self.destination / WHEN_NAME)
        if os.name == "posix":
            self.assertEqual(mode_of(self.state / LAST), PRIVATE_FILE)
        document = json.loads((self.state / LAST).read_text())
        self.assertEqual(document["last_success"], int(WHEN.timestamp()))
        self.assertFalse(store_export.export_due(self.state, WHEN))

    def test_if_due_skips_a_second_run_the_same_day(self) -> None:
        run(self.conn, self.destination, self.state, if_due=True)
        later = WHEN + timedelta(hours=2)
        skipped = run(self.conn, self.destination, self.state, later, if_due=True)
        self.assertEqual(skipped, store_export.ExportResult("skipped", None, ()))
        forced = run(self.conn, self.destination, self.state, later)
        self.assertEqual(forced.status, store_export.WRITTEN)
        self.assertEqual(len(store_export.complete_generations(self.destination)), 2)

    def test_a_held_lock_returns_locked_and_writes_nothing(self) -> None:
        lock = run_lock.acquire(self.state / "export.lock")
        assert lock is not None
        self.addCleanup(lock.release)
        result = run(self.conn, self.destination, self.state)
        self.assertEqual(result, store_export.ExportResult("locked", None, ()))
        self.assertEqual(list(self.destination.iterdir()), [])
        self.assertFalse((self.state / LAST).exists())

    def test_generation_name_is_the_utc_time(self) -> None:
        self.assertEqual(store_export.generation_name(WHEN.astimezone(WEST)), WHEN_NAME)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
