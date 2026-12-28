"""Tests for ln_cache's key upgrades: from schemas 1 (ASCII only), 2 (selectors), 3 and 4."""

from __future__ import annotations

import sqlite3
import unittest

import _ln_fixtures
import ln_cache
import ln_names
import ln_paths
from ln_types import Candidate, Verdict

NOW = 1_800_000_000
#: The version every upgrade ends at, as the cache stores it.
CURRENT = str(ln_cache.SCHEMA_VERSION)
#: An invented non-Latin artist, which the schema-1 key read as "".
HAN = "木曽水"
#: An invented name, composed and decomposed: two schema-1 keys, one key now.
CAFE = "Caf\u00e9 Lantern"
CAFE_DECOMPOSED = "Cafe\u0301 Lantern"
#: The schema the upgrade starts from.
OLD_VERSION = 1
#: The schema whose keys kept variation selectors.
SELECTOR_VERSION = 2
#: Invented names: one with an emoji's selector, and two emoji-only names that schema 2
#: keyed alike (the selector alone).
HEART_NY = "I \u2764\ufe0f NY"
HEART = "\u2764\ufe0f"
STAR = "\u2b50\ufe0f"
#: The schema whose keys left apart what casefold splits off a letter.
CASEFOLD_VERSION = 3
#: Invented names whose schema-3 keys differ from today's: a letter casefold decomposes,
#: and an iota casefold splits off before an acute.
GREEK = "\u0396\u03c9\u0390 Lantern"
IOTA_ACUTE = "\u1f82\u0301"
#: The schema whose keys erased a name of modifier apostrophes alone to "".
ERASED_VERSION = 4
#: Invented names of U+02BC alone, which schema 4 keyed alike, as "".
MODIFIER = "\u02bc"
MODIFIERS = "\u02bc\u02bc"


def schema_3_artist_key(name: str) -> str:
    """The schema-3 artist key: ln_names' frozen copy of that single-NFKC rule."""
    return ln_names._schema_3_name(name)  # noqa: SLF001 - the frozen rule has no public name


def old_artist_key(name: str) -> str:
    """The schema-1 artist key: ln_names' frozen copy of that ASCII-only rule."""
    return ln_names._schema_1_name(name)  # noqa: SLF001 - the frozen rule has no public name


def schema_2_artist_key(name: str) -> str:
    """The schema-2 artist key: ln_names' frozen copy of that selector-keeping rule."""
    return ln_names._schema_2_name(name)  # noqa: SLF001 - the frozen rule has no public name


