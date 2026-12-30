"""Tests for swapping a staged tray folder in while Windows still holds the old one."""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _tk_fixtures  # noqa: E402, F401 - puts src/ on sys.path
import tk_swap  # noqa: E402 - on sys.path once _tk_fixtures is imported


class _Time:
    """A clock that only a sleep moves."""

    def __init__(self) -> None:
        self.now = 0.0

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class HeldFolderTest(unittest.TestCase):
    """An ended program's folder refuses a rename for about a second."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.install_dir = Path(self.tmp.name) / "tray-app"
        self.staging = Path(self.tmp.name) / "staging"
        for folder, text in ((self.install_dir, "old"), (self.staging, "new")):
            folder.mkdir()
            (folder / "app.txt").write_bytes(text.encode())
        self.time = _Time()

    def _swap(
        self,
        held: Path,
        until: float,
        refusal: type[OSError] = PermissionError,
        sleep: Callable[[float], None] | None = None,
    ) -> Path | None:
        """Swap with *held* refusing to be renamed before the clock reads *until*."""
        real_rename = Path.rename

        def _rename(source: Path, target: Path) -> Path:
            if source == held and self.time.now < until:
                raise refusal(13, "Access is denied")
            return real_rename(source, target)

        with mock.patch.object(Path, "rename", _rename):
            return tk_swap.swap_in(
                self.staging,
                self.install_dir,
                io.StringIO(),
                clock=self.time.clock,
                sleep=sleep or self.time.sleep,
            )

    def _installed(self) -> str:
        return (self.install_dir / "app.txt").read_text(encoding="utf-8")

    def test_either_folder_is_tried_again_until_windows_lets_go(self) -> None:
        for held in (self.install_dir, self.staging):
            with self.subTest(held=held.name):
                self.setUp()
                held = Path(self.tmp.name) / held.name
                backup = self._swap(held, until=1.0)
                self.assertEqual(self._installed(), "new")
                assert backup is not None
                self.assertEqual(
                    (backup / "app.txt").read_text(encoding="utf-8"), "old"
                )
                self.assertLess(self.time.now, 2.0)

    def test_a_folder_held_past_the_deadline_leaves_the_old_copy(self) -> None:
        for name in ("tray-app", "staging"):
            with self.subTest(held=name):
                self.setUp()
                with self.assertRaises(PermissionError):
                    self._swap(Path(self.tmp.name) / name, until=1000.0)
                self.assertEqual(self._installed(), "old")
                self.assertGreaterEqual(self.time.now, tk_swap.HELD_DEADLINE_S)
                self.assertLess(self.time.now, tk_swap.HELD_DEADLINE_S + 1)

    def test_any_other_error_is_raised_at_once(self) -> None:
        with self.assertRaises(FileExistsError):
            self._swap(self.staging, until=1.0, refusal=FileExistsError)
        self.assertEqual(self._installed(), "old")
        self.assertEqual(self.time.now, 0.0)

    def test_an_interrupted_wait_puts_the_old_copy_back(self) -> None:
        interrupt = mock.Mock(side_effect=KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            self._swap(self.staging, until=1.0, sleep=interrupt)
        self.assertEqual(self._installed(), "old")

    def test_a_held_backup_is_removed_once_windows_lets_go(self) -> None:
        for until, left, warnings in ((1.0, False, 0), (1000.0, True, 1)):
            with self.subTest(until=until):
                self.setUp()
                err = io.StringIO()
                self._clean_up(until, err)
                self.assertEqual(self.install_dir.exists(), left)
                self.assertEqual(err.getvalue().count("WARNING"), warnings)

    def _clean_up(self, until: float, err: io.StringIO) -> None:
        """Remove the old copy while its files refuse to go before *until*."""
        real_unlink = Path.unlink

        def _unlink(path: Path, missing_ok: bool = False) -> None:
            if self.time.now < until:
                raise PermissionError(13, "Access is denied")
            real_unlink(path, missing_ok=missing_ok)

        with mock.patch.object(Path, "unlink", _unlink):
            tk_swap.cleanup_backup(
                self.install_dir, err, clock=self.time.clock, sleep=self.time.sleep
            )

    def test_snapshot_and_restore_file(self) -> None:
        target = self.install_dir.parent / "cfg.json"
        self.assertIsNone(tk_swap.snapshot_file(target))
        target.write_bytes(b"old")
        snap = tk_swap.snapshot_file(target)
        self.assertEqual(snap, b"old")
        target.write_bytes(b"new")
        tk_swap.restore_file(target, snap, mode=0o600)
        self.assertEqual(target.read_bytes(), b"old")
        tk_swap.restore_file(target, None, mode=0o600)
        self.assertFalse(target.exists())

    def test_rmtree_no_junctions_uses_rmdir_for_win32_dir_links_and_unlink_otherwise(
        self,
    ) -> None:
        fake_dir_junction = mock.Mock(
            st_mode=0o040777,
            st_file_attributes=0x0400 | 0x0010,
        )
        fake_file_link = mock.Mock(
            st_mode=0o120777,
            st_file_attributes=0x0400,
        )
        target = self.install_dir / "link_entry"

        with (
            mock.patch.object(tk_swap.sys, "platform", "win32"),
            mock.patch.object(Path, "lstat", return_value=fake_dir_junction),
            mock.patch.object(Path, "rmdir") as m_rmdir,
            mock.patch.object(Path, "unlink") as m_unlink,
        ):
            tk_swap.rmtree_no_junctions(target)
        m_rmdir.assert_called_once()
        m_unlink.assert_not_called()

        with (
            mock.patch.object(tk_swap.sys, "platform", "win32"),
            mock.patch.object(Path, "lstat", return_value=fake_file_link),
            mock.patch.object(Path, "rmdir") as m_rmdir,
            mock.patch.object(Path, "unlink") as m_unlink,
        ):
            tk_swap.rmtree_no_junctions(target)
        m_unlink.assert_called_once()
        m_rmdir.assert_not_called()

        with (
            mock.patch.object(tk_swap.sys, "platform", "linux"),
            mock.patch.object(Path, "lstat", return_value=fake_file_link),
            mock.patch.object(Path, "rmdir") as m_rmdir,
            mock.patch.object(Path, "unlink") as m_unlink,
        ):
            tk_swap.rmtree_no_junctions(target)
        m_unlink.assert_called_once()
        m_rmdir.assert_not_called()


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    unittest.main()
