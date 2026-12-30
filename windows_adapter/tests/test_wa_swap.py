"""Tests for ``wa_swap`` symlink guards, handle-lock retries, and backup rollback.

All tests run strictly inside temporary directories with injected clocks and sleeps.

Entry point assumptions: loaded via ``test_windows_adapter.py`` or ``unittest``.
"""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_TESTS_DIR = Path(__file__).resolve().parent
_ADAPTER_DIR = _TESTS_DIR.parent
if str(_ADAPTER_DIR) not in sys.path:
    sys.path.insert(0, str(_ADAPTER_DIR))

import windows_adapter  # noqa: E402, F401 - bootstraps src/ and shared libs
import wa_swap  # noqa: E402 - subject under test


class WaSwapTest(unittest.TestCase):
    """Covers symlink refusal, recursive removal, retries, and backup rollback."""

    def test_rmtree_no_junctions_removes_nested_files_and_unlinks_links(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tree = root / "tree"
            sub = tree / "sub"
            sub.mkdir(parents=True)
            (sub / "file.txt").write_text("hi\n", encoding="utf-8", newline="\n")
            wa_swap.rmtree_no_junctions(tree)
            self.assertFalse(tree.exists())

            leaf = root / "leaf.txt"
            leaf.write_text("x\n", encoding="utf-8", newline="\n")
            with mock.patch("atomic_write.is_link_like", return_value=True):
                wa_swap.rmtree_no_junctions(leaf)
            self.assertFalse(leaf.exists())

    def test_when_free_retries_permission_error_and_raises_after_deadline(self) -> None:
        now = {"t": 0.0}
        attempts = {"n": 0}

        def advance(dt: float) -> None:
            now["t"] += dt

        def flaky() -> None:
            attempts["n"] += 1
            if attempts["n"] < 3:
                raise PermissionError("held")

        wa_swap.when_free(flaky, lambda: now["t"], advance)
        self.assertEqual(attempts["n"], 3)

        now["t"] = 0.0

        def always_held() -> None:
            raise PermissionError("locked forever")

        with self.assertRaises(PermissionError):
            wa_swap.when_free(always_held, lambda: now["t"], advance)

    def test_swap_in_replaces_stale_backup_and_rolls_back_on_staging_rename_error(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            staging = root / "staging"
            install = root / "install"
            backup = root / "prev"
            staging.mkdir()
            (staging / "a.exe").write_bytes(b"new")
            install.mkdir()
            (install / "a.exe").write_bytes(b"old")
            backup.mkdir()
            (backup / "stale.txt").write_text("stale\n", encoding="utf-8", newline="\n")
            err = io.StringIO()

            orig_rename = Path.rename

            def fail_staging_rename(self: Path, target: Path) -> Path:
                if self == staging:
                    raise OSError("rename blocked")
                return orig_rename(self, target)

            with (
                mock.patch.object(Path, "rename", fail_staging_rename),
                self.assertRaises(OSError),
            ):
                wa_swap.swap_in(
                    staging,
                    install,
                    backup,
                    err,
                    clock=lambda: 0.0,
                    sleep=lambda _d: None,
                )
            self.assertEqual((install / "a.exe").read_bytes(), b"old")
            self.assertFalse(backup.exists())

            # Fresh swap (no prior install) re-raises without backup restore.
            fresh_staging = root / "fresh_staging"
            fresh_staging.mkdir()
            fresh_install = root / "fresh_install"
            with (
                mock.patch.object(Path, "rename", side_effect=OSError("blocked")),
                self.assertRaises(OSError),
            ):
                wa_swap.swap_in(
                    fresh_staging,
                    fresh_install,
                    root / "fresh_prev",
                    err,
                    clock=lambda: 0.0,
                    sleep=lambda _d: None,
                )

    def test_restore_and_cleanup_backup_log_warnings_on_oserror(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            err = io.StringIO()
            missing_backup = root / "missing"
            install = root / "install"
            install.mkdir()
            wa_swap.restore_backup(missing_backup, install, err)
            self.assertIn("WARNING:", err.getvalue())

            err2 = io.StringIO()
            wa_swap.cleanup_backup(
                missing_backup, err2, clock=lambda: 0.0, sleep=lambda _d: None
            )
            self.assertIn("WARNING:", err2.getvalue())

    def test_is_link_if_present_handles_missing_and_not_a_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertFalse(wa_swap.is_link_if_present(root / "missing.json"))
            regular = root / "regular.txt"
            regular.write_text("hi\n", encoding="utf-8", newline="\n")
            self.assertFalse(wa_swap.is_link_if_present(regular / "child.json"))

    def test_has_linked_path_handles_symlinked_home_dotdot_and_ancestors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            real_home = root / "real_home"
            real_home.mkdir()
            link_home = root / "link_home"
            link_home.symlink_to(real_home, target_is_directory=True)

            # Symlinked $HOME itself must not be flagged when path is under it.
            cfg_under_link_home = link_home / ".config" / "listensmith" / "windows.json"
            self.assertFalse(
                wa_swap.has_linked_path(cfg_under_link_home, under=link_home)
            )
            # ``..`` segments are refused so ``<symlink>/..`` cannot bypass detection.
            dotdot_cfg = link_home / "sub" / ".." / ".config" / "windows.json"
            self.assertTrue(wa_swap.has_linked_path(dotdot_cfg, under=link_home))
            self.assertTrue(
                wa_swap.has_linked_path(cfg_under_link_home, under=root / "a" / "..")
            )

            # Symlinked target itself is refused.
            target = real_home / "target.json"
            target.write_text("{}\n", encoding="utf-8", newline="\n")
            link_file = real_home / "link.json"
            link_file.symlink_to(target)
            self.assertTrue(wa_swap.has_linked_path(link_file, under=real_home))

            # Symlinked ancestor above an existing intermediate directory is caught
            # even when ``under`` is None or unrelated.
            existing_sub = real_home / "nested" / "existing"
            existing_sub.mkdir(parents=True)
            deep_cfg = link_home / "nested" / "existing" / "windows.json"
            self.assertTrue(wa_swap.has_linked_path(deep_cfg))
            self.assertTrue(wa_swap.has_linked_path(deep_cfg, under=root / "other"))

            # Clean path outside ``under`` walks to OS root / system link cleanly.
            clean_cfg = root / "clean" / "windows.json"
            self.assertFalse(wa_swap.has_linked_path(clean_cfg, under=real_home))
            self.assertFalse(wa_swap.has_linked_path(Path("/nonexistent_wa_swap_test")))

    def test_swap_in_removes_broken_symlink_backup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            staging = root / "staging"
            install = root / "install"
            backup = root / "prev"
            staging.mkdir()
            (staging / "a.exe").write_bytes(b"new")
            backup.symlink_to(root / "missing_target")
            err = io.StringIO()
            has_backup = wa_swap.swap_in(
                staging,
                install,
                backup,
                err,
                clock=lambda: 0.0,
                sleep=lambda _d: None,
            )
            self.assertFalse(has_backup)
            self.assertEqual((install / "a.exe").read_bytes(), b"new")
            self.assertFalse(backup.is_symlink())


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
