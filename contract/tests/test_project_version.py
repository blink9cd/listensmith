"""Grouped suite: project_version() is the one reader of the project's version."""

from __future__ import annotations

import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import contract  # noqa: E402 - import follows the sys.path bootstrap above


class ProjectVersionTests(unittest.TestCase):
    """The manifest's `[project].version`, or "unknown" when it cannot be read."""

    def test_the_pyproject_is_the_projects(self) -> None:
        self.assertEqual(
            contract.PYPROJECT, contract.CONTRACT_DIR.parent / "pyproject.toml"
        )
        text = contract.PYPROJECT.read_text("utf-8")
        self.assertIn('name = "listensmith"', text)
        version = tomllib.loads(text)["project"]["version"]
        self.assertEqual(contract.project_version(), version)
        self.assertNotEqual(version, contract.UNKNOWN_VERSION)

    def test_an_unreadable_manifest_reads_as_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            bad = Path(folder) / "pyproject.toml"
            bad.write_text("[project\n", encoding="utf-8", newline="\n")
            undecodable = Path(folder) / "latin1.toml"
            undecodable.write_bytes(b'[project]\nversion = "\xff"\n')
            for path in (bad, undecodable, Path(folder) / "absent.toml"):
                with self.subTest(path=path.name):
                    self.assertEqual(
                        contract.project_version(path), contract.UNKNOWN_VERSION
                    )

    def test_a_missing_or_non_text_version_reads_as_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "pyproject.toml"
            for text in ("[project]\nversion = 1\n", "[tool]\n", "project = 1\n"):
                with self.subTest(text=text):
                    path.write_text(text, encoding="utf-8", newline="\n")
                    self.assertEqual(
                        contract.project_version(path), contract.UNKNOWN_VERSION
                    )


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
