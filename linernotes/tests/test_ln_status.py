"""Tests for ln_status: the health report and the session-start lines, over fake seams."""

from __future__ import annotations

import dataclasses
import os
import sqlite3
import subprocess
import unittest
from collections.abc import Sequence
from email.message import Message
import urllib.error
from unittest import mock

import _ln_fixtures  # the tripwire, and src/ on sys.path
import _ln_host_fixtures
import ln_agents
import ln_cache
import ln_http
import ln_paths
import ln_status
import store_report
from _ln_host_fixtures import NOW_EPOCH, Kit

import store_db

#: A URL whose path carries an ANSI color escape and a zero-width space.
HOSTILE_URL = "https://e.org/a\x1b[31m\u200bb" + "/c" * 100
#: Epoch seconds far past the last year any calendar shows.
FAR = 10**30


class StatusCase(unittest.TestCase):
    def setUp(self) -> None:
        self.kit: Kit = _ln_host_fixtures.make_kit(self)
        self.paths = ln_paths.paths_for(self.kit.home)

    def install(self, *, daily: bool = False) -> None:
        albums = self.kit.home / "Albums"
        albums.mkdir(exist_ok=True)
        ln_agents.install(self.kit.host, albums=albums, daily=daily)

    def cache(self) -> sqlite3.Connection:
        conn = ln_cache.open_cache(self.paths.cache_db)
        self.addCleanup(conn.close)
        return conn

    def gather(self) -> store_report.StatusReport:
        return ln_status.gather(self.kit.host)

    def texts(self) -> list[str]:
        return [reason.text for reason in self.gather().reasons]

    def rows(self) -> dict[str, str]:
        return dict(self.gather().rows)


class NotInstalledTest(StatusCase):
    def test_no_watch_plist_is_2_and_the_session_check_says_nothing(self) -> None:
        report = self.gather()
        self.assertEqual(report.exit_code, 2)
        self.assertEqual(report.rows, (("watch agent", "not installed"),))
        self.assertEqual(ln_status.session_lines(self.kit.host), [])
        self.assertEqual(self.kit.launchd.calls, [])


class HealthyTest(StatusCase):
    def test_installed_and_loaded_with_no_cache_yet_is_0(self) -> None:
        self.install()
        report = self.gather()
        self.assertEqual(report.exit_code, 0, report.reasons)
        rows = dict(report.rows)
        self.assertEqual(rows["watch agent"], "loaded")
        self.assertEqual(rows["daily agent"], "not installed")
        self.assertEqual(rows["cache"], "none yet")
        self.assertEqual(ln_status.session_lines(self.kit.host), [])

    def test_a_review_backlog_is_counted_but_stays_0(self) -> None:
        self.install()
        conn = self.cache()
        ln_cache.put_artist(conn, key="a", name="A", state="review", now=NOW_EPOCH)
        ln_cache.put_artist(conn, key="b", name="B", state="sure", now=NOW_EPOCH)
        ln_cache.put_artist(conn, key="c", name="C", state="no_match", now=NOW_EPOCH)
        ln_cache.put_cover(conn, key="k1", state="review", now=NOW_EPOCH)
        ln_cache.put_cover(conn, key="k2", state="held", now=NOW_EPOCH)
        report = self.gather()
        self.assertEqual(report.exit_code, 0, report.reasons)
        rows = dict(report.rows)
        self.assertEqual(rows["artists"], "1 sure, 1 review, 1 no match, 0 failed")
        self.assertEqual(rows["covers"], "1 held, 1 review, 0 failed")
        self.assertEqual(
            rows["waiting for a ruling"], "1 artist, 1 cover, 0 albums, 0 songs"
        )

    def test_a_failure_not_yet_due_stays_0(self) -> None:
        self.install()
        ln_cache.mark_artist_failed(
            self.cache(), key="a", name="A", reason="invented", now=NOW_EPOCH
        )
        self.assertEqual(self.gather().exit_code, 0)

    def test_the_daily_agent_loaded_is_a_row(self) -> None:
        self.install(daily=True)
        self.assertEqual(self.rows()["daily agent"], "loaded")
        self.assertEqual(self.gather().exit_code, 0)


