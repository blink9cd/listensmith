#!/usr/bin/env python3
"""Tests for scratch_layout: the scratch volume's paths and whether this machine routes to it.

Every fstab is a string or a file in a temporary directory, and every home folder is a
sentinel path or a temporary directory, so no test reads the real ``/etc/fstab``, the real
home folder, or the real scratch volume.

Entry point assumptions: run bare, or under ``python_gate`` from this folder.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

import scratch_layout as sl  # noqa: E402 - import follows the sys.path insert above

# A home folder no machine has, so a stray real read could never match it.
SENTINEL_HOME = Path("/sentinel-home/operator")


def scratch_line(home: Path) -> str:
    """One fstab line mounting a placeholder volume at *home*'s scratch root."""
    return f"UUID=0000-1111 {home}/workspace_files/scratch apfs rw,nobrowse\n"


class LayoutTests(unittest.TestCase):
    """The zones derive from the home folder, and the fstab decides "configured"."""

    def test_layout_derives_every_zone_from_home(self) -> None:
        lay = sl.layout_for(SENTINEL_HOME)
        self.assertEqual(lay.root, SENTINEL_HOME / "workspace_files/scratch")
        self.assertEqual(lay.tmp, lay.root / "tmp")
        self.assertEqual(lay.work, lay.root / "work")

    def test_configured_when_the_fstab_names_the_root(self) -> None:
        text = scratch_line(SENTINEL_HOME)
        self.assertEqual(
            sl.routed_tmpdir(SENTINEL_HOME, text), sl.layout_for(SENTINEL_HOME).tmp
        )

    def test_an_escaped_mount_point_is_unescaped_before_comparing(self) -> None:
        home = Path("/sentinel-home/an operator")
        text = (
            "UUID=0000-1111 /sentinel-home/an\\040operator/workspace_files/scratch "
            "apfs rw\n"
        )
        self.assertTrue(sl.is_configured(sl.layout_for(home), text))

    def test_utf8_octal_escapes_and_crlf_and_out_of_range_octal_in_fstab(self) -> None:
        # M32: CRLF endings, multi-byte UTF-8 octal escapes (\303\251 -> é),
        # > \377 not decoded as >255 code points, and invalid UTF-8 escapes ignored.
        home = Path("/sentinel-home/caf\u00e9")
        text = (
            "UUID=0000-1111 /sentinel-home/caf\\303\\251/workspace_files/scratch "
            "apfs rw\r\n"
        )
        self.assertEqual(sl.volume_id_for(sl.layout_for(home), text), "0000-1111")
        # \400 must not decode to U+0100.
        self.assertEqual(sl._decode_fstab_field("\\400"), "\\400")
        # Invalid UTF-8 byte escape returns None and is ignored as a line.
        bad = "UUID=0000-1111 /sentinel-home/\\377/workspace_files/scratch apfs rw\n"
        self.assertIsNone(sl.volume_id_for(sl.layout_for(SENTINEL_HOME), bad))

    def test_not_configured_without_an_entry(self) -> None:
        self.assertIsNone(sl.routed_tmpdir(SENTINEL_HOME, ""))

    def test_a_worktrees_only_fstab_is_not_scratch(self) -> None:
        text = (
            f"UUID=0000-2222 {SENTINEL_HOME}/workspace/.claude/worktrees "
            "apfs rw,nobrowse\n"
        )
        self.assertIsNone(sl.routed_tmpdir(SENTINEL_HOME, text))

    def test_self_contained_with_no_external_fstab_library(self) -> None:
        self.assertFalse(hasattr(sl, "FSTAB_LIB_SRC"))
        self.assertFalse(hasattr(sl, "FSTAB_LIB_MODULE"))
        self.assertFalse(hasattr(sl, "_fstab_library"))

    def test_comments_blanks_and_short_lines_are_ignored(self) -> None:
        text = (
            "\n"
            "   \t  \n"
            "# full-line comment\n"
            "  \t# indented comment\n"
            "UUID=only-one-field\n"
            f"UUID=0000-1111\t{SENTINEL_HOME}/workspace_files/scratch\tapfs\trw\n"
        )
        self.assertEqual(
            sl.volume_id_for(sl.layout_for(SENTINEL_HOME), text), "0000-1111"
        )

    def test_fstab_without_trailing_newline_is_parsed(self) -> None:
        text = f"UUID=0000-1111 {SENTINEL_HOME}/workspace_files/scratch apfs rw"
        self.assertEqual(
            sl.volume_id_for(sl.layout_for(SENTINEL_HOME), text), "0000-1111"
        )

    def test_non_uuid_spec_is_returned_unchanged(self) -> None:
        text = f"/dev/disk3s1 {SENTINEL_HOME}/workspace_files/scratch apfs rw\n"
        self.assertEqual(
            sl.volume_id_for(sl.layout_for(SENTINEL_HOME), text), "/dev/disk3s1"
        )

    def test_lowercase_uuid_prefix_is_stripped(self) -> None:
        text = f"uuid=AbCd-1234 {SENTINEL_HOME}/workspace_files/scratch apfs rw\n"
        self.assertEqual(
            sl.volume_id_for(sl.layout_for(SENTINEL_HOME), text), "AbCd-1234"
        )

    def test_first_matching_line_wins(self) -> None:
        text = (
            f"UUID=FIRST-1111 {SENTINEL_HOME}/workspace_files/scratch apfs rw\n"
            f"UUID=SECOND-2222 {SENTINEL_HOME}/workspace_files/scratch apfs rw\n"
        )
        self.assertEqual(
            sl.volume_id_for(sl.layout_for(SENTINEL_HOME), text), "FIRST-1111"
        )

    def test_nul_escape_in_mount_point_is_ignored(self) -> None:
        text = f"UUID=0000-1111 {SENTINEL_HOME}/workspace_files/scratch\\000 apfs rw\n"
        self.assertIsNone(sl.volume_id_for(sl.layout_for(SENTINEL_HOME), text))

    def test_symlinked_mount_point_matches_resolved_root(self) -> None:
        with tempfile.TemporaryDirectory() as box:
            real_home = Path(box) / "real"
            real_home.mkdir()
            link_home = Path(box) / "link"
            link_home.symlink_to(real_home)
            text = scratch_line(link_home)
            self.assertEqual(
                sl.volume_id_for(sl.layout_for(real_home), text), "0000-1111"
            )

    def test_volume_id_names_the_configured_volume(self) -> None:
        # The id diskutil takes, the UUID= prefix dropped: what a mount fix line names.
        text = scratch_line(SENTINEL_HOME)
        lay = sl.layout_for(SENTINEL_HOME)
        self.assertEqual(sl.volume_id_for(lay, text), "0000-1111")

    def test_volume_id_is_none_when_not_configured(self) -> None:
        self.assertIsNone(sl.volume_id_for(sl.layout_for(SENTINEL_HOME), ""))

    def test_launchd_environment_is_empty_off_the_volume(self) -> None:
        with tempfile.TemporaryDirectory() as box:
            self.assertEqual(
                sl.launchd_environment(Path(box), Path(box) / "no-fstab"), {}
            )

    def test_launchd_environment_reads_nothing_for_no_fstab(self) -> None:
        # None names no fstab: nothing is read, so even a failing reader routes nothing.
        with mock.patch.object(sl, "read_fstab", side_effect=AssertionError("read")):
            self.assertEqual(sl.launchd_environment(SENTINEL_HOME, None), {})

    def test_launchd_environment_names_tmp_when_configured(self) -> None:
        with tempfile.TemporaryDirectory() as box:
            home = Path(box)
            fstab = home / "fstab"
            fstab.write_text(scratch_line(home), encoding="utf-8", newline="\n")
            self.assertEqual(
                sl.launchd_environment(home, fstab),
                {"TMPDIR": str(home / "workspace_files/scratch/tmp")},
            )

    def test_launchd_environment_defaults_to_the_home_folder(self) -> None:
        with tempfile.TemporaryDirectory() as box:
            home = Path(box)
            fstab = home / "fstab"
            fstab.write_text(scratch_line(home), encoding="utf-8", newline="\n")
            with mock.patch.object(sl.Path, "home", return_value=home):
                self.assertEqual(
                    sl.launchd_environment(fstab=fstab),
                    {"TMPDIR": str(sl.layout_for(home).tmp)},
                )

    def test_tmpdir_has_no_trailing_slash(self) -> None:
        # Templates are written "${TMPDIR%/}/name.XXXXXX", but a value without the slash
        # keeps every naive join correct too.
        with tempfile.TemporaryDirectory() as box:
            home = Path(box)
            fstab = home / "fstab"
            # A trailing slash on the fstab's mount point must not leak into the value.
            fstab.write_text(
                f"UUID=0000-1111 {home}/workspace_files/scratch/ apfs rw\n",
                encoding="utf-8",
                newline="\n",
            )
            value = sl.launchd_environment(home, fstab)["TMPDIR"]
            self.assertFalse(value.endswith(("/", os.sep)))
            self.assertEqual(value, str(home / "workspace_files" / "scratch" / "tmp"))


