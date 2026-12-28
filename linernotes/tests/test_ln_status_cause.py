"""Tests for what names each linernotes failure to the Monitor, whose Acknowledge compares it.

A new failure changes a reason's cause, and the same one never does by itself, as when the
next watch pass fails alike. What names failed lookups is `test_ln_status_lookups`'s.
"""

from __future__ import annotations

import json
import sqlite3
import unittest
from typing import cast
from unittest import mock

import _ln_fixtures  # noqa: F401 - the tripwire, and src/ on sys.path
import _ln_host_fixtures
import ln_agents
import ln_cache
import ln_paths
import ln_status
import ln_store_read
import store_report
from _ln_host_fixtures import NOW_EPOCH, Kit, later

#: Long enough ago that every failure's retry time has passed.
LONG_AGO = NOW_EPOCH - 90 * 24 * 3600


class CauseTest(unittest.TestCase):
    def setUp(self) -> None:
        self.kit: Kit = _ln_host_fixtures.make_kit(self)
        self.paths = ln_paths.paths_for(self.kit.home)
        albums = self.kit.home / "Albums"
        albums.mkdir()
        ln_agents.install(self.kit.host, albums=albums, daily=False)
        self.cache: sqlite3.Connection = ln_cache.open_cache(self.paths.cache_db)
        self.addCleanup(self.cache.close)

    def causes(self) -> dict[str, str]:
        """Each reason's text in the JSON the Monitor reads, with its cause."""
        report = ln_status.gather(self.kit.host)
        made = json.loads(
            json.dumps(store_report.report_json(report, tool="linernotes"))
        )
        return {reason["text"]: reason["cause"] for reason in made["reasons"]}

    def fail_artist(self, key: str, at: int) -> None:
        ln_cache.mark_artist_failed(
            self.cache, key=key, name=key.title(), reason="no answer", now=at
        )

    def fail_cover(self, key: str, at: int) -> None:
        ln_cache.mark_cover_failed(
            self.cache, key=key, reason="no answer", now=at, artist="Mara Vell"
        )

    def reasons(self) -> list[dict[str, object]]:
        """Every reason in the JSON the Monitor reads."""
        report = ln_status.gather(self.kit.host)
        made = store_report.report_json(report, tool="linernotes")
        return cast("list[dict[str, object]]", made["reasons"])

    def test_a_store_too_busy_to_say_whose_the_failures_are_is_only_late(self) -> None:
        self.fail_artist("low tide", LONG_AGO)
        busy = sqlite3.OperationalError("database is locked")
        busy.sqlite_errorcode = sqlite3.SQLITE_BUSY
        with mock.patch.object(ln_store_read, "albums_for", side_effect=busy) as asked:
            [late] = self.reasons()
            self.assertIs(late["timed_out"], True)
            self.assertIn("1 failed lookup", str(late["text"]))
            self.assertEqual(ln_status.gather(self.kit.host).exit_code, 75)
            asked.reset_mock()
            # With no artist among them there is nothing to ask the store.
            self.cache.execute("DELETE FROM artists")
            self.fail_cover("glass harbor", LONG_AGO)
            [real] = self.reasons()
        asked.assert_not_called()
        self.assertNotIn("timed_out", real)

    def test_a_check_that_could_not_be_made_says_the_answer_is_partial(self) -> None:
        self.fail_artist("low tide", LONG_AGO)
        self.assertNotIn("partial", self.reasons()[0])
        self.paths.store_db.parent.mkdir(parents=True, exist_ok=True)
        self.paths.store_db.write_bytes(b"not a database, invented")
        self.assertIs(self.reasons()[0]["partial"], True)
        with mock.patch.object(
            ln_status, "check_counts", side_effect=sqlite3.DatabaseError("x")
        ):
            [unread] = self.reasons()
        self.assertIn("the cache cannot be read", str(unread["text"]))
        self.assertIs(unread["partial"], True)

    def test_the_json_never_sends_the_reader_to_a_terminal(self) -> None:
        self.fail_artist("low tide", LONG_AGO)
        [reason] = self.reasons()
        self.assertIn("Claude can retry", str(reason["text"]))
        self.assertNotIn("`", str(reason["text"]))
        self.assertIn("`bulk", ln_status.gather(self.kit.host).reasons[0].text)

    def fail_pass(self, at: int, reason: str = "StoreError") -> None:
        ln_cache.set_meta(self.cache, ln_cache.PASS_FAILED_AT, str(at))
        ln_cache.set_meta(self.cache, ln_cache.PASS_FAILED_REASON, reason)

    def test_a_pass_failing_every_minute_is_one_failure_until_one_succeeds(
        self,
    ) -> None:
        self.fail_pass(NOW_EPOCH - 120)
        first = self.causes()
        self.fail_pass(NOW_EPOCH - 60)
        again = self.causes()
        self.assertNotEqual(first.keys(), again.keys())
        self.assertEqual([*first.values()], [*again.values()])
        self.fail_pass(NOW_EPOCH - 60, "CacheError")
        self.assertNotEqual([*again.values()], [*self.causes().values()])
        ln_cache.set_meta(self.cache, ln_cache.PASS_OK_AT, str(NOW_EPOCH - 90))
        self.fail_pass(NOW_EPOCH - 30)
        self.assertNotEqual([*again.values()], [*self.causes().values()])

    def test_a_failing_pass_is_the_same_failure_once_it_is_also_overdue(self) -> None:
        ln_cache.set_meta(self.cache, ln_cache.PASS_OK_AT, str(NOW_EPOCH - 300))
        self.fail_pass(NOW_EPOCH - 20)
        [failing] = self.causes().values()
        self.kit.host = later(self.kit, ln_status.STALE_AFTER_S)
        both = self.causes()
        self.assertEqual(len(both), 2)
        self.assertEqual(set(both.values()), {failing})

    def test_an_overdue_pass_is_named_by_the_epoch_second(self) -> None:
        since = NOW_EPOCH - int(ln_status.STALE_AFTER_S) - 60
        ln_cache.set_meta(self.cache, ln_cache.PASS_OK_AT, str(since))
        [(text, cause)] = self.causes().items()
        self.assertIn("has not finished a pass", text)
        self.assertEqual(cause, f"no watch pass since {since}")

    def test_a_reason_with_no_cause_of_its_own_sends_none(self) -> None:
        plain = store_report.StatusReport(
            (), (store_report.Reason(store_report.NEEDS_ATTENTION, "x"),)
        )
        made = store_report.report_json(plain, tool="store")
        self.assertEqual(
            made["reasons"], [{"kind": store_report.NEEDS_ATTENTION, "text": "x"}]
        )


if __name__ == "__main__":
    unittest.main()
