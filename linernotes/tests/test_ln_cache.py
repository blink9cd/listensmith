"""Tests for ln_cache: the SQLite cache, its retry clock and its due rules."""

from __future__ import annotations

import os
import sqlite3
import stat
import unittest
from unittest import mock

import _ln_fixtures
import ln_cache
import ln_types
import store_config

NOW = 1_800_000_000


def open_temp(test: unittest.TestCase) -> sqlite3.Connection:
    home = _ln_fixtures.temp_home(test)
    conn = ln_cache.open_cache(home / "linernotes" / "linernotes.sqlite3")
    test.addCleanup(conn.close)
    return conn


class OpenCacheTest(unittest.TestCase):
    def test_creates_schema_and_private_modes(self) -> None:
        home = _ln_fixtures.temp_home(self)
        path = home / "linernotes" / "linernotes.sqlite3"
        conn = ln_cache.open_cache(path)
        self.addCleanup(conn.close)
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        self.assertTrue({"meta", "artists", "candidates", "covers", "cursor"} <= tables)
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
        self.assertEqual(conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)
        self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        self.assertEqual(
            conn.execute("PRAGMA busy_timeout").fetchone()[0], ln_cache.BUSY_TIMEOUT_MS
        )
        self.assertGreaterEqual(ln_cache.BUSY_TIMEOUT_MS, 30_000)

    def test_reopening_current_wal_cache_needs_no_write_lock(self) -> None:
        home = _ln_fixtures.temp_home(self)
        path = home / "c" / "locked.sqlite3"
        writer = ln_cache.open_cache(path)
        self.addCleanup(writer.close)
        writer.execute("BEGIN IMMEDIATE")
        self.addCleanup(
            lambda: writer.execute("ROLLBACK") if writer.in_transaction else None
        )
        with mock.patch.object(ln_cache, "BUSY_TIMEOUT_MS", 50):
            second = ln_cache.open_cache(path)
            self.addCleanup(second.close)
            self.assertEqual(second.execute("PRAGMA journal_mode").fetchone()[0], "wal")

    def test_takes_the_stores_one_pair_of_modes(self) -> None:
        path = _ln_fixtures.temp_home(self) / "linernotes" / "linernotes.sqlite3"
        with (
            mock.patch.object(store_config, "FOLDER_MODE", 0o750),
            mock.patch.object(store_config, "FILE_MODE", 0o640),
        ):
            ln_cache.open_cache(path).close()
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o640)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o750)

    def test_reopening_keeps_the_rows(self) -> None:
        home = _ln_fixtures.temp_home(self)
        path = home / "c" / "x.sqlite3"
        first = ln_cache.open_cache(path)
        ln_cache.put_artist(first, key="k", name="N", state="sure", now=NOW)
        first.close()
        second = ln_cache.open_cache(path)
        self.addCleanup(second.close)
        row = ln_cache.artist_row(second, "k")
        assert row is not None
        self.assertEqual(row["name"], "N")

    def test_a_newer_schema_is_refused(self) -> None:
        home = _ln_fixtures.temp_home(self)
        path = home / "c" / "x.sqlite3"
        ln_cache.open_cache(path).close()
        raw = sqlite3.connect(path)
        raw.execute(
            "UPDATE meta SET value=? WHERE key='schema_version'",
            (str(ln_cache.SCHEMA_VERSION + 1),),
        )
        raw.commit()
        raw.close()
        with self.assertRaises(ln_cache.CacheError):
            ln_cache.open_cache(path)

    def test_a_schema_version_that_is_not_an_integer_is_refused(self) -> None:
        home = _ln_fixtures.temp_home(self)
        path = home / "c" / "x.sqlite3"
        ln_cache.open_cache(path).close()
        raw = sqlite3.connect(path)
        raw.execute("UPDATE meta SET value='one' WHERE key='schema_version'")
        raw.commit()
        raw.close()
        with self.assertRaisesRegex(ln_cache.CacheError, "not a version number"):
            ln_cache.open_cache(path)


class RetryTest(unittest.TestCase):
    def test_doubles_then_caps(self) -> None:
        self.assertEqual(ln_cache.retry_at(0, 1), 86_400)
        self.assertEqual(ln_cache.retry_at(0, 2), 172_800)
        self.assertEqual(ln_cache.retry_at(0, 9), 7 * 86_400)

    def test_adds_to_now(self) -> None:
        self.assertEqual(ln_cache.retry_at(1000, 1), 1000 + 86_400)


