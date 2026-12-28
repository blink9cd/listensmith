"""Tests that a locked publish can work: the committed lock files fit the installer."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _tk_fixtures  # noqa: E402, F401 - puts tray_kit's src/ on sys.path
import tk_install  # noqa: E402 - on sys.path once _tk_fixtures is imported


class PublishLockFilesTest(unittest.TestCase):
    """The committed lock files cover the runtime the installer publishes for."""

    def test_lock_files_name_the_published_runtime(self) -> None:
        windows = Path(tk_install.__file__).resolve().parents[1] / "windows"
        for project in ("Core", "Shell"):
            with self.subTest(project=project):
                lock = json.loads(
                    (windows / project / "packages.lock.json").read_text(
                        encoding="utf-8-sig"
                    )
                )
                self.assertTrue(
                    any(name.endswith("/win-x64") for name in lock["dependencies"])
                )


if __name__ == "__main__":
    unittest.main()
