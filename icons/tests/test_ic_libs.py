"""The shared-library lookup: this tree's shape, an export's shape, and a missing library."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path, PurePosixPath

import _ic_fixtures  # noqa: F401 - src/ on sys.path
import ic_libs

_NAME = PurePosixPath("inkscape_locate")
_MARKER = "inkscape_locate.py"


class LibraryFolderTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.start = self.root / "icons" / "src" / "x.py"

    def plant(self, folder: Path) -> Path:
        """A library folder at `folder`, marked by its module."""
        folder.mkdir(parents=True)
        (folder / _MARKER).touch()
        return folder

    def test_a_folder_outside_the_root_is_not_taken(self) -> None:
        self.plant(self.root / "utilities" / "inkscape_locate")
        with self.assertRaisesRegex(ImportError, "inkscape_locate not found"):
            ic_libs.library_folder(_NAME, _MARKER, self.start)

    def test_an_exports_vendored_folder_is_found(self) -> None:
        folder = self.plant(self.root / "inkscape_locate")
        self.assertEqual(folder, ic_libs.library_folder(_NAME, _MARKER, self.start))

    def test_a_folder_without_its_module_is_passed_over(self) -> None:
        (self.root / "inkscape_locate").mkdir()
        with self.assertRaisesRegex(ImportError, "inkscape_locate not found"):
            ic_libs.library_folder(_NAME, _MARKER, self.start)

    def test_every_library_resolves_in_this_tree(self) -> None:
        folders = ic_libs.library_folders(Path(ic_libs.__file__).resolve())
        self.assertEqual(len(ic_libs.LIBRARIES), len(folders))
