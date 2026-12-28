"""Tests for the recap hand-verification sample generator."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import make_sample


class MakeSampleTest(unittest.TestCase):
    def test_generates_text_json_and_html_recaps(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "out"
            self.assertEqual(make_sample.main(["--out-dir", str(out_dir)]), 0)
            self.assertTrue((out_dir / "recap.md").is_file())
            self.assertTrue((out_dir / "recap.html").is_file())
            data = json.loads((out_dir / "recap.json").read_text(encoding="utf-8"))
            self.assertEqual(data["total_listens"], 3)
            self.assertEqual(data["top_artists"][0]["artist"], "The Paper Lanterns")


if __name__ == "__main__":  # pragma: no cover - direct unittest entry point
    unittest.main()