class ReadFstabTests(unittest.TestCase):
    """read_fstab returns the text, or "" when there is nothing readable."""

    def test_reads_the_text(self) -> None:
        with tempfile.TemporaryDirectory() as box:
            fstab = Path(box) / "fstab"
            fstab.write_text("# a comment\n", encoding="utf-8", newline="\n")
            self.assertEqual(sl.read_fstab(fstab), "# a comment\n")

    def test_an_absent_fstab_reads_as_empty(self) -> None:
        with tempfile.TemporaryDirectory() as box:
            self.assertEqual(sl.read_fstab(Path(box) / "absent"), "")

    def test_an_unreadable_fstab_reads_as_empty(self) -> None:
        with tempfile.TemporaryDirectory() as box:
            # A directory raises IsADirectoryError, an OSError, on read.
            self.assertEqual(sl.read_fstab(Path(box)), "")

    def test_a_non_utf8_fstab_reads_as_empty(self) -> None:
        # A parse failure reads as not configured, so a file that does not decode is "".
        with tempfile.TemporaryDirectory() as box:
            fstab = Path(box) / "fstab"
            fstab.write_bytes(b"UUID=0000-1111 /\xff\xfe apfs rw\n")
            self.assertEqual(sl.read_fstab(fstab), "")


class AdoptRoutedTmpdirTests(unittest.TestCase):
    """adopt_routed_tmpdir routes TMPDIR only when configured, mounted and present."""

    def setUp(self) -> None:
        box = tempfile.TemporaryDirectory()
        self.addCleanup(box.cleanup)
        self.home = Path(box.name)
        self.layout = sl.layout_for(self.home)
        self.fstab = self.home / "fstab"
        self.fstab.write_text(scratch_line(self.home), encoding="utf-8", newline="\n")
        self.layout.tmp.mkdir(parents=True)
        if os.name != "nt":
            self.layout.tmp.chmod(0o700)

    def mounted(self, path: Path) -> bool:
        """A stand-in for os.path.ismount: only the scratch root is a mount point."""
        return path == self.layout.root

    def adopt(self, environ: dict[str, str]) -> Path | None:
        """Run adopt_routed_tmpdir against this test's home, fstab and fake mount."""
        return sl.adopt_routed_tmpdir(
            environ, home=self.home, fstab=self.fstab, is_mount=self.mounted
        )

    def test_configured_mounted_and_present_routes(self) -> None:
        environ = {"TMPDIR": "/sentinel-tmp/"}
        self.assertEqual(self.adopt(environ), self.layout.tmp)
        self.assertEqual(environ, {"TMPDIR": str(self.layout.tmp)})

    def test_not_configured_changes_nothing(self) -> None:
        self.fstab.write_text("", encoding="utf-8", newline="\n")
        environ = {"TMPDIR": "/sentinel-tmp/"}
        self.assertIsNone(self.adopt(environ))
        self.assertEqual(environ, {"TMPDIR": "/sentinel-tmp/"})

    def test_not_mounted_changes_nothing(self) -> None:
        environ: dict[str, str] = {}
        result = sl.adopt_routed_tmpdir(
            environ, home=self.home, fstab=self.fstab, is_mount=lambda _p: False
        )
        self.assertIsNone(result)
        self.assertEqual(environ, {})

    def test_a_missing_tmp_zone_changes_nothing(self) -> None:
        self.layout.tmp.rmdir()
        environ: dict[str, str] = {}
        self.assertIsNone(self.adopt(environ))
        self.assertEqual(environ, {})

    def test_a_tmp_zone_that_is_a_file_changes_nothing(self) -> None:
        self.layout.tmp.rmdir()
        self.layout.tmp.write_text("", encoding="utf-8", newline="\n")
        environ: dict[str, str] = {}
        self.assertIsNone(self.adopt(environ))
        self.assertEqual(environ, {})

    def test_is_mount_raising_reads_as_not_routed(self) -> None:
        def broken(_path: Path) -> bool:
            raise PermissionError("denied")

        environ: dict[str, str] = {}
        result = sl.adopt_routed_tmpdir(
            environ, home=self.home, fstab=self.fstab, is_mount=broken
        )
        self.assertIsNone(result)
        self.assertEqual(environ, {})

    def test_is_dir_raising_reads_as_not_routed(self) -> None:
        environ: dict[str, str] = {}
        with mock.patch.object(sl.Path, "lstat", side_effect=OSError("io")):
            self.assertIsNone(self.adopt(environ))
        self.assertEqual(environ, {})

    def test_an_already_routed_tmpdir_is_left_unchanged(self) -> None:
        inner = self.layout.tmp / "session-a"
        environ = {"TMPDIR": f"{inner}/"}
        self.assertEqual(self.adopt(environ), inner)
        self.assertEqual(environ, {"TMPDIR": f"{inner}/"})

    def test_a_tmpdir_at_the_root_counts_as_routed(self) -> None:
        environ = {"TMPDIR": str(self.layout.root)}
        self.assertEqual(self.adopt(environ), self.layout.root)
        self.assertEqual(environ, {"TMPDIR": str(self.layout.root)})

    def test_a_sibling_of_the_root_is_not_routed(self) -> None:
        # A prefix match on the string would wrongly accept "scratch-other".
        sibling = f"{self.layout.root}-other/tmp"
        environ = {"TMPDIR": sibling}
        self.assertEqual(self.adopt(environ), self.layout.tmp)
        self.assertEqual(environ, {"TMPDIR": str(self.layout.tmp)})

    def test_a_tmpdir_that_climbs_out_of_the_root_is_not_routed(self) -> None:
        # Lexically under the root, but ".." leaves it: normalized, it is elsewhere.
        escaped = f"{self.layout.root}/../elsewhere"
        environ = {"TMPDIR": escaped}
        self.assertEqual(self.adopt(environ), self.layout.tmp)
        self.assertEqual(environ, {"TMPDIR": str(self.layout.tmp)})

    def test_symlinked_or_unsafe_tmp_zone_is_refused(self) -> None:
        # M32: layout.tmp must be a real directory owned by current UID with safe mode.
        if sys.platform == "win32":
            self.skipTest("symlinks and POSIX modes need a POSIX host")
        outside = self.home / "outside"
        outside.mkdir(mode=0o700)
        self.layout.tmp.rmdir()
        self.layout.tmp.symlink_to(outside)
        environ: dict[str, str] = {}
        self.assertIsNone(self.adopt(environ))
        self.assertEqual(environ, {})

        self.layout.tmp.unlink()
        self.layout.tmp.mkdir(mode=0o777)
        self.layout.tmp.chmod(0o777)
        self.assertIsNone(self.adopt(environ))
        self.assertEqual(environ, {})

        self.layout.tmp.chmod(0o700)
        with mock.patch.object(os, "geteuid", return_value=os.geteuid() + 1):
            self.assertIsNone(self.adopt(environ))
        self.assertEqual(environ, {})

    def test_windows_safe_tmp_dir_accepts_a_real_directory(self) -> None:
        with mock.patch.object(sys, "platform", "win32"):
            self.assertTrue(sl._is_safe_tmp_dir(self.layout.tmp))

    @unittest.skipIf(os.name == "nt", "symlinks need a privilege on Windows")
    def test_already_routed_resolves_symlinks_normalizes_root_and_rejects_nuls(
        self,
    ) -> None:
        # M32: _already_routed must reject NULs, reject symlinks escaping root,
        # and normalize layout.root.
        self.assertIsNone(sl._already_routed(self.layout, f"{self.layout.tmp}\x00"))
        outside = self.home / "outside"
        outside.mkdir()
        escape_link = self.layout.tmp / "escape"
        escape_link.symlink_to(outside)
        self.assertIsNone(sl._already_routed(self.layout, str(escape_link)))
        unnormalized = sl.Layout(
            root=Path(f"{self.layout.root}/./sub/.."),
            tmp=self.layout.tmp,
            work=self.layout.work,
        )
        self.assertEqual(
            sl._already_routed(unnormalized, str(self.layout.tmp)), self.layout.tmp
        )

    def test_an_injected_environ_leaves_tempfile_untouched(self) -> None:
        with mock.patch.object(tempfile, "tempdir", "/sentinel-cached"):
            self.assertEqual(self.adopt({}), self.layout.tmp)
            self.assertEqual(tempfile.tempdir, "/sentinel-cached")

    def test_the_process_environ_resets_the_tempfile_cache(self) -> None:
        # The one test that touches os.environ: patch.dict and patch.object restore both.
        with (
            mock.patch.dict(os.environ, {"TMPDIR": "/sentinel-tmp/"}),
            mock.patch.object(tempfile, "tempdir", "/sentinel-cached"),
            mock.patch.object(sl.Path, "home", return_value=self.home),
        ):
            result = sl.adopt_routed_tmpdir(fstab=self.fstab, is_mount=self.mounted)
            self.assertEqual(result, self.layout.tmp)
            self.assertEqual(os.environ["TMPDIR"], str(self.layout.tmp))
            self.assertIsNone(tempfile.tempdir)


if __name__ == "__main__":
    unittest.main()
