"""`store_db`: the connection, the version step, the derived rebuild and first-wins."""

from __future__ import annotations

import hashlib
import os
import sqlite3
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_fixtures as fixtures  # noqa: E402 - the suite's bootstrap
from _store_fixtures import NOW, PLAY_A, PLAY_B, listen, record  # noqa: E402
import store_db  # noqa: E402 - on sys.path once fixtures is imported
import store_ingest  # noqa: E402 - on sys.path once fixtures is imported


def ingest(conn: sqlite3.Connection, body: bytes, now: int = NOW) -> None:
    """Ingest `body`, failing the test when it is refused."""
    result = store_ingest.ingest(conn, body, now=now, registry=fixtures.REGISTRY)
    assert not result.refused, result.findings


def rows(conn: sqlite3.Connection, table: str) -> list[tuple[object, ...]]:
    """Every row of a derived table, in a fixed order."""
    order = "id" if table == "listens" else "submission_id, payload_index"
    return conn.execute(f"SELECT * FROM {table} ORDER BY {order}").fetchall()


def version(conn: sqlite3.Connection) -> int:
    """The store's `user_version`."""
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


class ConnectTests(unittest.TestCase):
    """A store opens in WAL with foreign keys on, or not at all."""

    def test_a_new_store_reads_back_its_settings(self) -> None:
        conn = fixtures.temp_store(self)
        self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        self.assertEqual(conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)
        self.assertEqual(
            conn.execute("PRAGMA busy_timeout").fetchone()[0],
            store_db.BUSY_TIMEOUT_MS,
        )
        self.assertEqual(version(conn), store_db.SCHEMA_VERSION)

    def test_the_parent_folder_is_private(self) -> None:
        path = fixtures.store_path(self)
        store_db.open_store(path).close()
        if os.name == "posix":
            self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)

    def test_a_store_without_wal_is_refused(self) -> None:
        # An in-memory database cannot take WAL: journal_mode reads back "memory".
        with self.assertRaisesRegex(store_db.StoreError, "journal_mode"):
            store_db.connect(Path(":memory:"))


