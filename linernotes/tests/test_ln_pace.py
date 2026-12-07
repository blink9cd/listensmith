"""Tests for MusicBrainz's one shared pacing clock: `ln_http.paced` over a `LastSent` record.

Two `paced` fetchers built on one record stand in for two processes (the relay and the
watch agent) taking the run lock in turn: the second must wait out the first's interval.
`PaceFile` is the file-backed record, written under a temp home, never the real one.
"""

from __future__ import annotations

import os
import stat
import sys
import threading
import unittest
from pathlib import Path

import _ln_fixtures
import ln_http
import ln_paths
import store_config

MB_A = "https://musicbrainz.org/ws/2/artist?query=a"
MB_B = "https://musicbrainz.org/ws/2/artist?query=b"
WIKI = "https://en.wikipedia.org/w/api.php"
INTERVAL = ln_http.MUSICBRAINZ_INTERVAL_S
#: How long a read of a FIFO may take before the test calls it blocked.
READ_DEADLINE_S = 5.0


class LostRecord(_ln_fixtures.MemoryRecord):
    """A record whose writes never land, as when the pace file cannot be written."""

    def write(self, text: str) -> None:
        self.writes.append(text)


class Clock:
    """A wall clock a test moves by hand; `sleep` moves it and records the wait."""

    def __init__(self, start: float = 1000.0) -> None:
        self.now = start
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def paced_on(record: ln_http.LastSent, clock: Clock) -> ln_http.Fetcher:
    """A paced fetcher answering every URL with an empty body."""
    return ln_http.paced(
        lambda url, timeout: b"", clock=clock, sleep=clock.sleep, last_sent=record
    )


class SharedClockTest(unittest.TestCase):
    def test_a_second_process_waits_out_the_firsts_interval(self) -> None:
        record, clock = _ln_fixtures.MemoryRecord(), Clock()
        paced_on(record, clock)(MB_A, 1.0)
        clock.now += 0.25
        paced_on(record, clock)(MB_B, 1.0)  # a fresh fetcher: another process
        self.assertEqual(clock.slept, [INTERVAL - 0.25])

    def test_no_record_means_no_wait_and_the_send_time_is_recorded(self) -> None:
        record, clock = _ln_fixtures.MemoryRecord(), Clock()
        paced_on(record, clock)(MB_A, 1.0)
        self.assertEqual(clock.slept, [])
        self.assertEqual(float(record.writes[-1]), 1000.0)

    def test_the_time_recorded_is_the_send_time_after_any_wait(self) -> None:
        record, clock = _ln_fixtures.MemoryRecord(repr(1000.0)), Clock(1000.5)
        paced_on(record, clock)(MB_A, 1.0)
        self.assertEqual(float(record.writes[-1]), 1001.0)

    def test_no_wait_once_the_interval_has_passed(self) -> None:
        record, clock = _ln_fixtures.MemoryRecord(repr(990.0)), Clock()
        paced_on(record, clock)(MB_A, 1.0)
        self.assertEqual(clock.slept, [])

    def test_a_malformed_record_waits_one_interval_and_is_rewritten(self) -> None:
        for text in ("", "not a time", "nan", "inf", "-inf"):
            with self.subTest(text=text):
                record, clock = _ln_fixtures.MemoryRecord(text), Clock()
                paced_on(record, clock)(MB_A, 1.0)
                self.assertEqual(clock.slept, [INTERVAL])
                self.assertEqual(float(record.writes[-1]), 1000.0 + INTERVAL)

    def test_a_record_in_the_future_waits_one_interval_never_longer(self) -> None:
        record, clock = _ln_fixtures.MemoryRecord(repr(5000.0)), Clock()
        paced_on(record, clock)(MB_A, 1.0)
        self.assertEqual(clock.slept, [INTERVAL])

    def test_other_hosts_neither_wait_nor_record(self) -> None:
        record, clock = _ln_fixtures.MemoryRecord(repr(1000.0)), Clock()
        paced_on(record, clock)(WIKI, 1.0)
        self.assertEqual((clock.slept, record.writes), ([], []))

    def test_a_record_that_cannot_be_written_still_paces_this_process(self) -> None:
        record, clock = LostRecord(), Clock()
        fetch = paced_on(record, clock)
        fetch(MB_A, 1.0)
        clock.now += 0.5
        fetch(MB_B, 1.0)
        self.assertEqual(clock.slept, [INTERVAL - 0.5])

    def test_a_long_lived_fetcher_honors_another_process_later_record(self) -> None:
        record, clock = _ln_fixtures.MemoryRecord(), Clock()
        relay = paced_on(record, clock)  # one fetcher, kept for the life of the process
        relay(MB_A, 1.0)  # sends at 1000.0
        clock.now += INTERVAL
        paced_on(record, clock)(MB_B, 1.0)  # the watch agent sends at 1001.0
        clock.now += 0.25
        relay(MB_A, 1.0)  # its own memory says 1000.0; the record says 1001.0
        self.assertEqual(clock.slept, [INTERVAL - 0.25])

    def test_a_failed_request_is_still_recorded(self) -> None:
        record, clock = _ln_fixtures.MemoryRecord(), Clock()

        def refuse(url: str, timeout: float) -> bytes:
            raise OSError("refused")

        fetch = ln_http.paced(refuse, clock=clock, sleep=clock.sleep, last_sent=record)
        with self.assertRaises(OSError):
            fetch(MB_A, 1.0)
        self.assertEqual(float(record.writes[-1]), 1000.0)


