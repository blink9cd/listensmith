"""Tests for ln_cache's upgrade of a schema-1 cache, whose rows used the ASCII-only keys."""

from __future__ import annotations

import sqlite3
import unittest

import _ln_fixtures
import ln_cache
import ln_names
from ln_types import Candidate, Verdict

NOW = 1_800_000_000
#: An invented non-Latin artist, which the schema-1 key read as "".
HAN = "木曽水"
#: An invented name, composed and decomposed: two schema-1 keys, one key now.
CAFE = "Caf\u00e9 Lantern"
CAFE_DECOMPOSED = "Cafe\u0301 Lantern"
#: The schema the upgrade starts from.
OLD_VERSION = 1


def old_artist_key(name: str) -> str:
    """The schema-1 artist key: ln_names' frozen copy of that ASCII-only rule."""
    return ln_names._schema_1_name(name)  # noqa: SLF001 - the frozen rule has no public name


class UpgradeCase(unittest.TestCase):
    def setUp(self) -> None:
        home = _ln_fixtures.temp_home(self)
        self.path = home / "linernotes" / "linernotes.sqlite3"
        conn = ln_cache.open_cache(self.path)
        conn.close()

    def old(self) -> sqlite3.Connection:
        """The cache, opened bare (no upgrade), its schema version set back to 1."""
        raw = sqlite3.connect(self.path, isolation_level=None)
        raw.row_factory = sqlite3.Row
        raw.execute("PRAGMA foreign_keys=ON")
        raw.execute(
            "UPDATE meta SET value=? WHERE key='schema_version'", (str(OLD_VERSION),)
        )
        self.addCleanup(raw.close)
        return raw

    def reopen(self) -> sqlite3.Connection:
        conn = ln_cache.open_cache(self.path)
        self.addCleanup(conn.close)
        return conn

    def put_old_artist(self, raw: sqlite3.Connection, name: str) -> str:
        key = old_artist_key(name)
        ln_cache.put_artist(raw, key=key, name=name, state="review", now=NOW)
        ln_cache.put_candidates(
            raw, key, [Verdict(Candidate(_ln_fixtures.MBID_1, name, ""), ())]
        )
        return key


class ArtistUpgradeTest(UpgradeCase):
    def test_an_artist_row_moves_to_its_new_key_with_its_candidates(self) -> None:
        raw = self.old()
        self.put_old_artist(raw, "The Lamplighters (UK)")
        conn = self.reopen()
        new = ln_names.artist_key("The Lamplighters (UK)")
        self.assertIsNone(ln_cache.artist_row(conn, "the lamplighters"))
        row = ln_cache.artist_row(conn, new)
        assert row is not None
        self.assertEqual(row["name"], "The Lamplighters (UK)")
        self.assertEqual(len(ln_cache.candidate_rows(conn, new)), 1)

    def test_a_non_latin_artist_keyed_empty_moves_to_its_letters(self) -> None:
        raw = self.old()
        self.assertEqual(self.put_old_artist(raw, HAN), "")
        conn = self.reopen()
        self.assertIsNone(ln_cache.artist_row(conn, ""))
        self.assertIsNotNone(ln_cache.artist_row(conn, HAN))

    def test_a_row_whose_new_key_is_taken_is_dropped(self) -> None:
        raw = self.old()
        # Two schema-1 keys that the new key folds together: NFKC composes a decomposed
        # accent (as a macOS folder name may spell it), which schema 1 split off.
        self.put_old_artist(raw, CAFE_DECOMPOSED)
        self.put_old_artist(raw, CAFE)
        self.assertNotEqual(old_artist_key(CAFE_DECOMPOSED), old_artist_key(CAFE))
        conn = self.reopen()
        rows = conn.execute("SELECT key FROM artists").fetchall()
        self.assertEqual([r["key"] for r in rows], [ln_names.artist_key(CAFE)])
        self.assertEqual(
            conn.execute("SELECT count(*) FROM candidates").fetchone()[0], 1
        )

    def test_a_moved_artist_with_a_photo_is_dropped_to_be_fetched_again(self) -> None:
        # Its photo file is named after the old key, which a later fetch may reuse.
        raw = self.old()
        key = old_artist_key("The Lamplighters (UK)")
        ln_cache.put_artist(
            raw, key=key, name="The Lamplighters (UK)", state="sure", now=NOW,
            photo_file="photo-old.jpg",
        )  # fmt: skip
        conn = self.reopen()
        self.assertEqual(conn.execute("SELECT count(*) FROM artists").fetchone()[0], 0)

    def test_an_unmoved_artist_keeps_its_photo(self) -> None:
        raw = self.old()
        ln_cache.put_artist(
            raw, key="the lamplighters", name="The Lamplighters", state="sure",
            now=NOW, photo_file="photo-kept.jpg",
        )  # fmt: skip
        row = ln_cache.artist_row(self.reopen(), "the lamplighters")
        assert row is not None
        self.assertEqual(row["photo_file"], "photo-kept.jpg")

    def test_the_version_is_raised_and_a_current_cache_is_left_alone(self) -> None:
        self.old().close()
        self.reopen().close()
        conn = self.reopen()
        self.assertEqual(
            ln_cache.get_meta(conn, "schema_version"), str(ln_cache.SCHEMA_VERSION)
        )
        # At the current version, a row under a key that is not its name's stays put.
        ln_cache.put_artist(conn, key="odd", name="Even", state="sure", now=NOW)
        conn.close()
        self.assertIsNotNone(ln_cache.artist_row(self.reopen(), "odd"))


