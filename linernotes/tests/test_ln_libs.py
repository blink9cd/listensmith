"""Tests for ln_libs: the library lookup at the root and the cover_art folder."""

from __future__ import annotations

import unittest
from pathlib import Path

import _ln_fixtures
import atomic_write
import ln_libs

_SRC = Path(ln_libs.__file__).resolve()


class CoverArtFolderTest(unittest.TestCase):
    def test_finds_the_real_folder_from_this_file(self) -> None:
        folder = ln_libs.cover_art_folder(_SRC)
        self.assertTrue((folder / "cover_art.py").is_file())

    def test_raises_import_error_from_a_tree_without_one(self) -> None:
        home = _ln_fixtures.temp_home(self)
        with self.assertRaises(ImportError) as caught:
            ln_libs.cover_art_folder(home / "a" / "b" / "c.py")
        self.assertIn("cover_art", str(caught.exception))

    def test_only_the_folder_at_the_root_is_taken(self) -> None:
        home = _ln_fixtures.temp_home(self)
        start = home / "x" / "linernotes" / "src" / "ln_libs.py"
        planted = home / ln_libs.COVER_ART
        planted.mkdir(parents=True)
        atomic_write.replace_text(planted / "cover_art.py", "")
        with self.assertRaises(ImportError):
            ln_libs.cover_art_folder(start)
        root = home / "x" / ln_libs.COVER_ART
        root.mkdir(parents=True)
        atomic_write.replace_text(root / "cover_art.py", "")
        self.assertEqual(ln_libs.cover_art_folder(start), root)


class StoreSrcFolderTest(unittest.TestCase):
    def test_finds_the_real_store(self) -> None:
        self.assertTrue(ln_libs.store_src_folder(_SRC).is_dir())

    def test_a_tree_without_a_store_raises_import_error(self) -> None:
        home = _ln_fixtures.temp_home(self)
        with self.assertRaises(ImportError):
            ln_libs.store_src_folder(home / "a" / "b" / "c" / "d.py")


class LibraryFoldersTest(unittest.TestCase):
    def test_every_named_library_is_found(self) -> None:
        folders = ln_libs.library_folders(ln_libs.LIBRARIES, _SRC)
        self.assertEqual(len(folders), len(ln_libs.LIBRARIES))

    def test_a_missing_library_is_named(self) -> None:
        with self.assertRaises(ImportError) as caught:
            ln_libs.library_folders(("no_such_library",), _SRC)
        self.assertIn("no_such_library", str(caught.exception))

    def test_the_store_and_its_contract_are_importable(self) -> None:
        import store_config  # noqa: F401 - the import is the assertion
        import store_db  # noqa: F401 - the import is the assertion


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
