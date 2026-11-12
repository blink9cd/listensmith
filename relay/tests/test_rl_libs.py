"""Tests for rl_libs: the library lookup, the linernotes folder and what lands on the path."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

import _rl_fixtures
import rl_libs

_SRC = Path(rl_libs.__file__).resolve()


class LibraryFoldersTest(unittest.TestCase):
    def test_every_named_library_is_found_and_on_the_path(self) -> None:
        folders = rl_libs.library_folders(rl_libs.LIBRARIES, _SRC)
        self.assertEqual(len(folders), len(rl_libs.LIBRARIES))
        for folder in folders:
            with self.subTest(folder=folder.name):
                self.assertIn(str(folder), sys.path)

    def test_a_missing_library_is_named(self) -> None:
        with self.assertRaises(ImportError) as caught:
            rl_libs.library_folders(("no_such_library",), _SRC)
        self.assertIn("no_such_library", str(caught.exception))

    def test_the_named_libraries(self) -> None:
        self.assertEqual(
            rl_libs.LIBRARIES,
            (
                "stdio_utf8",
                "help_formatter",
                "atomic_write",
                "bounded_run",
                "os_schedule_gen",
                "launchd_agent",
            ),
        )


class LinernotesFolderTest(unittest.TestCase):
    def test_finds_the_real_folder(self) -> None:
        folder = rl_libs.linernotes_src_folder(_SRC)
        self.assertTrue((folder / "ln_libs.py").is_file())
        self.assertIn(str(folder), sys.path)

    def test_a_tree_without_linernotes_raises_import_error(self) -> None:
        home = _rl_fixtures.temp_home(self)
        with self.assertRaises(ImportError) as caught:
            rl_libs.linernotes_src_folder(home / "a" / "b" / "c" / "d.py")
        self.assertIn("linernotes", str(caught.exception))


class ImportedModulesTest(unittest.TestCase):
    def test_the_store_the_contract_and_linernotes_are_importable(self) -> None:
        import contract  # noqa: F401 - the import is the assertion
        import ln_read  # noqa: F401 - the import is the assertion
        import store_config  # noqa: F401 - the import is the assertion
        import store_token  # noqa: F401 - the import is the assertion


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