class CoverUpgradeTest(UpgradeCase):
    def old_cover(self, raw: sqlite3.Connection, key: str, **names: object) -> None:
        ln_cache.put_cover(
            raw, key=key, state="held", now=NOW, file=f"{key}.jpg", **names
        )

    def test_a_moved_album_cover_with_a_file_is_dropped_to_be_fetched_again(
        self,
    ) -> None:
        # Its file is named after the old key, which the qualifier-free album may fetch
        # again and overwrite: "(Teal)" would show the plain cover forever.
        raw = self.old()
        old = ln_names.legacy_album_cover_key("A", "Harbor Lights (Teal)")
        self.old_cover(raw, old, artist="A", album="Harbor Lights (Teal)")
        conn = self.reopen()
        self.assertEqual(conn.execute("SELECT count(*) FROM covers").fetchone()[0], 0)

    def test_a_moved_album_cover_without_a_file_moves(self) -> None:
        raw = self.old()
        old = ln_names.legacy_album_cover_key("A", "Harbor Lights (Teal)")
        ln_cache.put_cover(
            raw, key=old, state="review", now=NOW, artist="A",
            album="Harbor Lights (Teal)",
        )  # fmt: skip
        conn = self.reopen()
        self.assertIsNone(ln_cache.cover_row(conn, old))
        new = ln_names.album_cover_key("A", "Harbor Lights (Teal)")
        self.assertIsNotNone(ln_cache.cover_row(conn, new))

    def test_an_unmoved_album_cover_keeps_its_file(self) -> None:
        raw = self.old()
        key = ln_names.legacy_album_cover_key("A", "Harbor Lights")
        self.assertEqual(key, ln_names.album_cover_key("A", "Harbor Lights"))
        self.old_cover(raw, key, artist="A", album="Harbor Lights")
        row = ln_cache.cover_row(self.reopen(), key)
        assert row is not None
        self.assertEqual(row["file"], f"{key}.jpg")

    def test_a_catalog_cover_is_left_alone(self) -> None:
        self.old_cover(self.old(), "catalog-1700000001", artist="A", album="B")
        self.assertIsNotNone(ln_cache.cover_row(self.reopen(), "catalog-1700000001"))

    def test_an_album_cover_without_its_names_is_dropped(self) -> None:
        raw = self.old()
        old = ln_names.legacy_album_cover_key("A", "B")
        self.old_cover(raw, old, artist="A")
        conn = self.reopen()
        self.assertEqual(conn.execute("SELECT count(*) FROM covers").fetchone()[0], 0)

    def test_an_album_cover_whose_new_key_is_taken_is_dropped(self) -> None:
        raw = self.old()
        new = ln_names.album_cover_key("A", CAFE)
        self.old_cover(raw, new, artist="A", album=CAFE)
        old = ln_names.legacy_album_cover_key("A", CAFE_DECOMPOSED)
        self.assertNotEqual(old, new)
        ln_cache.put_cover(
            raw, key=old, state="review", now=NOW, artist="A", album=CAFE_DECOMPOSED
        )
        conn = self.reopen()
        keys = [r["key"] for r in conn.execute("SELECT key FROM covers")]
        self.assertEqual(keys, [new])


class FailedUpgradeTest(UpgradeCase):
    def test_a_failed_upgrade_keeps_schema_1_and_every_row(self) -> None:
        raw = self.old()
        key = self.put_old_artist(raw, "The Lamplighters (UK)")
        raw.execute(
            "CREATE TRIGGER refuse BEFORE UPDATE ON artists "
            "BEGIN SELECT RAISE(ABORT, 'refused'); END"
        )
        with self.assertRaises(sqlite3.Error):
            ln_cache.open_cache(self.path)
        self.assertEqual(ln_cache.get_meta(raw, "schema_version"), str(OLD_VERSION))
        self.assertIsNotNone(ln_cache.artist_row(raw, key))

    def test_a_failed_drop_rolls_back_an_earlier_move(self) -> None:
        raw = self.old()
        moved = self.put_old_artist(raw, "The Lamplighters (UK)")
        # Moved first (the rows are read in insertion order), then dropped: its new key
        # is the composed spelling's, which the third row holds.
        dropped = self.put_old_artist(raw, CAFE_DECOMPOSED)
        held = self.put_old_artist(raw, CAFE)
        raw.execute(
            "CREATE TRIGGER refuse BEFORE DELETE ON artists "
            "BEGIN SELECT RAISE(ABORT, 'refused'); END"
        )
        with self.assertRaises(sqlite3.Error):
            ln_cache.open_cache(self.path)
        self.assertEqual(ln_cache.get_meta(raw, "schema_version"), str(OLD_VERSION))
        keys = sorted(r["key"] for r in raw.execute("SELECT key FROM artists"))
        self.assertEqual(keys, sorted([moved, dropped, held]))
        self.assertEqual(
            raw.execute("SELECT count(*) FROM candidates").fetchone()[0], 3
        )


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
