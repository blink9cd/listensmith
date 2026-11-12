"""Grouped suite: every sample validates or fails for its named reason.

The invalid tables live in the shared fixtures, because the finding-text suite reads them too.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from _fixtures import (
    EXPECTED_INVALID,
    EXPECTED_INVALID_BASELINE,
    INVALID,
    VALID,
    validate_sample,
)  # noqa: E402 - beside this module, via the loader's top_level_dir


class SampleTests(unittest.TestCase):
    """Every valid sample validates; every invalid one fails for its named reason."""

    def test_valid_samples_validate(self) -> None:
        paths = sorted(VALID.glob("*.json"))
        self.assertTrue(paths, "valid/ holds no samples, so nothing was checked")
        for path in paths:
            with self.subTest(sample=path.name):
                self.assertEqual(validate_sample(path), [])

    def test_invalid_samples_fail_at_their_named_path(self) -> None:
        expected = {**EXPECTED_INVALID, **EXPECTED_INVALID_BASELINE}
        for name, (expected_path, expected_text) in expected.items():
            with self.subTest(sample=name):
                findings = validate_sample(INVALID / name)
                self.assertTrue(
                    any(
                        f.path == expected_path and expected_text in f.message
                        for f in findings
                    ),
                    findings,
                )

    def test_every_invalid_sample_is_named_in_the_table(self) -> None:
        on_disk = {p.name for p in INVALID.glob("*.json")}
        self.assertTrue(on_disk, "invalid/ holds no samples, so nothing was checked")
        self.assertEqual(
            on_disk, set(EXPECTED_INVALID) | set(EXPECTED_INVALID_BASELINE)
        )

    def test_each_invalid_sample_fails_for_one_reason(self) -> None:
        # A failed branch must not add an unevaluatedProperties echo beside the real one.
        expected = {**EXPECTED_INVALID, **EXPECTED_INVALID_BASELINE}
        for name, (expected_path, _) in expected.items():
            with self.subTest(sample=name):
                found = validate_sample(INVALID / name)
                self.assertEqual([f.path for f in found], [expected_path])
