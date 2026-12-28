"""Tests for what names failed lookups to the Monitor, whose Acknowledge compares it.

Each failed lookup is a cause of its own, due or not, so one coming due, one settled beside
it, or a retry that fails alike brings no acknowledged row back, and a new one always does.
`SCENARIO` is that story as the real writer tells it, and the Monitor's own tests read it.
"""

from __future__ import annotations

import json
import sqlite3
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Final, cast
from unittest import mock

import _ln_fixtures  # noqa: F401 - the tripwire, and src/ on sys.path
import _ln_host_fixtures
import ln_agents
import ln_cache
import ln_failed
import ln_paths
import ln_status
import ln_store_read
import store_report
from _ln_host_fixtures import NOW_EPOCH, Kit, later

DAY: Final = ln_cache.RETRY_FIRST_S
#: The writer's answers, in order, as the Monitor's `LookupAnswersTests` gives them to its
#: controller. When this suite says the file is stale, put its "actual" answers there.
SCENARIO: Final = (
    Path(__file__).resolve().parents[2]
    / "monitor"
    / "app"
    / "Tests"
    / "Fixtures"
    / "linernotes-lookups.json"
)
NO_ANSWER: Final = "musicbrainz.org/ws/2 answered HTTP 503"


class LookupCase(unittest.TestCase):
    """An installed linernotes whose lookups fail, read as the Monitor reads it."""

    def setUp(self) -> None:
        self.kit: Kit = _ln_host_fixtures.make_kit(self)
        self.paths = ln_paths.paths_for(self.kit.home)
        albums = self.kit.home / "Albums"
        albums.mkdir()
        ln_agents.install(self.kit.host, albums=albums, daily=False)
        self.cache: sqlite3.Connection = ln_cache.open_cache(self.paths.cache_db)
        self.addCleanup(self.cache.close)

    def told(self, at: int = NOW_EPOCH) -> dict[str, object]:
        """The JSON the Monitor reads at `at`, with a good watch pass just before."""
        ln_cache.set_meta(self.cache, ln_cache.PASS_OK_AT, str(at))
        report = ln_status.gather(later(self.kit, at - NOW_EPOCH))
        made = store_report.report_json(report, tool="linernotes")
        return cast("dict[str, object]", json.loads(json.dumps(made)))

    def causes(self, at: int = NOW_EPOCH) -> list[list[str]]:
        """Each reason's causes."""
        reasons = cast("list[dict[str, list[str]]]", self.told(at)["reasons"])
        return [reason["causes"] for reason in reasons]

    def fail_artist(self, key: str, at: int, reason: str = NO_ANSWER) -> None:
        ln_cache.mark_artist_failed(
            self.cache, key=key, name=key.title(), reason=reason, now=at
        )

    def fail_cover(self, key: str, at: int, reason: str = NO_ANSWER) -> None:
        ln_cache.mark_cover_failed(
            self.cache, key=key, reason=reason, now=at, artist="Mara Vell"
        )

    def settle(self, key: str) -> None:
        ln_cache.put_artist(
            self.cache, key=key, name=key.title(), state="sure", now=NOW_EPOCH
        )