class AttentionTest(StatusCase):
    def test_the_watch_agent_not_loaded_is_1(self) -> None:
        self.install()
        self.kit.launchd.loaded.clear()
        report = self.gather()
        self.assertEqual(report.exit_code, 1)
        self.assertIn("the watch agent is absent, not loaded", self.texts())

    def test_a_daily_plist_whose_agent_is_not_loaded_is_1(self) -> None:
        self.install(daily=True)
        self.kit.launchd.loaded.discard(ln_agents.DAILY_LABEL)
        self.assertIn("the daily agent is absent, not loaded", self.texts())

    def test_a_failure_past_its_retry_time_is_1_naming_the_newest_reason(self) -> None:
        self.install()
        conn = self.cache()
        day = ln_cache.RETRY_FIRST_S
        then = NOW_EPOCH - 3 * day
        ln_cache.mark_artist_failed(
            conn, key="a", name="Invented Name", reason="old one", now=then
        )
        ln_cache.mark_cover_failed(
            conn,
            key="k",
            reason="musicbrainz.org/ws/2 answered HTTP 503",
            now=then + 10,
        )
        report = self.gather()
        self.assertEqual(report.exit_code, 1)
        text, folder_only = self.texts()
        self.assertIn("1 failed lookup is past its retry time", text)
        self.assertIn("musicbrainz.org/ws/2 answered HTTP 503", text)
        self.assertEqual(
            folder_only,
            "1 failed artist known only from the albums folder is past its retry time; "
            "run `bulk --retry-failed`",
        )
        self.assertNotIn("Invented Name", " ".join(self.texts()))
        self.assertEqual(self.rows()["failures past their retry time"], "2")

    def test_a_failed_watch_pass_newer_than_the_last_good_one_is_1(self) -> None:
        self.install()
        conn = self.cache()
        ln_cache.set_meta(conn, ln_cache.PASS_OK_AT, str(NOW_EPOCH - 120))
        ln_cache.set_meta(conn, ln_cache.PASS_FAILED_AT, str(NOW_EPOCH - 60))
        ln_cache.set_meta(conn, ln_cache.PASS_FAILED_REASON, "OperationalError")
        report = self.gather()
        self.assertEqual(report.exit_code, 1)
        (text,) = self.texts()
        self.assertIn("the last watch pass failed (OperationalError)", text)
        self.assertEqual(self.rows()["last watch pass"], "failed (OperationalError)")

    def test_a_failure_older_than_the_last_good_pass_is_0(self) -> None:
        self.install()
        conn = self.cache()
        ln_cache.set_meta(conn, ln_cache.PASS_FAILED_AT, str(NOW_EPOCH - 120))
        ln_cache.set_meta(conn, ln_cache.PASS_FAILED_REASON, "OperationalError")
        ln_cache.set_meta(conn, ln_cache.PASS_OK_AT, str(NOW_EPOCH - 60))
        self.assertEqual(self.gather().exit_code, 0)
        self.assertTrue(self.rows()["last watch pass"].startswith("ok at "))

    def test_an_unreadable_cache_is_1(self) -> None:
        self.install()
        self.paths.cache_db.write_bytes(b"not a database, invented")
        report = self.gather()
        self.assertEqual(report.exit_code, 1)
        self.assertIn("the cache cannot be read (DatabaseError)", self.texts())

    def test_a_refused_overrides_file_is_1_naming_the_entry_not_the_value(self) -> None:
        self.install()
        self.paths.root.mkdir(parents=True, exist_ok=True)
        self.paths.overrides_file.write_text(
            '[artist."Invented"]\nmbid = "secret-value"\n',
            encoding="utf-8",
            newline="\n",
        )
        report = self.gather()
        self.assertEqual(report.exit_code, 1)
        (text,) = self.texts()
        self.assertIn('artist "Invented"', text)
        self.assertNotIn("secret-value", text)
        self.assertEqual(self.rows()["overrides"], "refused")

    def test_an_unreadable_config_cannot_judge(self) -> None:
        self.install()
        ln_paths.config_path(self.kit.home).write_text(
            "albums = 3\n", encoding="utf-8", newline="\n"
        )
        report = self.gather()
        self.assertEqual(report.exit_code, 2)


