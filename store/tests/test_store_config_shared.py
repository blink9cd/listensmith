"""`store_config`'s shared names: the config folder, the git-free reader, the private modes.

Every store module that names a config file, makes a private folder or writes a private
file reaches the one copy in `store_config` through the module, so patching that copy
moves every caller; a caller holding a copy of its own stays put, and its test fails.
"""

from __future__ import annotations

import os
import stat
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_fixtures as fixtures  # noqa: E402 - the suite's bootstrap
import _store_host_fixtures as kits  # noqa: E402
import atomic_write  # noqa: E402 - on sys.path once the fixtures are imported
import contract  # noqa: E402 - on sys.path once the fixtures are imported
import store_config  # noqa: E402 - on sys.path once the fixtures are imported
import store_db  # noqa: E402 - on sys.path once the fixtures are imported
import store_export  # noqa: E402 - on sys.path once the fixtures are imported
import store_token  # noqa: E402 - on sys.path once the fixtures are imported

#: Modes no default holds, so a file or folder made with them followed the patch.
PATCHED_FOLDER = 0o750
PATCHED_FILE = 0o640
#: Owner read only: a token file the token's own safety check still accepts.
PATCHED_TOKEN_FILE = 0o400


def mode_of(path: Path) -> int:
    """The permission bits of `path`."""
    return stat.S_IMODE(path.stat().st_mode)


def current_umask() -> int:
    """The process umask, read by setting it and setting it back."""
    mask = os.umask(0)
    os.umask(mask)
    return mask


class ConfigFolderTests(unittest.TestCase):
    """One config folder, `config_dir`, which every config file is named in."""

    def setUp(self) -> None:
        self.kit = kits.make_kit(self)
        self.moved = self.kit.home / "moved"

    def test_the_config_folder_derives_from_home(self) -> None:
        home = Path("invented-home")
        self.assertEqual(
            store_config.config_dir(home), home / ".config" / "listensmith"
        )

    def test_the_config_and_the_token_follow_the_config_folder(self) -> None:
        with mock.patch.object(store_config, "config_dir", return_value=self.moved):
            self.assertEqual(
                store_config.config_path(self.kit.home), self.moved / "store.toml"
            )
            self.assertEqual(
                store_token.token_path(self.kit.home), self.moved / "token"
            )

    def test_the_relay_s_port_is_read_from_the_config_folder(self) -> None:
        default = contract.load_defaults().relay_port
        other = next(port for port in kits.user_ports() if port != default)
        self.moved.mkdir()
        atomic_write.replace_text(self.moved / "relay.toml", f"port = {other}\n")
        with mock.patch.object(store_config, "config_dir", return_value=self.moved):
            self.assertEqual(store_config.relay_port(self.kit.home), other)

    def test_help_shows_the_home_as_a_tilde(self) -> None:
        shown = store_config.config_dir(store_config.HELP_HOME)
        self.assertEqual(shown.parts[0], "~")


class ReadConfigFileTests(unittest.TestCase):
    """`read_config_file`: the config as the file states it, git never asked."""

    def setUp(self) -> None:
        self.kit = kits.make_kit(self)
        self.path = store_config.config_path(self.kit.home)

    def test_no_file_is_the_defaults(self) -> None:
        self.assertEqual(
            store_config.read_config_file(self.kit.home),
            kits.default_config(self.kit),
        )

    def test_the_file_s_values_are_read(self) -> None:
        data = self.kit.home / "elsewhere"
        self.path.parent.mkdir(parents=True)
        atomic_write.replace_text(self.path, f'data_dir = "{data}"\n')
        self.assertEqual(store_config.read_config_file(self.kit.home).data_dir, data)
        self.assertEqual(self.kit.git.calls, [])

    def test_a_broken_file_is_refused(self) -> None:
        self.path.parent.mkdir(parents=True)
        atomic_write.replace_text(self.path, "data_dir = \n")
        with self.assertRaisesRegex(store_config.ConfigError, "not valid TOML"):
            store_config.read_config_file(self.kit.home)

    def test_load_reads_through_it(self) -> None:
        stated = kits.default_config(self.kit)
        with mock.patch.object(store_config, "read_config_file", return_value=stated):
            self.assertIs(
                store_config.load_config(self.kit.home, self.kit.git.run), stated
            )