class PaceFileTest(unittest.TestCase):
    def setUp(self) -> None:
        self.paths = ln_paths.paths_for(_ln_fixtures.temp_home(self))
        self.paths.root.mkdir(parents=True)
        self.record = ln_http.PaceFile(lambda: self.paths.pace)

    def test_the_pace_file_sits_beside_the_run_lock(self) -> None:
        self.assertEqual(self.paths.pace.parent, self.paths.lock.parent)
        self.assertNotEqual(self.paths.pace, self.paths.lock)

    def test_a_missing_file_reads_as_no_record(self) -> None:
        self.assertIsNone(self.record.read())

    def test_a_write_reads_back_owner_only(self) -> None:
        self.record.write("1234.5")
        self.assertEqual(self.record.read(), "1234.5")
        if os.name == "posix":
            mode = stat.S_IMODE(self.paths.pace.stat().st_mode)
            self.assertEqual(mode, store_config.FILE_MODE)

    def test_a_folder_at_the_path_reads_as_malformed(self) -> None:
        self.paths.pace.mkdir()
        self.assertEqual(self.record.read(), ln_http.UNREADABLE_RECORD)

    def test_a_symlink_at_the_path_is_not_followed(self) -> None:
        target = self.paths.root / "elsewhere"
        target.write_bytes(b"1234.5")
        self.paths.pace.symlink_to(target)
        self.assertEqual(self.record.read(), ln_http.UNREADABLE_RECORD)

    def test_a_fifo_at_the_path_reads_as_malformed_without_blocking(self) -> None:
        if sys.platform == "win32":
            self.skipTest("needs FIFOs")  # pragma: only-on win32
        os.mkfifo(self.paths.pace)
        answers: list[str | None] = []
        reader = threading.Thread(target=lambda: answers.append(self.record.read()))
        reader.daemon = True
        reader.start()
        reader.join(READ_DEADLINE_S)
        blocked = reader.is_alive()
        if blocked:  # release the stuck reader by opening the FIFO's other end
            os.close(os.open(self.paths.pace, os.O_WRONLY | os.O_NONBLOCK))
            reader.join(READ_DEADLINE_S)
        self.assertFalse(blocked, "a FIFO at the pace path blocked the read")
        self.assertEqual(answers, [ln_http.UNREADABLE_RECORD])

    def test_an_oversized_or_undecodable_file_reads_as_malformed(self) -> None:
        for data in (b"1" * (ln_http.PACE_MAX_BYTES + 1), b"\xff\xfe"):
            with self.subTest(size=len(data)):
                self.paths.pace.write_bytes(data)
                self.assertEqual(self.record.read(), ln_http.UNREADABLE_RECORD)

    def test_a_write_that_fails_does_not_raise(self) -> None:
        missing = self.paths.root / "gone" / "pace"
        ln_http.PaceFile(lambda: missing).write("1.0")
        self.assertFalse(missing.exists())

    def test_a_location_that_cannot_be_found_never_raises(self) -> None:
        def broken() -> Path:
            raise store_config.ConfigError("store.toml: bad")

        record = ln_http.PaceFile(broken)
        self.assertEqual(record.read(), ln_http.UNREADABLE_RECORD)
        record.write("1.0")  # no exception

    def test_two_fetchers_on_one_file_share_the_clock(self) -> None:
        clock = Clock()
        paced_on(self.record, clock)(MB_A, 1.0)
        clock.now += 0.5
        paced_on(ln_http.PaceFile(lambda: self.paths.pace), clock)(MB_B, 1.0)
        self.assertEqual(clock.slept, [INTERVAL - 0.5])


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
