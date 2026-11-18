"""Tests that ln_status prints through the store's report frame: a piece patched there shows here."""

from __future__ import annotations

import sqlite3
import unittest
from unittest import mock

import _ln_fixtures  # noqa: F401 - the tripwire, and src/ on sys.path
import _ln_host_fixtures
import ln_agents
import ln_cache
import ln_paths
import ln_read
import ln_status
import ln_store_read
import store_report
from _ln_host_fixtures import NOW_EPOCH, Kit


class FrameCase(unittest.TestCase):
    """An installed linernotes on a fake host."""

    def setUp(self) -> None:
        self.kit: Kit = _ln_host_fixtures.make_kit(self)
        albums = self.kit.home / "Albums"
        albums.mkdir()
        ln_agents.install(self.kit.host, albums=albums, daily=False)

    def cache(self) -> sqlite3.Connection:
        conn = ln_cache.open_cache(ln_paths.paths_for(self.kit.home).cache_db)
        self.addCleanup(conn.close)
        return conn


class FrameTest(FrameCase):
    """The report read through `store_report`."""

    def test_the_lines_are_the_shared_frame_s(self) -> None:
        report = ln_status.gather(self.kit.host)
        with mock.patch.object(
            store_report, "format_lines", return_value=["invented"]
        ) as shared:
            self.assertEqual(ln_status.format_lines(report), ["invented"])
        self.assertEqual(shared.call_args.args[0], "listensmith linernotes")

    def test_the_session_lines_are_the_shared_frame_s(self) -> None:
        with mock.patch.object(
            store_report, "session_lines", return_value=["invented"]
        ):
            self.assertEqual(ln_status.session_lines(self.kit.host), ["invented"])

    def test_the_home_is_written_as_the_shared_token(self) -> None:
        conn = self.cache()
        then = NOW_EPOCH - 3 * ln_cache.RETRY_FIRST_S
        ln_cache.mark_cover_failed(conn, key="k", reason=f"{self.kit.home}/x", now=then)
        with mock.patch.object(store_report, "HOME_TOKEN", "~"):
            (line,) = ln_status.session_lines(self.kit.host)
        self.assertIn("newest: ~/x;", line)

    def test_the_home_is_written_as_its_token_before_the_reason_is_cut(self) -> None:
        # A home longer than the cut: cutting first would leave a partial home path that
        # no later redaction can match, so part of the real path would be printed.
        conn = self.cache()
        then = NOW_EPOCH - 3 * ln_cache.RETRY_FIRST_S
        ln_cache.mark_cover_failed(conn, key="k", reason=f"{self.kit.home}/x", now=then)
        cut = len(str(self.kit.home)) // 2
        with (
            mock.patch.object(store_report, "HOME_TOKEN", "~"),
            mock.patch.object(ln_status, "QUOTED_REASON_MAX", cut),
        ):
            (line,) = ln_status.session_lines(self.kit.host)
        self.assertIn("newest: ~/x;", line)
        self.assertNotIn(str(self.kit.home)[:cut], line)

    def test_the_budget_is_the_shared_one(self) -> None:
        real = store_report.budgeted
        with mock.patch.object(store_report, "budgeted", side_effect=real) as shared:
            ln_status.gather(self.kit.host)
        shared.assert_called_once()

    def test_a_time_is_shown_by_the_shared_frame(self) -> None:
        ln_cache.set_meta(self.cache(), ln_cache.PASS_OK_AT, str(NOW_EPOCH - 60))
        with mock.patch.object(
            store_report, "local_time_text", return_value="invented"
        ):
            rows = dict(ln_status.gather(self.kit.host).rows)
        self.assertEqual(rows["last watch pass"], "ok at invented")

    def test_the_report_and_its_gathering_are_the_shared_kinds(self) -> None:
        self.assertIsInstance(
            ln_status.gather(self.kit.host), store_report.StatusReport
        )
        self.assertTrue(issubclass(ln_status._Found, store_report.Found))


class ReadBudgetTest(FrameCase):
    """Both read-only opens, the cache's and the store's, wait no longer than the budget."""

    def test_the_cache_is_opened_by_the_one_opener_within_the_budget(self) -> None:
        self.cache()
        real = ln_store_read.open_readonly
        with mock.patch.object(ln_store_read, "open_readonly", side_effect=real) as one:
            ln_status.gather(self.kit.host, budget_s=1.0)
        cache_db = ln_paths.paths_for(self.kit.home).cache_db
        one.assert_called_once_with(cache_db, timeout=1.0)

    def test_the_cache_wait_is_every_cache_read_s(self) -> None:
        self.cache()
        self.assertFalse(hasattr(ln_status, "CACHE_TIMEOUT_S"))
        real = ln_store_read.open_readonly
        with (
            mock.patch.object(ln_read, "READ_TIMEOUT_S", 0.75),
            mock.patch.object(ln_store_read, "open_readonly", side_effect=real) as one,
        ):
            ln_status.gather(self.kit.host)
        cache_db = ln_paths.paths_for(self.kit.home).cache_db
        one.assert_called_once_with(cache_db, timeout=0.75)

    def test_the_store_read_waits_no_longer_than_the_budget(self) -> None:
        then = NOW_EPOCH - 3 * ln_cache.RETRY_FIRST_S
        ln_cache.mark_artist_failed(
            self.cache(), key="a", name="A", reason="x", now=then
        )
        cases = ((None, ln_store_read.STORE_TIMEOUT_S), (1.0, 1.0), (0.0, 0.0))
        for budget_s, wait in cases:
            with (
                self.subTest(budget_s=budget_s),
                mock.patch.object(ln_store_read, "albums_for", return_value={}) as read,
            ):
                ln_status.gather(self.kit.host, budget_s=budget_s)
            self.assertEqual(read.call_args.kwargs["timeout"], wait)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
