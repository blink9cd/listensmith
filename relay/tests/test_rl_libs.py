"""Tests for rl_libs: the library lookup, the linernotes folder and what lands on the path."""

from __future__ import annotations

import runpy
import sys
import unittest
from pathlib import Path
from unittest import mock

import _rl_fixtures
import rl_libs
import store_libs

_SRC = Path(rl_libs.__file__).resolve()


class LibraryFoldersTest(unittest.TestCase):
    def test_every_named_library_is_on_the_path(self) -> None:
        for name in rl_libs.LIBRARIES:
            with self.subTest(library=name):
                folder = store_libs.root_library(name, _SRC)
                self.assertIn(str(folder), sys.path)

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
                "agent_scheduler",
                "schtasks_agent",
            ),
        )


class BootstrapTest(unittest.TestCase):
    def test_each_library_comes_from_the_stores_lookup(self) -> None:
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
        for name in rl_libs.LIBRARIES:
            with self.subTest(library=name):
                self.assertIn(str(Path("seen") / name), on_path)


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


class SignedAppFolderTest(unittest.TestCase):
    """signed_app is found at the repository root, and only there."""

    def touch(self, relative: str) -> Path:
        """Make an empty file at `relative` under a temporary root; return it."""
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")
        return path

    def setUp(self) -> None:
        self.root = _rl_fixtures.temp_home(self)

    def test_finds_the_real_folder_and_puts_it_on_the_path(self) -> None:
        folder = rl_libs.signed_app_folder(_SRC)
        self.assertTrue((folder / "signed_app.py").is_file())
        self.assertIn(str(folder), sys.path)

    def test_a_folder_above_the_root_is_never_taken(self) -> None:
        self.touch("signed_app/signed_app.py")
        with self.assertRaises(ImportError):
            rl_libs.signed_app_folder(self.root / "project/relay/src/rl_libs.py")

    def test_the_folder_at_the_root(self) -> None:
        found = self.touch("signed_app/signed_app.py")
        start = self.root / "relay/src/rl_libs.py"
        self.assertEqual(rl_libs.signed_app_folder(start), found.parent)

    def test_a_tree_without_one_raises_import_error(self) -> None:
        with self.assertRaises(ImportError) as caught:
            rl_libs.signed_app_folder(self.root / "a" / "b" / "c.py")
        self.assertIn("signed_app", str(caught.exception))


class ImportedModulesTest(unittest.TestCase):
    def test_the_store_the_contract_and_linernotes_are_importable(self) -> None:
        import contract  # noqa: F401 - the import is the assertion
        import ln_read  # noqa: F401 - the import is the assertion
        import store_config  # noqa: F401 - the import is the assertion
        import store_token  # noqa: F401 - the import is the assertion

    def test_signed_apps_modules_are_importable(self) -> None:
        import app_bundle  # noqa: F401 - the import is the assertion
        import app_install  # noqa: F401 - the import is the assertion


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