class ArtistTest(unittest.TestCase):
    def test_put_and_read(self) -> None:
        conn = open_temp(self)
        ln_cache.put_artist(
            conn,
            key="k",
            name="N",
            state="sure",
            now=NOW,
            mbid=_ln_fixtures.MBID_1,
            photo_nonfree=0,
        )
        row = ln_cache.artist_row(conn, "k")
        assert row is not None
        self.assertEqual(
            (row["mbid"], row["state"], row["fetched_at"]),
            (_ln_fixtures.MBID_1, "sure", NOW),
        )
        self.assertIsNone(ln_cache.artist_row(conn, "absent"))

    def test_put_replaces_a_row_and_resets_unset_fields(self) -> None:
        conn = open_temp(self)
        ln_cache.put_artist(conn, key="k", name="N", state="sure", now=NOW, summary="s")
        ln_cache.put_artist(conn, key="k", name="N", state="no_match", now=NOW + 1)
        row = ln_cache.artist_row(conn, "k")
        assert row is not None
        self.assertEqual((row["state"], row["summary"]), ("no_match", None))

    def test_refuses_an_unknown_field(self) -> None:
        conn = open_temp(self)
        with self.assertRaises(ValueError):
            ln_cache.put_artist(
                conn, key="k", name="N", state="sure", now=NOW, summry="x"
            )
        self.assertIsNone(ln_cache.artist_row(conn, "k"))

    def test_candidates_round_trip_and_cascade(self) -> None:
        conn = open_temp(self)
        ln_cache.put_artist(conn, key="k", name="N", state="review", now=NOW)
        cand = ln_types.Candidate(mbid=_ln_fixtures.MBID_2, name="N", disambiguation="")
        ln_cache.put_candidates(conn, "k", [ln_types.Verdict(cand, ("Night Ferry",))])
        rows = conn.execute("SELECT * FROM candidates").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["matched_albums"], '["Night Ferry"]')
        ln_cache.put_candidates(conn, "k", [])  # replaces the earlier list
        self.assertEqual(
            conn.execute("SELECT count(*) FROM candidates").fetchone()[0], 0
        )
        ln_cache.put_candidates(conn, "k", [ln_types.Verdict(cand, ())])
        ln_cache.clear_artist(conn, "k")
        self.assertIsNone(ln_cache.artist_row(conn, "k"))
        self.assertEqual(
            conn.execute("SELECT count(*) FROM candidates").fetchone()[0], 0
        )

    def test_a_failed_candidate_list_rolls_back_and_keeps_the_old_one(self) -> None:
        conn = open_temp(self)
        ln_cache.put_artist(conn, key="k", name="N", state="review", now=NOW)
        cand = ln_types.Candidate(mbid=_ln_fixtures.MBID_2, name="N", disambiguation="")
        ln_cache.put_candidates(conn, "k", [ln_types.Verdict(cand, ())])
        with self.assertRaises(sqlite3.IntegrityError):
            ln_cache.put_candidates(
                conn, "k", [ln_types.Verdict(cand, ()), ln_types.Verdict(cand, ())]
            )
        self.assertEqual(
            conn.execute("SELECT count(*) FROM candidates").fetchone()[0], 1
        )

    def test_mark_failed_counts_attempts_and_sets_retry(self) -> None:
        conn = open_temp(self)
        ln_cache.mark_artist_failed(conn, key="k", name="N", reason="down", now=NOW)
        ln_cache.mark_artist_failed(
            conn, key="k", name="N", reason="down again", now=NOW + 5
        )
        row = ln_cache.artist_row(conn, "k")
        assert row is not None
        self.assertEqual(
            (row["state"], row["attempts"], row["reason"]), ("failed", 2, "down again")
        )
        self.assertEqual(row["retry_at"], ln_cache.retry_at(NOW + 5, 2))

    def test_due_by_state(self) -> None:
        conn = open_temp(self)
        self.assertTrue(ln_cache.artist_due(conn, "absent", NOW, retry_failed=False))
        for state in ("sure", "review", "no_match"):
            ln_cache.put_artist(conn, key=state, name=state, state=state, now=NOW)
            self.assertFalse(
                ln_cache.artist_due(conn, state, NOW + 10**9, retry_failed=True), state
            )
        ln_cache.mark_artist_failed(conn, key="f", name="f", reason="x", now=NOW)
        self.assertFalse(ln_cache.artist_due(conn, "f", NOW + 1, retry_failed=False))
        self.assertTrue(
            ln_cache.artist_due(conn, "f", NOW + 86_400, retry_failed=False)
        )
        self.assertTrue(ln_cache.artist_due(conn, "f", NOW + 1, retry_failed=True))