class VersionTests(unittest.TestCase):
    """The version step: below rebuilds the derived tables, above is refused."""

    def test_version_zero_with_tables_present_is_rebuilt(self) -> None:
        path = fixtures.store_path(self)
        conn = store_db.open_store(path)
        ingest(conn, record(listen(play_id=PLAY_A), listen(play_id=PLAY_B)))
        held = rows(conn, "listens")
        conn.execute("DELETE FROM listens")
        conn.execute("PRAGMA user_version = 0")
        conn.close()
        conn = store_db.open_store(path)
        self.addCleanup(conn.close)
        self.assertEqual(rows(conn, "listens"), held)
        self.assertEqual(version(conn), store_db.SCHEMA_VERSION)

    def test_a_newer_store_is_refused_naming_both_versions(self) -> None:
        path = fixtures.store_path(self)
        conn = store_db.open_store(path)
        newer = store_db.SCHEMA_VERSION + 1
        conn.execute(f"PRAGMA user_version = {newer}")
        conn.close()
        with self.assertRaises(store_db.StoreError) as caught:
            store_db.open_store(path)
        self.assertEqual(
            str(caught.exception),
            f"store schema {newer} is newer than this listensmith"
            f" ({store_db.SCHEMA_VERSION})",
        )

    def test_prior_version_with_not_null_heard_ms_migrates_to_nullable(self) -> None:
        path = fixtures.store_path(self)
        conn = store_db.open_store(path)
        ingest(conn, record(listen(play_id=PLAY_A)))
        ingest(conn, record(listen(play_id=PLAY_A, track="Different Title")))
        conn.execute(
            "INSERT INTO corrections VALUES (?, ?, ?, 'ignore', NULL, ?, NULL)",
            ("3d4e5f60-7182-4d9e-bf0a-2b3c4d5e6f70", "scrobbler", PLAY_A, NOW),
        )
        conn.execute(
            "INSERT INTO baselines (body, sha256, captured_at, loaded_at)"
            " VALUES (?, ?, ?, ?)",
            (b'{"baseline_type":"play_counts","tracks":[]}', "a" * 64, NOW, NOW),
        )
        held_listens = rows(conn, "listens")
        held_conflicts = rows(conn, "conflicts")
        held_submissions = conn.execute(
            "SELECT id, body, received_at FROM submissions ORDER BY id"
        ).fetchall()
        held_corrections = conn.execute(
            "SELECT * FROM corrections ORDER BY id"
        ).fetchall()
        held_baselines = conn.execute("SELECT * FROM baselines ORDER BY id").fetchall()
        # Simulate the prior schema (version 1) where heard_ms was INTEGER NOT NULL.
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
                heard_ms INTEGER NOT NULL,
                UNIQUE (submission_client, play_id, piece)
            )
            """
        )
        conn.execute("PRAGMA user_version = 1")
        conn.close()

        migrated = store_db.open_store(path)
        self.addCleanup(migrated.close)
        self.assertEqual(version(migrated), store_db.SCHEMA_VERSION)
        self.assertEqual(rows(migrated, "listens"), held_listens)
        self.assertEqual(rows(migrated, "conflicts"), held_conflicts)
        self.assertEqual(
            migrated.execute(
                "SELECT id, body, received_at FROM submissions ORDER BY id"
            ).fetchall(),
            held_submissions,
        )
        self.assertEqual(
            migrated.execute("SELECT * FROM corrections ORDER BY id").fetchall(),
            held_corrections,
        )
        self.assertEqual(
            migrated.execute("SELECT * FROM baselines ORDER BY id").fetchall(),
            held_baselines,
        )
        foreign: dict[str, object] = {
            "listened_at": 1793000500,
            "track_metadata": {
                "artist_name": "The Paper Lanterns",
                "track_name": "Harbor Lights at Noon",
            },
        }
        ingest(migrated, record(foreign, listen_type="single"))
        heard = migrated.execute(
            "SELECT heard_ms FROM listens WHERE submission_client = 'unknown'"
        ).fetchone()[0]
        self.assertIsNone(heard)

    def test_a_current_store_is_reopened_untouched(self) -> None:
        path = fixtures.store_path(self)
        conn = store_db.open_store(path)
        ingest(conn, record(listen(play_id=PLAY_A)))
        conn.execute("DELETE FROM listens")
        conn.close()
        conn = store_db.open_store(path)
        self.addCleanup(conn.close)
        self.assertEqual(rows(conn, "listens"), [])

    def test_a_failed_migration_rolls_back(self) -> None:
        path = fixtures.store_path(self)
        path.parent.mkdir()
        conn = store_db.connect(path)
        # A submissions table of the wrong shape: the rebuild cannot read it.
        conn.execute("CREATE TABLE submissions (id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO submissions (id) VALUES (1)")
        conn.close()
        with self.assertRaises(sqlite3.OperationalError):
            store_db.open_store(path)
        conn = store_db.connect(path)
        self.addCleanup(conn.close)
        self.assertEqual(version(conn), 0)
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
        self.assertNotIn("listens", names)


class RebuildTests(unittest.TestCase):
    """rebuild_derived refills the derived tables from the submissions alone."""

    def test_deleted_rows_are_restored_identically(self) -> None:
        conn = fixtures.temp_store(self)
        ingest(conn, record(listen(play_id=PLAY_A), listen(play_id=PLAY_A, piece=2)))
        ingest(conn, record(listen(play_id=PLAY_B, track="Lantern Rain")))
        held = rows(conn, "listens")
        conn.execute("DELETE FROM listens")
        store_db.rebuild_derived(conn)
        self.assertEqual(rows(conn, "listens"), held)

    def test_first_wins_across_a_rebuild(self) -> None:
        conn = fixtures.temp_store(self)
        ingest(conn, record(listen(play_id=PLAY_A)))
        ingest(conn, record(listen(play_id=PLAY_A, track="A Different Title")))
        store_db.rebuild_derived(conn)
        listens = conn.execute(
            "SELECT submission_id, track_name FROM listens"
        ).fetchall()
        self.assertEqual(listens, [(1, "Harbor Lights at Noon")])
        self.assertEqual(rows(conn, "conflicts"), [(2, 0, "scrobbler", PLAY_A, 1)])

    def test_a_rebuild_inside_a_transaction_joins_it(self) -> None:
        conn = fixtures.temp_store(self)
        ingest(conn, record(listen(play_id=PLAY_A)))
        conn.execute("BEGIN IMMEDIATE")
        store_db.rebuild_derived(conn)
        self.assertTrue(conn.in_transaction)
        conn.execute("ROLLBACK")
        self.assertEqual(len(rows(conn, "listens")), 1)

    def test_a_resent_conflict_rebuilds_to_the_same_rows(self) -> None:
        conn = fixtures.temp_store(self)
        ingest(conn, record(listen(play_id=PLAY_A)))
        changed = record(listen(play_id=PLAY_A, heard=150))
        ingest(conn, changed)
        ingest(conn, record(listen(play_id=PLAY_A, heard=150), listen(play_id=PLAY_B)))
        held = (rows(conn, "listens"), rows(conn, "conflicts"))
        self.assertEqual(len(held[1]), 1)
        store_db.rebuild_derived(conn)
        self.assertEqual((rows(conn, "listens"), rows(conn, "conflicts")), held)


class TransactionTests(unittest.TestCase):
    """immediate() keeps the original error and never leaves a transaction open."""

    def test_an_error_after_sqlite_rolled_back_is_kept(self) -> None:
        conn = fixtures.temp_store(self)
        with self.assertRaisesRegex(LookupError, "original"):
            with store_db.immediate(conn):
                conn.execute("ROLLBACK")  # what SQLite does itself on SQLITE_FULL
                raise LookupError("original")
        self.assertFalse(conn.in_transaction)

    def test_a_failed_commit_is_rolled_back(self) -> None:
        conn = fixtures.temp_store(self)
        with self.assertRaises(sqlite3.IntegrityError):
            with store_db.immediate(conn):
                # A deferred foreign key fails only at COMMIT, leaving it open.
                conn.execute("PRAGMA defer_foreign_keys = ON")
                conn.execute(
                    "INSERT INTO conflicts VALUES (99, 0, 'scrobbler', ?, 1)", (PLAY_A,)
                )
        self.assertFalse(conn.in_transaction)
        self.assertEqual(rows(conn, "conflicts"), [])


class ColumnTests(unittest.TestCase):
    """The searchable columns each listen fills, and their fallbacks."""

    def test_defaults_fill_media_type_and_leave_the_rest_empty(self) -> None:
        conn = fixtures.temp_store(self)
        ingest(conn, record(listen(play_id=PLAY_A, length_ms=None)))
        row = conn.execute(
            "SELECT release_name, media_type, source, length_ms, heard_ms FROM listens"
        ).fetchone()
        self.assertEqual(row, (None, "music", None, None, 201000))

    def test_millisecond_and_second_fields_are_both_read(self) -> None:
        conn = fixtures.temp_store(self)
        entry = listen(play_id=PLAY_A, length_ms=None, duration=214)
        info = fixtures.info_of(entry)
        del info["duration_played"]
        info.update(
            duration_played_ms=95500, ls_media_type="podcast", ls_source="radio"
        )
        metadata = entry["track_metadata"]
        assert isinstance(metadata, dict)
        metadata["release_name"] = "Saltwater Almanac"
        ingest(conn, record(entry))
        row = conn.execute(
            "SELECT release_name, media_type, source, length_ms, heard_ms FROM listens"
        ).fetchone()
        self.assertEqual(row, ("Saltwater Almanac", "podcast", "radio", 214000, 95500))


class KeyTests(unittest.TestCase):
    """listen_key, canonical and held_listen."""

    def test_an_absent_piece_reads_as_one(self) -> None:
        entry = listen(play_id=PLAY_A)
        del fixtures.info_of(entry)["ls_piece"]
        self.assertEqual(store_db.listen_key(entry), ("scrobbler", PLAY_A, 1))

    def test_a_present_piece_is_read(self) -> None:
        entry = listen(play_id=PLAY_A, piece=3, client="radio-dial")
        self.assertEqual(store_db.listen_key(entry), ("radio-dial", PLAY_A, 3))

    def test_foreign_listen_derives_deterministic_play_id(self) -> None:
        entry: dict[str, object] = {
            "listened_at": 1793000000,
            "track_metadata": {
                "artist_name": "  The  Paper Lanterns ",
                "track_name": "Harbor\tLights",
                "release_name": "Saltwater Almanac",
                "additional_info": {"media_player": "Navidrome"},
            },
        }
        material = (
            "Navidrome\x1f1793000000\x1fthe paper lanterns\x1f"
            "harbor lights\x1fsaltwater almanac"
        )
        expected_id = (
            "derived:" + hashlib.sha256(material.encode("utf-8")).hexdigest()[:32]
        )
        self.assertEqual(store_db.listen_key(entry), ("Navidrome", expected_id, 1))

    def test_canonical_sorts_keys_and_keeps_unicode(self) -> None:
        self.assertEqual(store_db.canonical({"b": 1, "a": "é"}), '{"a":"é","b":1}')

    def test_held_listen_returns_the_stored_entry_or_none(self) -> None:
        conn = fixtures.temp_store(self)
        entry = listen(play_id=PLAY_A)
        ingest(conn, record(entry))
        self.assertEqual(store_db.held_listen(conn, ("scrobbler", PLAY_A, 1)), entry)
        self.assertIsNone(store_db.held_listen(conn, ("scrobbler", PLAY_B, 1)))


class OpenReadonlyTests(unittest.TestCase):
    """The one read-only opener every reader outside the server shares."""

    def setUp(self) -> None:
        self.path = fixtures.store_path(self)
        store_db.open_store(self.path).close()

    def test_no_file_is_none_and_nothing_is_created(self) -> None:
        absent = self.path.parent / "absent.db"
        self.assertIsNone(store_db.open_readonly(absent, timeout=1.0))
        self.assertFalse(absent.exists())
        self.assertIsNone(store_db.open_readonly(self.path.parent, timeout=1.0))

    def test_the_connection_is_read_only_with_named_rows(self) -> None:
        conn = store_db.open_readonly(self.path, timeout=1.0)
        assert conn is not None
        self.addCleanup(conn.close)
        self.assertIs(conn.row_factory, sqlite3.Row)
        with self.assertRaises(sqlite3.OperationalError):
            conn.execute("DELETE FROM listens")

    def test_a_lock_is_waited_for_up_to_the_timeout(self) -> None:
        real = sqlite3.connect
        with mock.patch.object(
            store_db.sqlite3, "connect", side_effect=real
        ) as connect:
            conn = store_db.open_readonly(self.path, timeout=0.25)
        assert conn is not None
        conn.close()
        self.assertEqual(connect.call_args.kwargs["timeout"], 0.25)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
