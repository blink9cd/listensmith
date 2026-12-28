"""Tests for ln_paths: the config location, the data folder, the albums setting."""

from __future__ import annotations

import json
import os
import stat
import unittest
from pathlib import Path
from unittest import mock

import _ln_fixtures
import atomic_write
import ln_paths
import store_config


def write_store_toml(home: Path, text: str) -> None:
    path = store_config.config_path(home)
    path.parent.mkdir(parents=True)
    atomic_write.replace_text(path, text)


class PathsTest(unittest.TestCase):
    def test_config_path(self) -> None:
        home = Path("/h")
        self.assertEqual(
            ln_paths.config_path(home),
            home / ".config" / "listensmith" / "linernotes.toml",
        )

    def test_the_config_is_named_in_the_stores_config_folder(self) -> None:
        moved = Path("/h") / "moved"
        with mock.patch.object(store_config, "config_dir", return_value=moved):
            self.assertEqual(
                ln_paths.config_path(Path("/h")), moved / "linernotes.toml"
            )

    def test_the_data_folder_is_read_by_the_stores_reader(self) -> None:
        home = _ln_fixtures.temp_home(self)
        stated = store_config.StoreConfig(home / "stated", None, 48100, "05:40")
        with mock.patch.object(store_config, "read_config_file", return_value=stated):
            self.assertEqual(ln_paths.store_data_dir(home), home / "stated")

    def test_defaults_without_a_store_toml(self) -> None:
        home = _ln_fixtures.temp_home(self)
        self.assertEqual(
            ln_paths.store_data_dir(home), store_config.default_data_dir(home)
        )
        paths = ln_paths.paths_for(home)
        root = store_config.default_data_dir(home) / "linernotes"
        self.assertEqual(paths.root, root)
        self.assertEqual(paths.cache_db, root / "linernotes.sqlite3")
        self.assertEqual(paths.photos, root / "photos")
        self.assertEqual(paths.covers, root / "covers")
        self.assertEqual(paths.overrides_file, root / "overrides.toml")
        self.assertEqual(paths.overrides_dir, root / "overrides")
        self.assertEqual(paths.lock, root / "run.lock")
        self.assertEqual(
            paths.store_db, store_config.default_data_dir(home) / "listens.sqlite3"
        )

    def test_honors_a_store_toml_data_dir(self) -> None:
        home = _ln_fixtures.temp_home(self)
        data = home / "elsewhere"
        write_store_toml(home, f"data_dir = {json.dumps(str(data))}\n")
        self.assertEqual(ln_paths.store_data_dir(home), data)
        self.assertEqual(ln_paths.paths_for(home).root, data / "linernotes")
        self.assertEqual(ln_paths.paths_for(home).store_db, data / "listens.sqlite3")

    def test_a_store_toml_without_data_dir_falls_back(self) -> None:
        home = _ln_fixtures.temp_home(self)
        write_store_toml(home, "port = 9000\n")
        self.assertEqual(
            ln_paths.store_data_dir(home), store_config.default_data_dir(home)
        )


class AlbumsDirTest(unittest.TestCase):
    def test_none_without_a_config(self) -> None:
        self.assertIsNone(ln_paths.read_albums_dir(_ln_fixtures.temp_home(self)))

    def test_none_without_the_key(self) -> None:
        home = _ln_fixtures.temp_home(self)
        path = ln_paths.config_path(home)
        path.parent.mkdir(parents=True)
        atomic_write.replace_text(path, "other = 1\n")
        self.assertIsNone(ln_paths.read_albums_dir(home))

    def test_write_then_read_round_trip(self) -> None:
        home = _ln_fixtures.temp_home(self)
        albums = home / "Music" / 'Alb "q" ums'
        ln_paths.write_albums_dir(home, albums)
        self.assertEqual(ln_paths.read_albums_dir(home), albums)
        if os.name == "posix":
            mode = stat.S_IMODE(ln_paths.config_path(home).stat().st_mode)
            self.assertEqual(mode, 0o600)

    def test_a_tilde_expands_with_home(self) -> None:
        home = _ln_fixtures.temp_home(self)
        path = ln_paths.config_path(home)
        path.parent.mkdir(parents=True)
        atomic_write.replace_text(path, 'albums = "~/Music/Albums"\n')
        self.assertEqual(ln_paths.read_albums_dir(home), home / "Music" / "Albums")

    def test_a_non_string_albums_is_refused(self) -> None:
        home = _ln_fixtures.temp_home(self)
        path = ln_paths.config_path(home)
        path.parent.mkdir(parents=True)
        atomic_write.replace_text(path, "albums = 3\n")
        with self.assertRaises(store_config.ConfigError):
            ln_paths.read_albums_dir(home)


class UserAgentContactTest(unittest.TestCase):
    def test_none_without_config_or_key(self) -> None:
        home = _ln_fixtures.temp_home(self)
        self.assertIsNone(ln_paths.read_user_agent_contact(home))
        ln_paths.write_albums_dir(home, home / "Albums")
        self.assertIsNone(ln_paths.read_user_agent_contact(home))

    def test_reads_contact_and_write_albums_preserves_it(self) -> None:
        home = _ln_fixtures.temp_home(self)
        path = ln_paths.config_path(home)
        path.parent.mkdir(parents=True)
        atomic_write.replace_text(
            path, 'user_agent_contact = "https://example.org/contact"\n'
        )
        self.assertEqual(
            ln_paths.read_user_agent_contact(home), "https://example.org/contact"
        )
        ln_paths.write_albums_dir(home, home / "Albums")
        self.assertEqual(ln_paths.read_albums_dir(home), home / "Albums")
        self.assertEqual(
            ln_paths.read_user_agent_contact(home), "https://example.org/contact"
        )

    def test_non_string_contact_is_refused(self) -> None:
        home = _ln_fixtures.temp_home(self)
        path = ln_paths.config_path(home)
        path.parent.mkdir(parents=True)
        atomic_write.replace_text(path, "user_agent_contact = 42\n")
        with self.assertRaises(store_config.ConfigError):
            ln_paths.read_user_agent_contact(home)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