class CauseTests(LookupCase):
    def test_a_group_is_named_by_every_failed_lookup_in_it_due_or_not(self) -> None:
        for fail in (self.fail_artist, self.fail_cover):
            with self.subTest(fail.__name__):
                self.cache.execute("DELETE FROM artists")
                self.cache.execute("DELETE FROM covers")
                self.cache.commit()
                fail("low tide", NOW_EPOCH - DAY)
                fail("glass harbor", NOW_EPOCH - DAY + 60)
                [first] = self.causes()
                self.assertEqual(len(set(first)), 2)
                self.assertEqual(self.causes(NOW_EPOCH + 60), [first])
                fail("north pier", NOW_EPOCH)
                [more] = self.causes()
                self.assertEqual(len(more), 3)
                self.assertLess(set(first), set(more))

    def test_a_cause_names_its_kind_and_never_the_artist(self) -> None:
        self.fail_artist("low tide", NOW_EPOCH - DAY)
        self.fail_cover("low tide", NOW_EPOCH - DAY)
        said = json.dumps(self.told()).lower()
        self.assertNotIn("low tide", said)
        self.assertNotIn("mara vell", said)
        [[cover], [artist]] = self.causes()
        self.assertRegex(cover, r"^cover [0-9a-f]{16} [0-9a-f]{8}$")
        self.assertRegex(artist, r"^artist [0-9a-f]{16} [0-9a-f]{8}$")

    def test_the_same_failure_again_is_the_same_cause_and_another_is_not(self) -> None:
        self.fail_artist("low tide", NOW_EPOCH - 9 * DAY)
        [first] = self.causes()
        self.fail_artist("low tide", NOW_EPOCH - 8 * DAY)
        self.assertEqual(self.causes(), [first])
        self.fail_artist("low tide", NOW_EPOCH - 7 * DAY, "URLError")
        self.assertNotEqual(self.causes(), [first])

    def test_failures_waiting_for_their_retry_are_told_but_need_nothing(self) -> None:
        self.fail_artist("low tide", NOW_EPOCH - DAY)
        self.fail_cover("glass harbor", NOW_EPOCH - DAY)
        [cover, artist] = self.causes()
        self.assertNotIn("standing", self.told())
        self.fail_cover("glass harbor", NOW_EPOCH)
        one = self.told()
        self.assertEqual([one["exit_code"], one["standing"]], [1, cover])
        self.fail_artist("low tide", NOW_EPOCH)
        none = self.told()
        self.assertEqual([none["exit_code"], none["reasons"]], [0, []])
        self.assertCountEqual(cast("list[str]", none["standing"]), cover + artist)

    def test_past_the_cap_the_newest_are_named_and_the_rest_together(self) -> None:
        for number in range(6):
            self.fail_artist(f"act {number}", NOW_EPOCH - DAY - number)
        [every] = self.causes()
        with mock.patch.object(ln_failed, "MAX_CAUSES", 4):
            [capped] = self.causes()
            self.assertEqual(len(capped), 4)
            self.assertEqual(capped[:3], every[:3])
            self.assertRegex(capped[3], r"^3 older [0-9a-f]{16}$")
            # One hidden among the older ones still changes what is told.
            self.fail_artist("act 5", NOW_EPOCH - DAY - 5, "URLError")
            [changed] = self.causes()
        self.assertEqual(changed[:3], capped[:3])
        self.assertNotEqual(changed[3], capped[3])

    def test_a_busy_store_leaves_artists_not_due_unsorted_and_told(self) -> None:
        self.fail_artist("low tide", NOW_EPOCH)
        self.fail_cover("glass harbor", NOW_EPOCH - DAY)
        busy = sqlite3.OperationalError("database is locked")
        busy.sqlite_errorcode = sqlite3.SQLITE_BUSY
        whole = self.told()
        with mock.patch.object(ln_store_read, "albums_for", side_effect=busy):
            self.assertEqual(self.told(), whole)
        self.assertEqual(whole["exit_code"], 1)


class ScenarioTests(LookupCase):
    """The answers the Monitor's controller is tested with are the writer's own."""

    def answers(self) -> dict[str, dict[str, object]]:
        """Each step's answer, without the rows, which hold this test's folder."""
        start, hour, made = NOW_EPOCH - DAY, 3600, {}

        def step(name: str, at: int, change: Callable[[], None]) -> None:
            change()
            made[name] = {**self.told(at), "rows": []}

        def fail(at: int, *keys: str, reason: str = NO_ANSWER) -> None:
            for place, key in enumerate(keys):
                self.fail_artist(key, at + place * hour, reason)

        trio = ("low tide", "glass harbor", "north pier")
        step("first due", start + DAY, lambda: fail(start, *trio))
        step("second due", start + DAY + hour, lambda: None)
        step("newest settled", start + DAY + hour, lambda: self.settle("north pier"))
        retried = start + 2 * DAY
        step("retried", retried + 2 * hour, lambda: fail(retried, *trio[:2]))
        due = retried + 2 * DAY + 2 * hour
        step("due again", due, lambda: None)
        step("another fails", due, lambda: fail(due, "paper moon"))
        step("one settled", due, lambda: self.settle("low tide"))
        step("it fails anew", due, lambda: fail(due, "low tide"))
        step("other reason", due, lambda: fail(due, "low tide", reason="URLError"))
        return made

    def test_the_monitor_is_tested_with_what_linernotes_writes(self) -> None:
        self.maxDiff = None
        actual = json.dumps(self.answers(), indent=1, sort_keys=True) + "\n"
        self.assertEqual(SCENARIO.read_text(encoding="utf-8"), actual)


if __name__ == "__main__":
    unittest.main()