class PrivateFolderTests(unittest.TestCase):
    """One private-folder helper and one pair of modes, which every store writer takes."""

    def setUp(self) -> None:
        self.home = kits.make_kit(self).home

    def test_an_existing_folder_keeps_its_mode_when_asked(self) -> None:
        folder = self.home / "own"
        folder.mkdir(mode=0o755)
        folder.chmod(0o755)
        store_config.make_private_folder(folder, keep_existing=True)
        self.assertEqual(mode_of(folder), 0o755)

    def test_a_new_folder_kept_is_still_made_private(self) -> None:
        folder = self.home / "a" / "b"
        store_config.make_private_folder(folder, keep_existing=True)
        self.assertEqual(mode_of(folder), store_config.FOLDER_MODE)

    def test_the_token_takes_the_one_modes(self) -> None:
        path = store_token.token_path(self.home)
        with (
            mock.patch.object(store_config, "FOLDER_MODE", PATCHED_FOLDER),
            mock.patch.object(store_config, "FILE_MODE", PATCHED_TOKEN_FILE),
        ):
            # The temporary home's owner is this process's user, read without os.getuid.
            store_token.ensure_token(path, uid=self.home.stat().st_uid)
        self.assertEqual(mode_of(path.parent), PATCHED_FOLDER)
        self.assertEqual(mode_of(path), PATCHED_TOKEN_FILE)

    def test_the_database_folder_takes_the_one_folder_mode(self) -> None:
        path = fixtures.store_path(self)
        with mock.patch.object(store_config, "FOLDER_MODE", PATCHED_FOLDER):
            store_db.open_store(path).close()
        self.assertEqual(mode_of(path.parent), PATCHED_FOLDER)

    def test_an_existing_database_folder_keeps_its_mode(self) -> None:
        path = fixtures.store_path(self)
        path.parent.mkdir(mode=0o755)
        path.parent.chmod(0o755)
        store_db.open_store(path).close()
        self.assertEqual(mode_of(path.parent), 0o755)

    def test_the_export_takes_the_one_modes(self) -> None:
        staging = self.home / "staging"
        with (
            mock.patch.object(store_config, "FOLDER_MODE", PATCHED_FOLDER),
            mock.patch.object(store_config, "FILE_MODE", PATCHED_FILE),
        ):
            store_export.make_private_folder_exclusive(staging)
            store_export.put(staging, "member", b"invented")
            store_export.reserve(self.home / "final")
        self.assertEqual(mode_of(staging), PATCHED_FOLDER)
        self.assertEqual(mode_of(staging / "member"), PATCHED_FILE)
        # reserve's exclusive mkdir sets no mode after it, so the umask still applies.
        self.assertEqual(
            mode_of(self.home / "final"), PATCHED_FOLDER & ~current_umask()
        )

    def test_the_export_s_folder_must_be_absent(self) -> None:
        staging = self.home / "staging"
        staging.mkdir()
        with self.assertRaises(FileExistsError):
            store_export.make_private_folder_exclusive(staging)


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
            store_config.prepare_export_destination(self.destination, "install")
        return str(caught.exception)

    def test_a_link_planted_before_the_folder_is_made_is_refused(self) -> None:
        def plant(path: object, mode: int = 0o777) -> None:
            self.destination.symlink_to(self.victim)
            self.real_mkdir(path, mode)  # type: ignore[arg-type]

        self.assertIn("is not a folder", self.prepare_with(plant))
        self.assertEqual(mode_of(self.victim), 0o755)

    def test_a_link_swapped_in_after_the_folder_is_made_is_refused(self) -> None:
        def plant(path: object, mode: int = 0o777) -> None:
            self.real_mkdir(path, mode)  # type: ignore[arg-type]
            os.rmdir(self.destination)
            self.destination.symlink_to(self.victim)

        self.assertIn("cannot be made", self.prepare_with(plant))
        self.assertEqual(mode_of(self.victim), 0o755)

    def test_a_folder_made_meanwhile_is_kept_as_it_is(self) -> None:
        def plant(path: object, mode: int = 0o777) -> None:
            self.real_mkdir(path, 0o755)  # type: ignore[arg-type]
            self.real_mkdir(path, mode)  # type: ignore[arg-type]

        with mock.patch.object(os, "mkdir", plant):
            store_config.prepare_export_destination(self.destination, "install")
        self.assertEqual(mode_of(self.destination), 0o755 & ~current_umask())


if __name__ == "__main__":
    unittest.main()