class UpgradeCase(unittest.TestCase):
    def setUp(self) -> None:
        home = _ln_fixtures.temp_home(self)
        self.path = home / "linernotes" / "linernotes.sqlite3"
        self.photos = ln_paths.paths_for(home).photos
        conn = ln_cache.open_cache(self.path)
        conn.close()

    def old(self, version: int = OLD_VERSION) -> sqlite3.Connection:
        """The cache, opened bare (no upgrade), its schema version set back to `version`."""
        raw = sqlite3.connect(self.path, isolation_level=None)
        raw.row_factory = sqlite3.Row
        raw.execute("PRAGMA foreign_keys=ON")
        raw.execute(
            "UPDATE meta SET value=? WHERE key='schema_version'", (str(version),)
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


class SelectorUpgradeTest(UpgradeCase):
    """A schema-2 cache: its keys kept variation selectors, which keys now delete."""

    def put_schema_2_artist(
        self, raw: sqlite3.Connection, name: str, **fields: object
    ) -> str:
        key = schema_2_artist_key(name)
        ln_cache.put_artist(raw, key=key, name=name, state="review", now=NOW, **fields)
        ln_cache.put_candidates(
            raw, key, [Verdict(Candidate(_ln_fixtures.MBID_1, name, ""), ())]
        )
        return key

    def test_the_version_is_current_after_a_schema_2_cache_opens(self) -> None:
        self.old(SELECTOR_VERSION).close()
        conn = self.reopen()
        self.assertEqual(ln_cache.get_meta(conn, "schema_version"), CURRENT)

    def test_an_artist_with_a_selector_moves_with_its_candidates(self) -> None:
        raw = self.old(SELECTOR_VERSION)
        old = self.put_schema_2_artist(raw, HEART_NY)
        self.assertEqual(old, "i \ufe0f ny")
        conn = self.reopen()
        self.assertIsNone(ln_cache.artist_row(conn, old))
        self.assertIsNotNone(ln_cache.artist_row(conn, "i ny"))
        self.assertEqual(len(ln_cache.candidate_rows(conn, "i ny")), 1)

    def test_an_emoji_only_artist_moves_to_its_own_key(self) -> None:
        raw = self.old(SELECTOR_VERSION)
        self.assertEqual(self.put_schema_2_artist(raw, HEART), "\ufe0f")
        conn = self.reopen()
        self.assertIsNone(ln_cache.artist_row(conn, "\ufe0f"))
        row = ln_cache.artist_row(conn, ln_names.artist_key(HEART))
        assert row is not None
        self.assertEqual(row["name"], HEART)
        self.assertIsNone(ln_cache.artist_row(conn, ln_names.artist_key(STAR)))

    def test_a_moved_artist_with_a_photo_is_dropped_and_its_file_left(self) -> None:
        # Dropped, not moved: the row is fetched again; the cache never deletes a file.
        self.photos.mkdir(parents=True, exist_ok=True)
        (self.photos / "0123456789abcdef.jpg").write_bytes(b"invented")
        raw = self.old(SELECTOR_VERSION)
        self.put_schema_2_artist(raw, HEART_NY, photo_file="0123456789abcdef.jpg")
        conn = self.reopen()
        self.assertEqual(conn.execute("SELECT count(*) FROM artists").fetchone()[0], 0)
        self.assertTrue((self.photos / "0123456789abcdef.jpg").exists())

    def test_an_unmoved_artist_keeps_its_photo(self) -> None:
        raw = self.old(SELECTOR_VERSION)
        key = self.put_schema_2_artist(raw, "The Lamplighters", photo_file="kept.jpg")
        row = ln_cache.artist_row(self.reopen(), key)
        assert row is not None
        self.assertEqual(row["photo_file"], "kept.jpg")

    def test_an_album_cover_with_a_selector_moves(self) -> None:
        raw = self.old(SELECTOR_VERSION)
        old = ln_names.schema_2_album_cover_key(HEART_NY, "Harbor Lights")
        ln_cache.put_cover(
            raw, key=old, state="review", now=NOW, artist=HEART_NY,
            album="Harbor Lights",
        )  # fmt: skip
        conn = self.reopen()
        self.assertIsNone(ln_cache.cover_row(conn, old))
        new = ln_names.album_cover_key("I \u2764 NY", "Harbor Lights")
        self.assertIsNotNone(ln_cache.cover_row(conn, new))

    def test_a_moved_album_cover_with_a_file_is_dropped(self) -> None:
        raw = self.old(SELECTOR_VERSION)
        old = ln_names.schema_2_album_cover_key(HEART_NY, "Harbor Lights")
        ln_cache.put_cover(
            raw, key=old, state="held", now=NOW, file=f"{old}.jpg", artist=HEART_NY,
            album="Harbor Lights",
        )  # fmt: skip
        conn = self.reopen()
        self.assertEqual(conn.execute("SELECT count(*) FROM covers").fetchone()[0], 0)


class CasefoldUpgradeTest(UpgradeCase):
    """A schema-3 cache: its keys left apart what casefold splits, which keys now compose."""

    def put_schema_3_artist(
        self, raw: sqlite3.Connection, name: str, **fields: object
    ) -> str:
        key = schema_3_artist_key(name)
        ln_cache.put_artist(raw, key=key, name=name, state="review", now=NOW, **fields)
        ln_cache.put_candidates(
            raw, key, [Verdict(Candidate(_ln_fixtures.MBID_1, name, ""), ())]
        )
        return key

    def test_the_version_is_current_after_a_schema_3_cache_opens(self) -> None:
        self.old(CASEFOLD_VERSION).close()
        conn = self.reopen()
        self.assertEqual(ln_cache.get_meta(conn, "schema_version"), CURRENT)

    def test_an_artist_casefold_decomposed_moves_with_its_candidates(self) -> None:
        raw = self.old(CASEFOLD_VERSION)
        old = self.put_schema_3_artist(raw, GREEK)
        self.assertEqual(old, "\u03b6\u03c9\u03b9\u0308\u0301 lantern")
        conn = self.reopen()
        self.assertIsNone(ln_cache.artist_row(conn, old))
        new = "\u03b6\u03c9\u0390 lantern"
        self.assertIsNotNone(ln_cache.artist_row(conn, new))
        self.assertEqual(len(ln_cache.candidate_rows(conn, new)), 1)

    def test_an_iota_and_acute_artist_moves_to_its_composed_key(self) -> None:
        raw = self.old(CASEFOLD_VERSION)
        self.assertEqual(
            self.put_schema_3_artist(raw, IOTA_ACUTE), "\u1f02\u03b9\u0301"
        )
        row = ln_cache.artist_row(self.reopen(), "\u1f02\u03af")
        assert row is not None
        self.assertEqual(row["name"], IOTA_ACUTE)

    def test_a_moved_artist_with_a_photo_is_dropped_and_its_file_left(self) -> None:
        # Dropped, not moved: the row is fetched again; the cache never deletes a file.
        self.photos.mkdir(parents=True, exist_ok=True)
        (self.photos / "0123456789abcdef.jpg").write_bytes(b"invented")
        raw = self.old(CASEFOLD_VERSION)
        self.put_schema_3_artist(raw, GREEK, photo_file="0123456789abcdef.jpg")
        conn = self.reopen()
        self.assertEqual(conn.execute("SELECT count(*) FROM artists").fetchone()[0], 0)
        self.assertTrue((self.photos / "0123456789abcdef.jpg").exists())

    def test_an_album_cover_casefold_decomposed_moves(self) -> None:
        raw = self.old(CASEFOLD_VERSION)
        old = ln_names.schema_3_album_cover_key(GREEK, "Harbor Lights")
        ln_cache.put_cover(
            raw, key=old, state="review", now=NOW, artist=GREEK, album="Harbor Lights"
        )
        conn = self.reopen()
        self.assertIsNone(ln_cache.cover_row(conn, old))
        new = ln_names.album_cover_key(GREEK, "Harbor Lights")
        self.assertNotEqual(old, new)
        self.assertIsNotNone(ln_cache.cover_row(conn, new))

    def test_a_schema_1_cache_reaches_the_composed_key_in_one_pass(self) -> None:
        raw = self.old()
        self.put_old_artist(raw, GREEK)
        conn = self.reopen()
        self.assertIsNotNone(ln_cache.artist_row(conn, "\u03b6\u03c9\u0390 lantern"))
        self.assertEqual(ln_cache.get_meta(conn, "schema_version"), CURRENT)


class ErasedNameUpgradeTest(UpgradeCase):
    """A schema-4 cache: a name the folds erased keyed "", which keys now spell out."""

    def test_the_version_is_current_after_a_schema_4_cache_opens(self) -> None:
        self.old(ERASED_VERSION).close()
        conn = self.reopen()
        self.assertEqual(ln_cache.get_meta(conn, "schema_version"), CURRENT)

    def test_an_artist_keyed_empty_moves_to_its_own_text(self) -> None:
        raw = self.old(ERASED_VERSION)
        ln_cache.put_artist(raw, key="", name=MODIFIERS, state="review", now=NOW)
        ln_cache.put_candidates(
            raw, "", [Verdict(Candidate(_ln_fixtures.MBID_1, MODIFIERS, ""), ())]
        )
        conn = self.reopen()
        self.assertIsNone(ln_cache.artist_row(conn, ""))
        row = ln_cache.artist_row(conn, MODIFIERS)
        assert row is not None
        self.assertEqual(row["name"], MODIFIERS)
        self.assertEqual(len(ln_cache.candidate_rows(conn, MODIFIERS)), 1)

    def test_an_album_cover_keyed_as_a_blank_album_moves(self) -> None:
        raw = self.old(ERASED_VERSION)
        old = ln_names.schema_4_album_cover_key("A", MODIFIER)
        self.assertEqual(old, ln_names.schema_4_album_cover_key("A", MODIFIERS))
        ln_cache.put_cover(
            raw, key=old, state="review", now=NOW, artist="A", album=MODIFIER
        )
        conn = self.reopen()
        self.assertIsNone(ln_cache.cover_row(conn, old))
        new = ln_names.album_cover_key("A", MODIFIER)
        self.assertNotEqual(new, ln_names.album_cover_key("A", MODIFIERS))
        self.assertIsNotNone(ln_cache.cover_row(conn, new))

    def test_a_moved_album_cover_with_a_file_is_dropped_and_its_file_left(
        self,
    ) -> None:
        # Its file is named after the key it shared with every such album of the artist.
        raw = self.old(ERASED_VERSION)
        old = ln_names.schema_4_album_cover_key("A", MODIFIER)
        covers = ln_paths.paths_for(self.path.parent.parent).covers
        covers.mkdir(parents=True, exist_ok=True)
        (covers / f"{old}.jpg").write_bytes(b"invented")
        ln_cache.put_cover(
            raw, key=old, state="held", now=NOW, file=f"{old}.jpg", artist="A",
            album=MODIFIER,
        )  # fmt: skip
        conn = self.reopen()
        self.assertEqual(conn.execute("SELECT count(*) FROM covers").fetchone()[0], 0)
        self.assertTrue((covers / f"{old}.jpg").exists())

    def test_an_unmoved_artist_keeps_its_photo(self) -> None:
        raw = self.old(ERASED_VERSION)
        ln_cache.put_artist(
            raw, key="the lamplighters", name="The Lamplighters", state="sure",
            now=NOW, photo_file="kept.jpg",
        )  # fmt: skip
        row = ln_cache.artist_row(self.reopen(), "the lamplighters")
        assert row is not None
        self.assertEqual(row["photo_file"], "kept.jpg")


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


class Schema8UpgradeTest(UpgradeCase):
    """Schema 8 adds catalog_provider and artwork_url columns to covers."""

    def test_schema_7_cache_gains_provider_and_artwork_columns(self) -> None:
        self.assertEqual(ln_cache.SCHEMA_VERSION, 8)
        raw = self.old(7)
        raw.execute("DROP TABLE covers")
        raw.execute(
            "CREATE TABLE covers(key TEXT PRIMARY KEY, artist TEXT, album TEXT, "
            "catalog_id TEXT, state TEXT NOT NULL CHECK (state IN ('held','review','failed')), "
            "file TEXT, source_url TEXT, reason TEXT, fetched_at INTEGER NOT NULL, "
            "attempts INTEGER NOT NULL DEFAULT 0, retry_at INTEGER)"
        )
        raw.execute(
            "INSERT INTO covers(key, artist, album, catalog_id, state, file, fetched_at) "
            "VALUES('catalog-1', 'A', 'B', '1', 'held', 'catalog-1.jpg', ?)",
            (NOW,),
        )
        conn = self.reopen()
        self.assertEqual(ln_cache.get_meta(conn, "schema_version"), "8")
        cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(covers)")}
        self.assertTrue({"catalog_provider", "artwork_url"} <= cols)
        ln_cache.mark_cover_failed(
            conn, key="catalog-spotify-0123456789abcdef", reason="timeout",
            now=NOW - 2 * ln_cache.RETRY_FIRST_S, artist="A", album="B",
            catalog_id="sp1", catalog_provider="spotify",
            artwork_url="https://i.scdn.co/image/x",
        )  # fmt: skip
        due = ln_cache.due_failures(conn, NOW)
        self.assertEqual(
            (due[0].catalog_provider, due[0].artwork_url),
            ("spotify", "https://i.scdn.co/image/x"),
        )


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
