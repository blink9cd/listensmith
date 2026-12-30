"""Tests for `scrob_config`: port validation and atomic 0600 config updates."""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _scrob_fixtures as fx  # noqa: E402, F401 - puts src/ and signed_app on sys.path
import app_bundle  # noqa: E402 - on sys.path once _scrob_fixtures is imported
import atomic_write  # noqa: E402 - on sys.path once _scrob_fixtures is imported
import scrob_config  # noqa: E402 - on sys.path once _scrob_fixtures is imported

if sys.platform == "win32":
    raise unittest.SkipTest("the adapter runs on macOS only")  # pragma: only-on win32


class ValidatePortTest(unittest.TestCase):
    """Port validation accepts 1..65535 and refuses everything outside."""

    def test_valid_bounds_pass(self) -> None:
        self.assertEqual(scrob_config.validate_port("store_port", 1), 1)
        self.assertEqual(scrob_config.validate_port("relay_port", 65535), 65535)

    def test_out_of_range_is_refused(self) -> None:
        for bad in (0, -1, 65536):
            with self.subTest(bad=bad), self.assertRaises(app_bundle.Refused):
                scrob_config.validate_port("store_port", bad)


class WritePortConfigTest(unittest.TestCase):
    """Atomic 0600 writes preserve other keys and refuse symlinks or corrupt JSON."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.config = self.home / ".config" / "listensmith" / "apple-music.json"

    def test_writes_new_file_with_0600_and_0700_parent(self) -> None:
        scrob_config.write_port_config(
            self.config, store_port=47831, relay_port=47832, under=self.home
        )
        data = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertEqual(data, {"relay_port": 47832, "store_port": 47831})
        self.assertEqual(stat.S_IMODE(self.config.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.config.parent.stat().st_mode), 0o700)

    def test_preserves_other_keys_when_updating_one_port(self) -> None:
        self.config.parent.mkdir(parents=True, exist_ok=True)
        atomic_write.replace_text(
            self.config, json.dumps({"relay_port": 47999, "extra": "kept"}) + "\n"
        )
        scrob_config.write_port_config(
            self.config, store_port=47840, relay_port=None, under=self.home
        )
        data = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertEqual(
            data, {"extra": "kept", "relay_port": 47999, "store_port": 47840}
        )

    def test_updates_relay_port_only(self) -> None:
        scrob_config.write_port_config(
            self.config, store_port=None, relay_port=47850, under=self.home
        )
        data = json.loads(self.config.read_text(encoding="utf-8"))
        self.assertEqual(data, {"relay_port": 47850})

    def test_refuses_dotdot_and_symlink_paths(self) -> None:
        climbing = self.home / ".config" / ".." / "apple-music.json"
        with self.assertRaises(app_bundle.Refused):
            scrob_config.read_existing_config(climbing, under=self.home)

        target = self.home / "target.json"
        atomic_write.replace_text(target, "{}")
        self.config.parent.mkdir(parents=True, exist_ok=True)
        self.config.symlink_to(target)
        with self.assertRaises(app_bundle.Refused):
            scrob_config.read_existing_config(self.config, under=self.home)

    def test_refuses_symlinked_ancestor_and_handles_unrelated_under(self) -> None:
        real_dir = self.home / "real_dir"
        real_dir.mkdir()
        linked_parent = self.home / "linked_parent"
        linked_parent.symlink_to(real_dir)
        cfg = linked_parent / "apple-music.json"
        with self.assertRaises(app_bundle.Refused):
            scrob_config.read_existing_config(cfg, under=self.home)

        # When `under` is not an ancestor of `config_file`, the walk still terminates.
        other_root = self.home / "other"
        other_root.mkdir()
        self.assertEqual(
            scrob_config.read_existing_config(self.config, under=other_root), {}
        )
        self.assertEqual(scrob_config.read_existing_config(self.config, under=None), {})

    def test_refuses_corrupt_or_non_object_existing_config(self) -> None:
        self.config.parent.mkdir(parents=True, exist_ok=True)
        atomic_write.replace_text(self.config, "{not json")
        with self.assertRaises(app_bundle.Refused):
            scrob_config.read_existing_config(self.config, under=self.home)

        atomic_write.replace_text(self.config, "[]")
        with self.assertRaises(app_bundle.Refused):
            scrob_config.read_existing_config(self.config, under=self.home)

    def test_refuses_when_parent_dir_cannot_be_opened_privately(self) -> None:
        with (
            mock.patch.object(os, "open", side_effect=PermissionError("denied")),
            self.assertRaises(app_bundle.Refused),
        ):
            scrob_config.write_port_config(
                self.config, store_port=47831, relay_port=None, under=self.home
            )


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
