"""Tests for rl_clients and live `clients_seen` tracking via `/now` and `playing_now`."""

from __future__ import annotations

import unittest
from datetime import datetime, timezone

import _rl_fixtures
import _rl_server_fixtures as fx
import rl_clients
import store_report


class SanitizeHeaderTest(unittest.TestCase):
    """`sanitize_header` accepts bounded ASCII identifiers and rejects all others."""

    def test_valid_values_are_trimmed_and_accepted(self) -> None:
        self.assertEqual(
            rl_clients.sanitize_header("  listensmith-ytm_chrome-1  "),
            "listensmith-ytm_chrome-1",
        )
        max_len = "a" * rl_clients.MAX_CLIENT_LENGTH
        self.assertEqual(rl_clients.sanitize_header(max_len), max_len)

    def test_missing_empty_overlong_or_bad_chars_are_rejected(self) -> None:
        for raw in (
            None,
            "",
            "   ",
            "a" * (rl_clients.MAX_CLIENT_LENGTH + 1),
            "bad space",
            "bad/slash",
            "bad.dot",
            "non-ascii-\u00e9",
        ):
            with self.subTest(raw=raw):
                self.assertIsNone(rl_clients.sanitize_header(raw))


class FormatClientsSeenTest(unittest.TestCase):
    """`format_clients_seen` orders newest first, handles empty and invalid inputs."""

    def setUp(self) -> None:
        self.now = datetime(2026, 11, 9, 12, 0, tzinfo=timezone.utc)

    def test_non_dict_returns_none(self) -> None:
        invalid: tuple[object, ...] = (None, [], "none", 42)
        for raw in invalid:
            with self.subTest(raw=raw):
                self.assertIsNone(rl_clients.format_clients_seen(raw, self.now))

    def test_empty_or_all_invalid_entries_returns_none_yet(self) -> None:
        self.assertEqual(rl_clients.format_clients_seen({}, self.now), "none yet")
        self.assertEqual(
            rl_clients.format_clients_seen(
                {"": 1793000000, "flag": True, "bad": "123"}, self.now
            ),
            "none yet",
        )

    def test_entries_are_sorted_by_timestamp_desc_then_name_asc(self) -> None:
        t_new = 1793000200
        t_old = 1793000100
        formatted = rl_clients.format_clients_seen(
            {"client-b": t_old, "client-a": t_old, "client-c": t_new},
            self.now,
        )
        s_new = store_report.shown_time(t_new, self.now)
        s_old = store_report.shown_time(t_old, self.now)
        self.assertEqual(
            formatted,
            f"client-c ({s_new}), client-a ({s_old}), client-b ({s_old})",
        )


class LiveNowClientsTest(fx.ServerCase):
    """`/now` exposes `clients_seen` updated by `playing_now` POSTs and client header."""

    def test_now_starts_empty_then_records_header_and_playing_now(self) -> None:
        initial = self.read("/now")
        self.assertEqual(initial.status, 200)
        self.assertEqual(initial.json()["clients_seen"], {})

        # Invalid header is ignored.
        self.as_peer(fx.HOME_PEER)
        ignored = self.call(
            "GET",
            "/now",
            host=f"{fx.LOCAL}:{self.port}",
            headers={rl_clients.CLIENT_HEADER: "invalid header!"},
        )
        self.assertEqual(ignored.status, 200)
        self.assertEqual(ignored.json()["clients_seen"], {})

        # Valid X-Listensmith-Client header registers the client at the relay clock.
        self.as_peer(fx.HOME_PEER)
        probed = self.call(
            "GET",
            "/now",
            host=f"{fx.LOCAL}:{self.port}",
            headers={rl_clients.CLIENT_HEADER: "listensmith-ytm-chrome"},
        )
        self.assertEqual(probed.status, 200)
        expected_ts = int(_rl_fixtures.CLOCK_START)
        self.assertEqual(
            probed.json()["clients_seen"],
            {"listensmith-ytm-chrome": expected_ts},
        )

        # Submitting a playing_now record registers its submission_client too.
        self.clock.advance(10.0)
        audio = self.track()
        self.assertEqual(self.submit(self.body(audio)).status, 200)
        after_post = self.read("/now")
        self.assertEqual(after_post.status, 200)
        self.assertEqual(
            after_post.json()["clients_seen"],
            {
                "listensmith-ytm-chrome": expected_ts,
                "scrobbler": expected_ts + 10,
            },
        )


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
