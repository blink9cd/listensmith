"""Icon asset and dispatcher integration tests for the Spotify adapter CLI.

Entry point assumptions: loaded via ``test_spotify_adapter.py`` or ``unittest``.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

_ADAPTER_DIR = Path(__file__).resolve().parents[1]
_LISTENSMITH_DIR = _ADAPTER_DIR.parent
sys.path.insert(0, str(_ADAPTER_DIR))

import spotify_adapter  # noqa: E402, F401 - bootstraps bounded_run on sys.path
import bounded_run  # noqa: E402 - available after importing spotify_adapter


class IconAssetsTest(unittest.TestCase):
    """The committed SVG drawings exist and parse as valid SVG XML."""

    def test_committed_svg_icons_exist_and_parse(self) -> None:
        icon_dir = _ADAPTER_DIR / "icon"
        for filename in ("app-icon.svg", "app-icon-small.svg"):
            svg_path = icon_dir / filename
            with self.subTest(svg=filename):
                self.assertTrue(svg_path.is_file(), f"missing {svg_path}")
                root = ET.fromstring(svg_path.read_text(encoding="utf-8"))
                self.assertTrue(root.tag.endswith("svg"))


class DispatcherIntegrationTest(unittest.TestCase):
    """``listensmith.py spotify --help`` routes cleanly through the dispatcher."""

    def test_dispatcher_routes_spotify_help(self) -> None:
        cmd = [
            sys.executable,
            "-I",
            str(_LISTENSMITH_DIR / "listensmith.py"),
            "spotify",
            "--help",
        ]
        with tempfile.TemporaryDirectory() as home:
            done = bounded_run.run_bounded(
                cmd,
                timeout=60,
                env={**os.environ, "HOME": home, "PYTHONDONTWRITEBYTECODE": "1"},
            )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("usage: python listensmith.py spotify", done.stdout)
        for sub in ("build", "install", "uninstall", "status"):
            self.assertIn(sub, done.stdout)


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
