"""`store_destination`: making, keeping, and refusing the export destination folder."""

from __future__ import annotations

import os
import stat
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_fixtures  # noqa: E402, F401 - the suite's bootstrap
import _store_host_fixtures as kits  # noqa: E402
import store_config  # noqa: E402 - on sys.path once the fixtures are imported
import store_destination  # noqa: E402 - on sys.path once the fixtures are imported

#: Mode no default holds, so a folder made with it followed the patch.
PATCHED_FOLDER = 0o750


def mode_of(path: Path) -> int:
    """The permission bits of `path`."""
    return stat.S_IMODE(path.stat().st_mode)


def current_umask() -> int:
    """The process umask, read by setting it and setting it back."""
    mask = os.umask(0)
    os.umask(mask)
    return mask


class ExportDestinationTests(unittest.TestCase):
    """Preparing the export destination makes a missing leaf owner-only and refuses hazards."""

    def setUp(self) -> None:
        self.home = kits.make_kit(self).home
        self.destination = self.home / "exports"

    def test_a_missing_destination_is_made_owner_only(self) -> None:
        store_destination.prepare_export_destination(self.destination, "install")
        self.assertTrue(self.destination.is_dir())
        if os.name == "posix":
            self.assertEqual(mode_of(self.destination), store_config.FOLDER_MODE)

    def test_a_new_destination_takes_the_one_folder_mode(self) -> None:
        with mock.patch.object(store_config, "FOLDER_MODE", PATCHED_FOLDER):
            store_destination.prepare_export_destination(self.destination, "install")
        if os.name == "posix":
            self.assertEqual(mode_of(self.destination), PATCHED_FOLDER)

    def test_an_existing_destination_keeps_its_mode(self) -> None:
        self.destination.mkdir(mode=0o755)
        self.destination.chmod(0o755)
        store_destination.prepare_export_destination(self.destination, "install")
        if os.name == "posix":
            self.assertEqual(mode_of(self.destination), 0o755)

    def test_a_file_at_the_destination_is_refused(self) -> None:
        self.destination.touch()
        with self.assertRaisesRegex(
            store_config.ConfigError, "install: export_destination is not a folder"
        ):
            store_destination.prepare_export_destination(self.destination, "install")

    def test_a_dangling_link_at_the_destination_is_refused(self) -> None:
        self.destination.symlink_to(self.home / "nowhere")
        with self.assertRaisesRegex(
            store_config.ConfigError, "install: export_destination is not a folder"
        ):
            store_destination.prepare_export_destination(self.destination, "install")

    def test_a_missing_parent_is_refused_without_creating_it(self) -> None:
        parent = self.home / "unmounted"
        with self.assertRaisesRegex(
            store_config.ConfigError, "install: export_destination has no parent folder"
        ):
            store_destination.prepare_export_destination(parent / "exports", "install")
        self.assertFalse(parent.exists())

    def test_an_uncreatable_destination_is_refused(self) -> None:
        blocker = self.home / "blocker"
        blocker.touch()
        with self.assertRaisesRegex(
            store_config.ConfigError, "install: export_destination cannot be made"
        ):
            store_destination.prepare_export_destination(blocker / "exports", "install")


class ExportDestinationRaceTests(unittest.TestCase):
    """A link planted at the export destination while install runs moves no mode."""

    def setUp(self) -> None:
        self.home = kits.make_kit(self).home
        self.victim = self.home / "victim"
        self.victim.mkdir(mode=0o755)
        self.victim.chmod(0o755)
        self.destination = self.home / "exports"
        self.real_mkdir = os.mkdir

    def prepare_with(self, plant: object) -> str:
        """Run prepare with `plant` swapped for os.mkdir; the ConfigError's text."""
        with (
            mock.patch.object(os, "mkdir", plant),
            self.assertRaises(store_config.ConfigError) as caught,
        ):
            store_destination.prepare_export_destination(self.destination, "install")
        return str(caught.exception)

    def test_a_link_planted_before_the_folder_is_made_is_refused(self) -> None:
        def plant(path: object, mode: int = 0o777) -> None:
            self.destination.symlink_to(self.victim)
            self.real_mkdir(path, mode)  # type: ignore[arg-type]

        self.assertIn("is not a folder", self.prepare_with(plant))
        if os.name == "posix":
            self.assertEqual(mode_of(self.victim), 0o755)

    def test_a_link_swapped_in_after_the_folder_is_made_is_refused(self) -> None:
        def plant(path: object, mode: int = 0o777) -> None:
            self.real_mkdir(path, mode)  # type: ignore[arg-type]
            os.rmdir(self.destination)
            self.destination.symlink_to(self.victim)

        self.assertIn("cannot be made", self.prepare_with(plant))
        if os.name == "posix":
            self.assertEqual(mode_of(self.victim), 0o755)

    def test_a_folder_made_meanwhile_is_kept_as_it_is(self) -> None:
        def plant(path: object, mode: int = 0o777) -> None:
            self.real_mkdir(path, 0o755)  # type: ignore[arg-type]
            self.real_mkdir(path, mode)  # type: ignore[arg-type]

        with mock.patch.object(os, "mkdir", plant):
            store_destination.prepare_export_destination(self.destination, "install")
        if os.name == "posix":
            self.assertEqual(mode_of(self.destination), 0o755 & ~current_umask())


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
