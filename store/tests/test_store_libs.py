"""`store_libs`: the one library lookup and the contract, or an ImportError naming them."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_fixtures as fixtures  # noqa: E402, F401 - the suite's bootstrap
import store_libs  # noqa: E402 - on sys.path once fixtures is imported
from bounded_run import run_bounded  # noqa: E402 - on sys.path once store_libs is

#: The store's private modules, each of which must import with only `src/` on the path.
SRC_DIR = Path(store_libs.__file__).resolve().parent
#: The bound on one fresh interpreter's import.
IMPORT_TIMEOUT_S = 60.0


class LibsTests(unittest.TestCase):
    """Each library resolves to its folder at the root; a missing one fails the import."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.start = self.root / "project" / "store" / "src" / "store_libs.py"
        self.start.parent.mkdir(parents=True)

    def test_every_library_is_on_the_path(self) -> None:
        for name in store_libs.LIBRARIES:
            with self.subTest(library=name):
                folder = store_libs.root_library(name, Path(store_libs.__file__))
                self.assertIn(str(folder), sys.path)

    def test_only_the_folder_at_the_root_is_taken(self) -> None:
        planted = self.root / "widget"
        planted.mkdir()
        (planted / "widget.py").touch()
        with self.assertRaises(ImportError):
            store_libs.root_library("widget", self.start)
        beside = self.root / "project" / "widget"
        beside.mkdir()
        (beside / "widget.py").touch()
        self.assertEqual(store_libs.root_library("widget", self.start), beside)

    def test_a_missing_library_names_where_it_was_looked_for(self) -> None:
        with self.assertRaises(ImportError) as caught:
            store_libs.root_library("absent_widget", self.start)
        self.assertIn(
            "listensmith: shared library absent_widget not found at",
            str(caught.exception),
        )

    def test_library_folders_take_each_folder_from_root_library(self) -> None:
        with mock.patch.object(
            store_libs, "root_library", side_effect=lambda name, _: Path("seen") / name
        ):
            found = store_libs.library_folders(["one", "two"], self.start)
        self.assertEqual(found, [Path("seen") / "one", Path("seen") / "two"])

    def test_the_contract_folder_is_two_levels_up(self) -> None:
        contract = self.root / "project" / "contract"
        contract.mkdir()
        (contract / "contract.py").touch()
        self.assertEqual(store_libs.contract_folder(self.start), contract)

    def test_a_missing_contract_raises_import_error(self) -> None:
        with self.assertRaisesRegex(ImportError, "shared library contract not found"):
            store_libs.contract_folder(self.start)


class ImportAloneTests(unittest.TestCase):
    """Every module under src/ imports alone, with only src/ put on the path.

    Isolated (`-I`), so neither an inherited PYTHONPATH nor the working folder can
    satisfy an import the module's own `store_libs` should.
    """

    def test_each_module_imports_in_a_fresh_interpreter(self) -> None:
        for path in sorted(SRC_DIR.glob("store_*.py")):
            code = (
                f"import sys; sys.path.insert(0, {str(SRC_DIR)!r}); import {path.stem}"
            )
            with self.subTest(module=path.stem):
                done = run_bounded(
                    [sys.executable, "-I", "-c", code], timeout=IMPORT_TIMEOUT_S
                )
                self.assertEqual(done.returncode, 0, done.stderr)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
