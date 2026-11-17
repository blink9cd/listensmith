"""Link swaps and vanished entries in import and generation reads, and `run_bounded`."""

from __future__ import annotations

import sys
import threading
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_fixtures as fixtures  # noqa: E402 - the suite's bootstrap
from _store_fixtures import PLAY_A  # noqa: E402
import _store_export_fixtures as gen  # noqa: E402 - after the bootstrap
import store_generation  # noqa: E402 - on sys.path once fixtures is imported
import store_import  # noqa: E402 - on sys.path once fixtures is imported
import store_layout  # noqa: E402 - on sys.path once fixtures is imported

FIRST = f"{store_layout.LISTENS_DIR}/{store_layout.LISTEN_FILE_FORMAT.format(1)}"


def swap_for_link_before_open(target: Path, elsewhere: Path) -> Callable[..., bytes]:
    """A stand-in for `read_regular` that swaps `target` for a link just before opening.

    That is the race an `lstat` then open leaves: the file was regular when looked at.
    """
    real = store_generation.read_regular

    def swapping(path: Path, **kwargs: bool) -> bytes:
        if path == target:
            path.unlink()
            path.symlink_to(elsewhere)
        return real(path, **kwargs)

    return swapping


class LinkSwapTest(unittest.TestCase):
    """A link that appears after the type check is refused, never followed."""

    def test_read_regular_refuses_a_link_unless_told_to_follow(self) -> None:
        folder = gen.temp_folder(self)
        (folder / "real.json").write_bytes(b"{}")
        (folder / "link.json").symlink_to(folder / "real.json")
        with self.assertRaises(OSError):
            store_generation.read_regular(folder / "link.json", follow=False)
        self.assertEqual(store_generation.read_regular(folder / "link.json"), b"{}")

    def test_a_folder_item_swapped_for_a_link_is_unreadable(self) -> None:
        folder = gen.temp_folder(self)
        outside = gen.temp_folder(self) / "outside.json"
        outside.write_bytes(fixtures.record(fixtures.listen(play_id=PLAY_A)))
        (folder / "a.json").write_bytes(b"{}")
        swap = swap_for_link_before_open(folder / "a.json", outside)
        with mock.patch.object(store_generation, "read_regular", swap):
            [result] = gen.import_bounded(self, folder)
        self.assertEqual((result.kind, result.ok), ("unknown", False))
        self.assertTrue(result.detail.startswith(store_import.UNREADABLE))

    def test_a_member_swapped_for_a_link_is_refused(self) -> None:
        generation = gen.one_listen_generation(self)
        outside = gen.temp_folder(self) / "outside.json"
        outside.write_bytes((generation / FIRST).read_bytes())
        swap = swap_for_link_before_open(generation / FIRST, outside)
        with mock.patch.object(store_generation, "read_regular", swap):
            self.assertIn(FIRST, gen.refused_detail(self, generation))


class VanishedEntryTest(unittest.TestCase):
    """An entry that disappears during the listing check is a refusal, not a crash."""

    def test_an_entry_that_vanishes_before_its_lstat_is_refused(self) -> None:
        generation = gen.one_listen_generation(self)
        real = Path.lstat

        def vanishing(path: Path) -> object:
            if path.name == Path(FIRST).name:
                raise FileNotFoundError(2, "gone")
            return real(path)

        with mock.patch.object(Path, "lstat", vanishing):
            detail = gen.refused_detail(self, generation)
        self.assertIn(f"{FIRST} is missing or unreadable", detail)


class RunBoundedTest(unittest.TestCase):
    """`run_bounded` returns, re-raises, or fails the test on a hung call."""

    def test_it_returns_the_result(self) -> None:
        self.assertEqual(gen.run_bounded(self, lambda: 7), 7)

    def test_it_re_raises_the_exception(self) -> None:
        def boom() -> int:
            raise ValueError("boom")

        with self.assertRaises(ValueError):
            gen.run_bounded(self, boom)

    def test_a_hung_call_fails_the_test(self) -> None:
        release = threading.Event()
        self.addCleanup(release.set)
        with mock.patch.object(gen, "FIFO_TEST_TIMEOUT_S", 0.05):
            with self.assertRaises(self.failureException):
                gen.run_bounded(self, lambda: release.wait(30))


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
