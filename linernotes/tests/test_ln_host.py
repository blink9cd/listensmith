"""Tests for ln_host: the pure helpers beside the real host seam."""

from __future__ import annotations

import unittest

import _ln_fixtures  # noqa: F401 - the tripwire, and src/ on sys.path
import _ln_host_fixtures
import contract
import ln_host
import ln_http


class HostHelpersTest(unittest.TestCase):
    def test_local_now_carries_its_offset(self) -> None:
        self.assertIsNotNone(ln_host.local_now().utcoffset())

    def test_epoch_reads_the_hosts_clock(self) -> None:
        kit = _ln_host_fixtures.make_kit(self)
        self.assertEqual(ln_host.epoch(kit.host), _ln_host_fixtures.NOW_EPOCH)

    def test_the_user_agent_carries_the_projects_version(self) -> None:
        version = contract.project_version()
        self.assertNotEqual(version, contract.UNKNOWN_VERSION)
        self.assertEqual(ln_http.user_agent(), f"listensmith-linernotes/{version}")


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