class FolderOnlyFailureTest(StatusCase):
    """A due failed artist with no listens is retried by bulk alone, so say so."""

    def test_an_artist_with_listens_is_counted_with_the_rest(self) -> None:
        self.install()
        conn = store_db.open_store(self.paths.store_db)
        self.addCleanup(conn.close)
        conn.execute("INSERT INTO submissions(body, received_at) VALUES ('{}', 1)")
        conn.execute(
            "INSERT INTO listens(submission_id, payload_index, submission_client, play_id,"
            " piece, listened_at, artist_name, track_name, release_name, media_type, source,"
            " length_ms, heard_ms) VALUES (1, 0, 'scrobbler', ?, 1, 1, 'Heard Band', 't',"
            " 'Low Tide', 'music', 'radio', NULL, 1)",
            ("0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d",),
        )
        conn.commit()
        cache = self.cache()
        then = NOW_EPOCH - 3 * ln_cache.RETRY_FIRST_S
        ln_cache.mark_artist_failed(
            cache, key="heard band", name="Heard Band", reason="invented", now=then
        )
        ln_cache.mark_artist_failed(
            cache, key="folder band", name="Folder Band", reason="old", now=then - 9
        )
        self.assertEqual(
            self.texts(),
            [
                "1 failed lookup is past its retry time; newest: invented",
                "1 failed artist known only from the albums folder is past its retry "
                "time; run `bulk --retry-failed`",
            ],
        )

    def test_two_folder_only_artists_read_in_the_plural(self) -> None:
        self.install()
        cache = self.cache()
        then = NOW_EPOCH - 3 * ln_cache.RETRY_FIRST_S
        for key in ("a", "b"):
            ln_cache.mark_artist_failed(cache, key=key, name=key, reason="x", now=then)
        self.assertEqual(
            self.texts(),
            [
                "2 failed artists known only from the albums folder are past their "
                "retry time; run `bulk --retry-failed`"
            ],
        )

    def test_a_store_that_cannot_be_read_counts_every_failure_with_the_rest(
        self,
    ) -> None:
        self.install()
        self.paths.store_db.parent.mkdir(parents=True, exist_ok=True)
        self.paths.store_db.write_bytes(b"not a database, invented")
        then = NOW_EPOCH - 3 * ln_cache.RETRY_FIRST_S
        ln_cache.mark_artist_failed(
            self.cache(), key="a", name="A", reason="x", now=then
        )
        self.assertEqual(
            self.texts(), ["1 failed lookup is past its retry time; newest: x"]
        )

    def test_a_store_of_another_schema_counts_every_failure_with_the_rest(
        self,
    ) -> None:
        self.install()
        conn = store_db.open_store(self.paths.store_db)
        conn.execute(f"PRAGMA user_version = {store_db.SCHEMA_VERSION + 1}")
        conn.close()
        then = NOW_EPOCH - 3 * ln_cache.RETRY_FIRST_S
        ln_cache.mark_artist_failed(
            self.cache(), key="a", name="A", reason="x", now=then
        )
        self.assertEqual(
            self.texts(), ["1 failed lookup is past its retry time; newest: x"]
        )


