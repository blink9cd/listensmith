"""Grouped suite: contract_files() names exactly what the scrobbler's copy holds."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import contract  # noqa: E402 - import follows the sys.path bootstrap above
from _fixtures import INVALID, VALID  # noqa: E402 - beside this module, via the loader's top_level_dir


class ContractFilesTests(unittest.TestCase):
    """contract_files() names exactly what the scrobbler's copy must hold."""

    def test_lists_schemas_defaults_and_samples_only(self) -> None:
        files = contract.contract_files()
        self.assertEqual(list(files), sorted(files))
        self.assertIn("defaults.json", files)
        self.assertIn("schemas/listen.schema.json", files)
        self.assertIn("samples/valid/single-local-file.json", files)
        self.assertNotIn("samples/README.md", files)
        self.assertNotIn("contract.py", files)
        for name in files:
            self.assertTrue((contract.CONTRACT_DIR / name).is_file(), name)

    def test_lists_every_sample(self) -> None:
        files = set(contract.contract_files())
        for folder in (VALID, INVALID):
            for path in folder.glob("*.json"):
                self.assertIn(path.relative_to(contract.CONTRACT_DIR).as_posix(), files)
