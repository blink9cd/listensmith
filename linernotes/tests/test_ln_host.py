"""Tests for ln_host: the pure helpers beside the real host seam."""

from __future__ import annotations

import unittest

import _ln_fixtures  # noqa: F401 - the tripwire, and src/ on sys.path
import _ln_host_fixtures
import ln_host
import ln_http


class HostHelpersTest(unittest.TestCase):
    def test_local_now_carries_its_offset(self) -> None:
        self.assertIsNotNone(ln_host.local_now().utcoffset())

    def test_untranslated_forces_the_c_locale_and_keeps_the_rest(self) -> None:
        env = ln_host.untranslated({"LANG": "fr_FR.UTF-8", "PATH": "/usr/bin"})
        self.assertEqual(
            env, {"LANG": "fr_FR.UTF-8", "PATH": "/usr/bin", "LC_ALL": "C"}
        )

    def test_epoch_reads_the_hosts_clock(self) -> None:
        kit = _ln_host_fixtures.make_kit(self)
        self.assertEqual(ln_host.epoch(kit.host), _ln_host_fixtures.NOW_EPOCH)

    def test_the_pyproject_is_the_projects(self) -> None:
        self.assertEqual(ln_http.PYPROJECT.name, "pyproject.toml")
        self.assertTrue(ln_http.PYPROJECT.is_file())
        self.assertIn('name = "listensmith"', ln_http.PYPROJECT.read_text("utf-8"))


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