class CappedReasonTest(StatusCase):
    """A reason quoted into status is printable ASCII, capped at QUOTED_REASON_MAX."""

    def test_a_hostile_fetch_reason_reaches_the_session_line_capped(self) -> None:
        self.install()
        try:
            ln_http.get_bytes(raising_url_error, HOSTILE_URL)
        except ln_http.FetchFailed as error:
            reason = error.reason
        ln_cache.mark_cover_failed(
            self.cache(), key="k", reason=reason, now=NOW_EPOCH - 3 * 86_400
        )
        self.assert_capped_in_session_line()

    def test_a_hostile_reason_written_by_hand_is_capped_too(self) -> None:
        self.install()
        ln_cache.mark_cover_failed(
            self.cache(), key="k", reason="\x1b[2J\u200b" + "z" * 300,
            now=NOW_EPOCH - 3 * 86_400,
        )  # fmt: skip
        quoted = self.assert_capped_in_session_line()
        self.assertEqual(len(quoted), ln_status.QUOTED_REASON_MAX)
        self.assertTrue(quoted.endswith("..."))

    def test_a_long_l4_reason_keeps_its_status_and_hint(self) -> None:
        self.install()
        mbid = _ln_fixtures.MBID_1
        url = f"https://musicbrainz.org/ws/2/artist/{mbid}?inc=url-rels&fmt=json"
        error = urllib.error.HTTPError(url, 403, "forbidden", Message(), None)
        self.addCleanup(error.close)

        def refusing(url: str, timeout: float) -> bytes:
            raise error

        try:
            ln_http.get_bytes(refusing, url)
        except ln_http.FetchFailed as failed:
            reason = failed.reason
        ln_cache.mark_cover_failed(
            self.cache(), key="k", reason=reason, now=NOW_EPOCH - 3 * 86_400
        )
        (line,) = ln_status.session_lines(self.kit.host)
        self.assertIn(f"ws/2/artist/{mbid} answered HTTP 403", line)
        self.assertIn("it may need a contact in the User-Agent", line)

    def assert_capped_in_session_line(self) -> str:
        (line,) = ln_status.session_lines(self.kit.host)
        self.assertTrue(line.isascii() and line.isprintable(), line)
        quoted = line.split("newest: ", 1)[1].split("; details: ", 1)[0]
        self.assertLessEqual(len(quoted), ln_status.QUOTED_REASON_MAX)
        return quoted


def raising_url_error(url: str, timeout: float) -> bytes:
    """A fetch that cannot reach any host."""
    raise urllib.error.URLError("invented")


class StaleWatchTest(StatusCase):
    """A loaded watch agent that has not finished a pass in a while needs attention."""

    def plist_age(self, seconds: float) -> None:
        plist = ln_agents.plist_path(self.kit.home, ln_agents.WATCH_LABEL)
        when = NOW_EPOCH - seconds
        os.utime(plist, (when, when))

    def test_a_recent_pass_is_healthy(self) -> None:
        self.install()
        self.plist_age(10 * ln_status.STALE_AFTER_S)
        ln_cache.set_meta(self.cache(), ln_cache.PASS_OK_AT, str(NOW_EPOCH - 60))
        self.assertEqual(self.gather().exit_code, 0, self.texts())

    def test_a_pass_older_than_the_window_needs_attention(self) -> None:
        self.install()
        old = NOW_EPOCH - int(ln_status.STALE_AFTER_S) - 1
        ln_cache.set_meta(self.cache(), ln_cache.PASS_OK_AT, str(old))
        self.assertEqual(self.gather().exit_code, 1)
        self.assertIn(
            "the watch agent has not finished a pass since "
            + store_report.shown_time(old, _ln_host_fixtures.NOW),
            self.texts(),
        )

    def test_no_pass_and_an_old_plist_needs_attention(self) -> None:
        self.install()
        self.plist_age(ln_status.STALE_AFTER_S + 1)
        self.assertEqual(self.gather().exit_code, 1)
        (text,) = self.texts()
        self.assertTrue(
            text.startswith("the watch agent has not finished a pass since")
        )

    def test_no_pass_and_a_new_plist_is_healthy(self) -> None:
        self.install()
        self.plist_age(ln_status.STALE_AFTER_S - 1)
        self.assertEqual(self.gather().exit_code, 0, self.texts())

    def test_an_agent_not_loaded_is_not_also_called_stale(self) -> None:
        self.install()
        self.plist_age(ln_status.STALE_AFTER_S + 1)
        self.kit.launchd.loaded.clear()
        self.assertEqual(self.texts(), ["the watch agent is absent, not loaded"])

    def test_a_plist_gone_meanwhile_adds_no_reason(self) -> None:
        found = ln_status._Found()
        ln_status.check_progress(found, self.kit.host, self.kit.home / "gone.plist")
        self.assertEqual(found.reasons, [])

    def test_the_window_is_ten_watch_intervals(self) -> None:
        self.assertEqual(
            ln_status.STALE_AFTER_S, 10 * ln_status.ln_run.WATCH_INTERVAL_S
        )