class NullRetryTest(unittest.TestCase):
    def test_a_failed_row_without_a_retry_time_is_due(self) -> None:
        conn = open_temp(self)
        ln_cache.put_artist(conn, key="a", name="A", state="failed", now=NOW)
        ln_cache.put_cover(conn, key="c", state="failed", now=NOW)
        self.assertTrue(ln_cache.artist_due(conn, "a", NOW, retry_failed=False))
        self.assertTrue(ln_cache.cover_due(conn, "c", NOW, retry_failed=False))


class TransactionTest(unittest.TestCase):
    def _verdict(self) -> ln_types.Verdict:
        cand = ln_types.Candidate(mbid=_ln_fixtures.MBID_3, name="N", disambiguation="")
        return ln_types.Verdict(cand, ())

    def test_put_candidates_joins_a_callers_transaction_and_rolls_back_with_it(
        self,
    ) -> None:
        conn = open_temp(self)
        with self.assertRaises(KeyError):
            with ln_cache.transaction(conn):
                ln_cache.put_artist(conn, key="k", name="N", state="review", now=NOW)
                ln_cache.put_candidates(conn, "k", [self._verdict()])
                raise KeyError("abort")
        self.assertIsNone(ln_cache.artist_row(conn, "k"))
        self.assertEqual(
            conn.execute("SELECT count(*) FROM candidates").fetchone()[0], 0
        )

    def test_put_candidates_joins_a_callers_transaction_and_commits_with_it(
        self,
    ) -> None:
        conn = open_temp(self)
        with ln_cache.transaction(conn):
            ln_cache.put_artist(conn, key="k", name="N", state="review", now=NOW)
            ln_cache.put_candidates(conn, "k", [self._verdict()])
        self.assertFalse(conn.in_transaction)
        self.assertEqual(
            conn.execute("SELECT count(*) FROM candidates").fetchone()[0], 1
        )

    def test_a_failed_inner_unit_rolls_back_alone(self) -> None:
        conn = open_temp(self)
        with ln_cache.transaction(conn):
            ln_cache.put_artist(conn, key="k", name="N", state="review", now=NOW)
            with self.assertRaises(KeyError):
                with ln_cache.transaction(conn):
                    ln_cache.put_artist(
                        conn, key="j", name="J", state="review", now=NOW
                    )
                    raise KeyError("inner")
        self.assertIsNotNone(ln_cache.artist_row(conn, "k"))
        self.assertIsNone(ln_cache.artist_row(conn, "j"))


class CoverTest(unittest.TestCase):
    def test_put_read_and_unknown_field(self) -> None:
        conn = open_temp(self)
        ln_cache.put_cover(
            conn,
            key="album-x",
            state="held",
            now=NOW,
            artist="A",
            album="B",
            file="f.jpg",
        )
        row = ln_cache.cover_row(conn, "album-x")
        assert row is not None
        self.assertEqual(
            (row["state"], row["file"], row["attempts"]), ("held", "f.jpg", 0)
        )
        self.assertIsNone(ln_cache.cover_row(conn, "absent"))
        with self.assertRaises(ValueError):
            ln_cache.put_cover(conn, key="k", state="held", now=NOW, bogus=1)

    def test_mark_failed_counts_attempts(self) -> None:
        conn = open_temp(self)
        ln_cache.mark_cover_failed(conn, key="c", reason="r", now=NOW, artist="A")
        ln_cache.mark_cover_failed(conn, key="c", reason="r2", now=NOW, artist="A")
        row = ln_cache.cover_row(conn, "c")
        assert row is not None
        self.assertEqual(
            (row["state"], row["attempts"], row["artist"]), ("failed", 2, "A")
        )
        self.assertEqual(row["retry_at"], ln_cache.retry_at(NOW, 2))

    def test_due_by_state(self) -> None:
        conn = open_temp(self)
        self.assertTrue(ln_cache.cover_due(conn, "absent", NOW, retry_failed=False))
        for state in ("held", "review"):
            ln_cache.put_cover(conn, key=state, state=state, now=NOW)
            self.assertFalse(
                ln_cache.cover_due(conn, state, NOW + 10**9, retry_failed=True)
            )
        ln_cache.mark_cover_failed(conn, key="f", reason="x", now=NOW)
        self.assertFalse(ln_cache.cover_due(conn, "f", NOW + 1, retry_failed=False))
        self.assertTrue(ln_cache.cover_due(conn, "f", NOW + 86_400, retry_failed=False))
        self.assertTrue(ln_cache.cover_due(conn, "f", NOW + 1, retry_failed=True))


