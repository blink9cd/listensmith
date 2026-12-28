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

    def test_cover_guarded_fetcher_routes_cover_hosts_separately(self) -> None:
        general_calls: list[str] = []
        cover_calls: list[str] = []

        def general(url: str, _timeout: float) -> bytes:
            general_calls.append(url)
            return b"general"

        def cover(url: str, _timeout: float) -> bytes:
            cover_calls.append(url)
            return b"cover"

        routed = ln_host.cover_guarded_fetcher(general, cover)
        self.assertEqual(routed("https://i.scdn.co/image/abc", 1.0), b"cover")
        self.assertEqual(
            routed("https://is1-ssl.mzstatic.com/image/thumb/a.jpg", 1.0), b"cover"
        )
        self.assertEqual(routed("https://lh3.googleusercontent.com/abc", 1.0), b"cover")
        self.assertEqual(routed("https://i.ytimg.com/vi/abc/hq.jpg", 1.0), b"cover")
        self.assertEqual(routed("https://musicbrainz.org/ws/2/artist", 1.0), b"general")
        self.assertEqual(
            routed("https://itunes.apple.com/lookup?id=1", 1.0), b"general"
        )
        self.assertEqual(len(cover_calls), 4)
        self.assertEqual(len(general_calls), 2)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
