"""mon_libs: the store's src and the menu-bar kit (`menubar_kit/`), each at its fixed place.

The real tree is searched only read-only; every other tree is an invented one in a
temporary folder.
"""

from __future__ import annotations

import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mon_fixtures  # noqa: E402, F401 - puts the Monitor's modules on sys.path
import atomic_write  # noqa: E402 - on sys.path once _mon_fixtures is imported
import mon_libs  # noqa: E402 - on sys.path once _mon_fixtures is imported
import store_libs  # noqa: E402 - on sys.path once _mon_fixtures is imported

_SRC = Path(mon_libs.__file__).resolve()


class TreeCase(unittest.TestCase):
    """An invented tree under a temporary root."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()

    def touch(self, relative: str) -> Path:
        """Make an empty file at `relative` under the root; return it."""
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write.replace_text(path, "")
        return path


class KitFolderTest(TreeCase):
    """The menu-bar kit is found at the repository root, and only there."""

    def test_finds_the_real_folder_from_this_file(self) -> None:
        folder = mon_libs.kit_folder(_SRC)
        self.assertTrue((folder / "menubar_kit.py").is_file())

    def test_a_folder_above_the_root_is_never_taken(self) -> None:
        self.touch("menubar_kit/menubar_kit.py")
        with self.assertRaises(ImportError):
            mon_libs.kit_folder(self.root / "project/monitor/src/mon_libs.py")

    def test_the_folder_at_the_root(self) -> None:
        found = self.touch("menubar_kit/menubar_kit.py")
        start = self.root / "monitor/src/mon_libs.py"
        self.assertEqual(mon_libs.kit_folder(start), found.parent)

    def test_a_tree_without_one_raises_import_error(self) -> None:
        with self.assertRaises(ImportError) as caught:
            mon_libs.kit_folder(self.root / "a" / "b" / "c.py")
        self.assertIn("menubar_kit", str(caught.exception))


class StoreSrcFolderTest(TreeCase):
    """The store's src/ is two levels above the Monitor's src/."""

    def test_finds_the_real_store(self) -> None:
        self.assertTrue(mon_libs.store_src_folder(_SRC).is_dir())

    def test_a_tree_without_a_store_raises_import_error(self) -> None:
        with self.assertRaises(ImportError) as caught:
            mon_libs.store_src_folder(self.root / "a" / "b" / "c" / "d.py")
        self.assertIn("store", str(caught.exception))


class BootstrapTest(unittest.TestCase):
    """Importing mon_libs puts every library the Monitor imports on sys.path."""

    def test_the_libraries_import(self) -> None:
        import app_bundle  # noqa: F401 - the import is the assertion
        import atomic_write  # noqa: F401 - the import is the assertion
        import launchd_agent  # noqa: F401 - the import is the assertion
        import mk_agent  # noqa: F401 - the import is the assertion
        import mk_layout  # noqa: F401 - the import is the assertion
        import mk_status  # noqa: F401 - the import is the assertion
        import store_report  # noqa: F401 - the import is the assertion
        import swgate_signing  # noqa: F401 - the import is the assertion

    def test_each_store_library_comes_from_the_stores_lookup(self) -> None:
        with (
            mock.patch.object(sys, "path", list(sys.path)),
            mock.patch.object(
                store_libs,
                "root_library",
                side_effect=lambda name, _: Path("seen") / name,
            ),
        ):
            runpy.run_path(str(_SRC))
            on_path = list(sys.path)
        for name in mon_libs.LIBRARIES:
            with self.subTest(library=name):
                self.assertIn(str(Path("seen") / name), on_path)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