class CursorAndReviewTest(unittest.TestCase):
    def test_cursor_round_trip(self) -> None:
        conn = open_temp(self)
        self.assertEqual(ln_cache.get_cursor(conn), 0)
        ln_cache.set_cursor(conn, 42)
        ln_cache.set_cursor(conn, 77)
        self.assertEqual(ln_cache.get_cursor(conn), 77)

    def test_review_rows(self) -> None:
        conn = open_temp(self)
        ln_cache.put_artist(conn, key="r", name="R", state="review", now=NOW)
        ln_cache.put_artist(conn, key="s", name="S", state="sure", now=NOW)
        ln_cache.put_cover(conn, key="c1", state="review", now=NOW)
        ln_cache.put_cover(conn, key="c2", state="held", now=NOW)
        artists, covers, albums, songs = ln_cache.review_rows(conn)
        self.assertEqual([a["key"] for a in artists], ["r"])
        self.assertEqual([c["key"] for c in covers], ["c1"])
        self.assertEqual(albums, [])
        self.assertEqual(songs, [])


class AdditionsForTheCommandsTest(unittest.TestCase):
    def test_clear_cover_forgets_the_row(self) -> None:
        conn = open_temp(self)
        ln_cache.put_cover(conn, key="c1", state="review", now=NOW)
        ln_cache.put_cover(conn, key="c2", state="held", now=NOW)
        ln_cache.clear_cover(conn, "c1")
        self.assertIsNone(ln_cache.cover_row(conn, "c1"))
        self.assertIsNotNone(ln_cache.cover_row(conn, "c2"))

    def test_candidate_rows_in_mbid_order_with_their_albums(self) -> None:
        conn = open_temp(self)
        ln_cache.put_artist(conn, key="k", name="N", state="review", now=NOW)
        late = ln_types.Candidate(_ln_fixtures.MBID_3, "N", "the invented one")
        early = ln_types.Candidate(_ln_fixtures.MBID_2, "N", "")
        ln_cache.put_candidates(
            conn,
            "k",
            [ln_types.Verdict(late, ()), ln_types.Verdict(early, ("Night Ferry",))],
        )
        rows = ln_cache.candidate_rows(conn, "k")
        self.assertEqual(
            [(r.mbid, r.disambiguation, r.matched_albums) for r in rows],
            [
                (_ln_fixtures.MBID_2, "", ("Night Ferry",)),
                (_ln_fixtures.MBID_3, "the invented one", ()),
            ],
        )
        self.assertEqual(ln_cache.candidate_rows(conn, "other"), [])

    def test_a_damaged_album_list_reads_as_no_albums(self) -> None:
        conn = open_temp(self)
        ln_cache.put_artist(conn, key="k", name="N", state="review", now=NOW)
        for index, stored in enumerate(('{"not": "a list"}', "not json", '["ok", 3]')):
            conn.execute(
                "INSERT INTO candidates VALUES('k', ?, 'N', '', ?)",
                (f"m{index}", stored),
            )
        rows = ln_cache.candidate_rows(conn, "k")
        self.assertEqual([r.matched_albums for r in rows], [(), (), ("ok",)])

    def test_due_failures_across_both_tables_oldest_retry_first(self) -> None:
        conn = open_temp(self)
        day = ln_cache.RETRY_FIRST_S
        ln_cache.mark_artist_failed(
            conn, key="a", name="A", reason="x", now=NOW - 2 * day
        )
        ln_cache.mark_cover_failed(
            conn, key="c", reason="x", now=NOW - 3 * day, artist="A", album="B",
            catalog_id="1700000001",
        )  # fmt: skip
        ln_cache.mark_artist_failed(conn, key="late", name="L", reason="x", now=NOW)
        ln_cache.put_artist(conn, key="s", name="S", state="sure", now=NOW - 9 * day)
        due = ln_cache.due_failures(conn, NOW)
        self.assertEqual(
            due,
            [
                ln_cache.DueFailure("cover", "c", "A", "B", "1700000001"),
                ln_cache.DueFailure("artist", "a", "A", None, None),
            ],
        )

    def test_meta_round_trip(self) -> None:
        conn = open_temp(self)
        self.assertIsNone(ln_cache.get_meta(conn, ln_cache.PASS_OK_AT))
        ln_cache.set_meta(conn, ln_cache.PASS_OK_AT, "1")
        ln_cache.set_meta(conn, ln_cache.PASS_OK_AT, "2")
        self.assertEqual(ln_cache.get_meta(conn, ln_cache.PASS_OK_AT), "2")
        ln_cache.delete_meta(conn, ln_cache.PASS_OK_AT)
        ln_cache.delete_meta(conn, ln_cache.PASS_OK_AT)
        self.assertIsNone(ln_cache.get_meta(conn, ln_cache.PASS_OK_AT))


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