class SessionLinesTest(StatusCase):
    def test_one_line_per_reason_with_home_redacted(self) -> None:
        self.install()
        self.kit.launchd.loaded.clear()
        lines = ln_status.session_lines(self.kit.host)
        self.assertEqual(
            lines,
            [
                "listensmith linernotes: needs attention -- the watch agent is absent, "
                "not loaded; details: python listensmith.py linernotes status"
            ],
        )

    def test_a_check_that_fails_is_one_line_naming_only_the_type(self) -> None:
        self.install()
        with mock.patch.object(
            ln_status, "gather", side_effect=ValueError("/secret/x")
        ):
            lines = ln_status.session_lines(self.kit.host)
        self.assertEqual(
            lines,
            ["listensmith linernotes: session check failed -- unexpected ValueError"],
        )

    def test_the_budget_clamps_each_launchctl_call(self) -> None:
        self.install(daily=True)
        seen: list[float] = []
        real_run = self.kit.launchd.run

        def slow(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            seen.append(timeout)
            self.kit.launchd.time += store_report.SESSION_BUDGET_S
            return real_run(argv, timeout)

        launchctl = dataclasses.replace(self.kit.host.launchctl, run=slow)
        host = dataclasses.replace(self.kit.host, launchctl=launchctl)
        lines = ln_status.session_lines(host)
        # The first print spends the whole budget, so the second is never started.
        self.assertEqual(seen, [ln_status.launchd_agent.LAUNCHCTL_TIMEOUT_S])
        self.assertIn("the daily agent is unknown, not loaded", " ".join(lines))


class FormatTest(unittest.TestCase):
    def test_verdict_then_reasons_then_the_table(self) -> None:
        report = store_report.StatusReport(
            (("watch agent", "loaded"),),
            (store_report.Reason(store_report.NEEDS_ATTENTION, "invented"),),
        )
        self.assertEqual(
            ln_status.format_lines(report),
            [
                "listensmith linernotes: NEEDS ATTENTION (exit 1)",
                "- needs attention: invented",
                "",
                "| Item | State |",
                "| --- | --- |",
                "| watch agent | loaded |",
            ],
        )


class OutOfRangeTest(StatusCase):
    """A time no calendar holds reads "out of range": its raw seconds mean nothing."""

    def test_a_good_pass_no_calendar_holds(self) -> None:
        self.install()
        ln_cache.set_meta(self.cache(), ln_cache.PASS_OK_AT, str(FAR))
        lines = ln_status.format_lines(self.gather())
        self.assertIn("| last watch pass | ok at out of range |", lines)
        self.assertNotIn(str(FAR), "\n".join(lines))

    def test_a_failed_pass_no_calendar_holds(self) -> None:
        self.install()
        conn = self.cache()
        ln_cache.set_meta(conn, ln_cache.PASS_FAILED_AT, str(FAR))
        ln_cache.set_meta(conn, ln_cache.PASS_FAILED_REASON, "OperationalError")
        self.assertIn(
            "- needs attention: the last watch pass failed (OperationalError) at "
            "out of range; the watch log has the detail",
            ln_status.format_lines(self.gather()),
        )

    def test_a_stale_pass_no_calendar_holds(self) -> None:
        self.install()
        ln_cache.set_meta(self.cache(), ln_cache.PASS_OK_AT, str(-FAR))
        self.assertIn(
            "- needs attention: the watch agent has not finished a pass since "
            "out of range",
            ln_status.format_lines(self.gather()),
        )


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
