"""Dispatcher integration test for the Podcasts adapter CLI.

Entry point assumptions: loaded via ``test_podcasts_adapter.py`` or ``unittest``.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

_ADAPTER_DIR = Path(__file__).resolve().parents[1]
_LISTENSMITH_DIR = _ADAPTER_DIR.parent
sys.path.insert(0, str(_ADAPTER_DIR))

import podcasts_adapter  # noqa: E402, F401 - bootstraps bounded_run on sys.path
import bounded_run  # noqa: E402 - available after importing podcasts_adapter


class DispatcherIntegrationTest(unittest.TestCase):
    """``listensmith.py podcasts --help`` routes cleanly through the dispatcher."""

    def test_dispatcher_routes_podcasts_help(self) -> None:
        cmd = [
            sys.executable,
            "-I",
            str(_LISTENSMITH_DIR / "listensmith.py"),
            "podcasts",
            "--help",
        ]
        with tempfile.TemporaryDirectory() as home:
            done = bounded_run.run_bounded(
                cmd,
                timeout=60,
                env={**os.environ, "HOME": home, "PYTHONDONTWRITEBYTECODE": "1"},
            )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("usage: python listensmith.py podcasts", done.stdout)
        for sub in ("build", "install", "uninstall", "status"):
            self.assertIn(sub, done.stdout)


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
