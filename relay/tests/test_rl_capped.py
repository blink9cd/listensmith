"""Tests for rl_capped: the capped file view mutagen reads through, and the bounded inflate.

Each reader wraps a small invented file; the caps are set small so each boundary shows.
"""

from __future__ import annotations

import os
import threading
import tracemalloc
import unittest
import zlib
from unittest import mock

import _rl_fixtures
import rl_capped

#: Invented text that compresses well, and a stream of it.
PLAIN = b"lanterns over the harbor " * 64
PACKED = zlib.compress(PLAIN)
#: The stream cut short of its checksum: it inflates whole, then fails at its end.
TRUNCATED = PACKED[:-4]
#: The stream with a wrong checksum: counting it raises after all its output.
BAD_CHECK = PACKED[:-4] + bytes(4)
#: A read large enough that copying it once would show at its peak: 8 MiB.
LARGE_READ_BYTES = 8 * 1024 * 1024
#: The most a large read may hold at its peak, as a share of the read: the read itself
#: plus slack, well short of the read and a copy of it.
PEAK_SHARE = 1.25
#: The longest a test waits on another thread, in seconds.
WAIT_SECONDS = 10.0


class CappedReaderTest(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = _rl_fixtures.temp_home(self)

    def reader(
        self, data: bytes, cap: int, budget: int = 100, inflate_cap: int = 0
    ) -> rl_capped.CappedReader:
        path = self.folder / "data.bin"
        path.write_bytes(data)
        handle = path.open("rb")
        self.addCleanup(handle.close)
        return rl_capped.CappedReader(
            handle, cap, budget, "data.bin", inflate_cap=inflate_cap
        )

    def test_reads_within_the_cap_pass_through(self) -> None:
        reader = self.reader(b"0123456789", 4)
        self.assertEqual(reader.read(0), b"")
        self.assertEqual(reader.read(4), b"0123")
        self.assertEqual(reader.tell(), 4)
        self.assertEqual(reader.seek(-2, os.SEEK_END), 8)
        self.assertEqual(reader.read(), b"89")
        self.assertEqual(reader.name, "data.bin")
        self.assertFalse(reader.refused)

    def test_one_read_over_the_cap_is_refused_unread(self) -> None:
        reader = self.reader(b"0123456789", 4)
        with self.assertRaises(rl_capped.ReadOverCap) as caught:
            reader.read(5)
        self.assertIsInstance(caught.exception, OSError)
        self.assertTrue(reader.refused)
        self.assertEqual(reader.tell(), 0)

    def test_a_read_to_the_end_past_the_cap_is_refused(self) -> None:
        for size in (-1, None):
            with self.subTest(size=size):
                reader = self.reader(b"0123456789", 4)
                with self.assertRaises(rl_capped.ReadOverCap):
                    reader.read(size)
                self.assertTrue(reader.refused)

    def test_a_read_to_the_end_at_the_cap_reads(self) -> None:
        reader = self.reader(b"0123", 4)
        self.assertEqual(reader.read(None), b"0123")
        self.assertFalse(reader.refused)

    def test_reads_past_the_total_budget_are_refused_unread(self) -> None:
        reader = self.reader(b"0123456789", 4, budget=6)
        self.assertEqual(reader.read(4), b"0123")
        self.assertEqual(reader.read(2), b"45")
        with self.assertRaises(rl_capped.ReadOverCap):
            reader.read(1)
        self.assertTrue(reader.refused)
        self.assertEqual(reader.tell(), 6)

    def test_a_read_to_the_end_past_the_total_budget_is_refused(self) -> None:
        reader = self.reader(b"0123456789", 4, budget=6)
        self.assertEqual(reader.read(4), b"0123")
        with self.assertRaises(rl_capped.ReadOverCap):
            reader.read()
        self.assertTrue(reader.refused)

    def test_a_read_to_the_end_within_the_total_budget_reads(self) -> None:
        reader = self.reader(b"012345", 4, budget=6)
        self.assertEqual(reader.read(4), b"0123")
        self.assertEqual(reader.read(), b"45")
        self.assertFalse(reader.refused)

    def test_a_declared_size_is_read_as_what_the_file_holds(self) -> None:
        reader = self.reader(b"0123456789", 1 << 40, budget=1 << 41)
        self.assertEqual(reader.read(1 << 39), b"0123456789")
        self.assertEqual(reader.read(4), b"")
        reader.seek(20)
        self.assertEqual(reader.read(4), b"")  # past the end: nothing, not an error

    def test_a_seek_within_the_budget_past_the_end_moves(self) -> None:
        reader = self.reader(b"0123456789", 4, budget=6)
        for offset, whence in ((16, os.SEEK_SET), (6, os.SEEK_END), (16, os.SEEK_CUR)):
            with self.subTest(whence=whence):
                reader.seek(0)
                self.assertEqual(reader.seek(offset, whence), 16)
        self.assertFalse(reader.refused)

    def test_a_seek_farther_past_the_end_than_the_budget_is_refused_unmoved(
        self,
    ) -> None:
        # Regression: a target that far is one some filesystems refuse themselves (ext4
        # with EINVAL), which mutagen reported as a malformed file, not one over cap.
        for offset, whence in ((17, os.SEEK_SET), (7, os.SEEK_END), (15, os.SEEK_CUR)):
            with self.subTest(whence=whence):
                reader = self.reader(b"0123456789", 4, budget=6)
                reader.seek(2)
                with self.assertRaises(rl_capped.ReadOverCap):
                    reader.seek(offset, whence)
                self.assertTrue(reader.refused)
                self.assertEqual(reader.tell(), 2)

    def test_a_large_read_peaks_at_about_its_own_size(self) -> None:
        # Regression: chunks were joined into a copy, so a read peaked at twice its size.
        reader = self.reader(
            bytes(LARGE_READ_BYTES), LARGE_READ_BYTES, LARGE_READ_BYTES
        )
        tracemalloc.start()
        try:
            data = reader.read(LARGE_READ_BYTES)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertEqual(len(data), LARGE_READ_BYTES)
        self.assertLess(peak, LARGE_READ_BYTES * PEAK_SHARE)

    def test_an_inflate_counts_against_the_budget(self) -> None:
        budget = len(PLAIN) + 4
        reader = self.reader(b"0123456789", 4, budget, inflate_cap=len(PLAIN))
        self.assertEqual(reader.inflate(PACKED), PLAIN)
        self.assertEqual(reader.read(4), b"0123")
        with self.assertRaises(rl_capped.ReadOverCap):
            reader.read(1)

    def test_a_stream_that_fails_is_charged_what_it_inflated(self) -> None:
        # Regression: a frame that raised zlib.error charged nothing, so a tag of many
        # such frames inflated far past its budget, each frame swallowed by mutagen.
        slack = 16
        for data in (TRUNCATED, BAD_CHECK):
            with self.subTest(data=data[-4:]):
                with mock.patch.object(rl_capped, "INFLATE_CHUNK_BYTES", 7):
                    reader = self.reader(bytes(32), 32, len(PLAIN) + slack, len(PLAIN))
                    with self.assertRaises(zlib.error):
                        reader.inflate(data)
                with self.assertRaises(rl_capped.ReadOverCap):
                    reader.read(slack + 1)  # what is left once PLAIN is charged

    def test_a_failure_charged_past_the_budget_is_refused(self) -> None:
        reader = self.reader(b"", 4, rl_capped.INFLATE_CHUNK_BYTES - 1, 100)
        with self.assertRaises(rl_capped.ReadOverCap):
            reader.inflate(b"not zlib")
        self.assertTrue(reader.refused)

    def test_output_the_count_missed_is_still_refused_in_a_read(self) -> None:
        reader = self.reader(b"", 4, 100_000, inflate_cap=len(PLAIN) - 1)
        with mock.patch.object(rl_capped, "count_inflated", return_value=(0, None)):
            with self.assertRaises(rl_capped.ReadOverCap):
                reader.inflate(PACKED)
        self.assertTrue(reader.refused)

    def test_once_refused_an_inflate_is_refused_unworked(self) -> None:
        reader = self.reader(b"", 4, 100_000, inflate_cap=10)
        with self.assertRaises(rl_capped.ReadOverCap):
            reader.inflate(PACKED)
        with mock.patch.object(rl_capped, "count_inflated") as count:
            with self.assertRaises(rl_capped.ReadOverCap):
                reader.inflate(PACKED)
        count.assert_not_called()

    def test_an_inflate_past_either_cap_is_refused(self) -> None:
        for budget, inflate_cap in ((len(PLAIN) - 1, len(PLAIN)), (100_000, 10)):
            with self.subTest(budget=budget, inflate_cap=inflate_cap):
                reader = self.reader(b"", 4, budget, inflate_cap=inflate_cap)
                with self.assertRaises(rl_capped.ReadOverCap):
                    reader.inflate(PACKED)
                self.assertTrue(reader.refused)


class InflateTest(unittest.TestCase):
    def test_the_count_reports_its_total_when_the_stream_fails(self) -> None:
        with mock.patch.object(rl_capped, "INFLATE_CHUNK_BYTES", 7):
            counted, error = rl_capped.count_inflated(BAD_CHECK, len(PLAIN))
        self.assertIsInstance(error, zlib.error)
        self.assertGreaterEqual(counted, len(PLAIN))  # the failed step counts in full
        self.assertEqual(
            rl_capped.count_inflated(PACKED, len(PLAIN)), (len(PLAIN), None)
        )
        not_zlib = rl_capped.count_inflated(b"not zlib", 10)[0]
        self.assertEqual(not_zlib, rl_capped.INFLATE_CHUNK_BYTES)

    def test_a_stream_within_the_limit_inflates(self) -> None:
        self.assertEqual(rl_capped.inflate_bounded(PACKED, len(PLAIN)), PLAIN)

    def test_a_stream_past_the_limit_is_none(self) -> None:
        with mock.patch.object(rl_capped, "INFLATE_CHUNK_BYTES", 7):
            self.assertIsNone(rl_capped.inflate_bounded(PACKED, len(PLAIN) - 1))

    def test_output_the_count_missed_is_still_refused(self) -> None:
        # zlib can hold back a few bytes once its input is all taken; the length check
        # after the real inflate catches what the count did not see.
        with mock.patch.object(rl_capped, "count_inflated", return_value=(0, None)):
            self.assertIsNone(rl_capped.inflate_bounded(PACKED, len(PLAIN) - 1))

    def test_a_malformed_stream_is_a_zlib_error_as_before(self) -> None:
        # mutagen's v2.4 path retries on zlib.error, so the bound keeps raising it.
        for data in (PACKED[:-2], b"not zlib"):
            with self.subTest(data=data[:4]), self.assertRaises(zlib.error):
                rl_capped.inflate_bounded(data, len(PLAIN))

    def test_bytes_after_the_stream_are_ignored_as_by_zlib(self) -> None:
        self.assertEqual(rl_capped.inflate_bounded(PACKED + b"xyz", len(PLAIN)), PLAIN)


class BoundedZlibTest(unittest.TestCase):
    def test_outside_a_read_the_default_cap_bounds_an_inflate(self) -> None:
        shim = rl_capped.BoundedZlib(lambda: len(PLAIN))
        self.assertEqual(shim.decompress(PACKED), PLAIN)
        tight = rl_capped.BoundedZlib(lambda: len(PLAIN) - 1)
        with self.assertRaises(rl_capped.ReadOverCap):
            tight.decompress(PACKED)

    def test_inside_a_read_the_reader_bounds_an_inflate(self) -> None:
        reader = mock.create_autospec(rl_capped.CappedReader, instance=True)
        reader.inflate.return_value = PLAIN
        shim = rl_capped.BoundedZlib(lambda: 0)
        with rl_capped.reading(reader):
            self.assertEqual(shim.decompress(PACKED), PLAIN)
        reader.inflate.assert_called_once_with(PACKED)
        with self.assertRaises(rl_capped.ReadOverCap):
            shim.decompress(PACKED)  # the read is over: the default cap, 0, applies

    def test_two_threads_reading_at_once_keep_separate_budgets(self) -> None:
        shim = rl_capped.BoundedZlib(lambda: 0)
        both_inside = threading.Barrier(2, timeout=WAIT_SECONDS)
        readers = [
            mock.create_autospec(rl_capped.CappedReader, instance=True)
            for _ in range(2)
        ]

        def parse(reader: mock.Mock) -> None:
            with rl_capped.reading(reader):
                both_inside.wait()  # each thread's reader is current at once
                shim.decompress(PACKED)
                both_inside.wait()

        threads = [threading.Thread(target=parse, args=(r,)) for r in readers]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(WAIT_SECONDS)
        for reader in readers:
            reader.inflate.assert_called_once_with(PACKED)

    def test_the_reader_is_cleared_when_the_block_raises(self) -> None:
        reader = mock.create_autospec(rl_capped.CappedReader, instance=True)
        shim = rl_capped.BoundedZlib(lambda: 0)
        with self.assertRaises(ValueError), rl_capped.reading(reader):
            raise ValueError("a parse that failed")
        with self.assertRaises(rl_capped.ReadOverCap):
            shim.decompress(PACKED)  # the default cap, 0, not the reader
        reader.inflate.assert_not_called()

    def test_every_other_name_is_zlib_s_own(self) -> None:
        shim = rl_capped.BoundedZlib(lambda: 0)
        self.assertIs(shim.error, zlib.error)
        self.assertEqual(shim.crc32(b"x"), zlib.crc32(b"x"))


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
