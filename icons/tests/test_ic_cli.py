"""The icons command line: each mode, each exit code, and `--help`."""

from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

import _ic_fixtures
import ic_outputs
from _ic_fixtures import RecordingRun

import icons  # on sys.path once _ic_fixtures is imported

#: The Scrobbler's project, the one target outside listensmith.
_SCROBBLER_PROJECT = "projects/apple_music_toolbox"


class CliCase(unittest.TestCase):
    """A temporary root holding every target's folder, and a captured run of `main`."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for path in [*ic_outputs.svg_targets(), ic_outputs.MANIFEST]:
            (self.root / path).parent.mkdir(parents=True, exist_ok=True)
        self.recorder = RecordingRun()

    def main(self, *argv: str, run: RecordingRun | None = None) -> tuple[int, str, str]:
        """Run `main` on this root; return its exit code, stdout and stderr."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = icons.main(
                [*argv, "--root", str(self.root)],
                run=self.recorder if run is None else run,
            )
        return code, out.getvalue(), err.getvalue()


class WriteModeTest(CliCase):
    def test_write_writes_every_output_and_the_manifest(self) -> None:
        code, out, _ = self.main("--mode", "write")
        self.assertEqual(icons.EXIT_OK, code)
        manifest = ic_outputs.read_manifest(self.root)
        self.assertEqual([], ic_outputs.stale(self.root, manifest))
        self.assertIn(f"wrote: {ic_outputs.PNG_TARGET}", out)
        self.assertIn("icons: wrote 23, skipped 0", out)

    def test_write_names_each_skipped_target(self) -> None:
        (self.root / _SCROBBLER_PROJECT / "scrobbler" / "icon").rmdir()
        (self.root / _SCROBBLER_PROJECT / "scrobbler").rmdir()
        (self.root / _SCROBBLER_PROJECT).rmdir()
        code, out, _ = self.main("--mode", "write")
        self.assertEqual(icons.EXIT_OK, code)
        self.assertEqual(2, out.count(f"skipped: {_SCROBBLER_PROJECT}/"))
        self.assertIn(f"({_SCROBBLER_PROJECT} is absent from this tree)", out)
        self.assertIn("icons: wrote 21, skipped 2", out)

    def test_inkscape_failing_cannot_write(self) -> None:
        code, _, err = self.main("--mode", "write", run=RecordingRun(exit_code=1))
        self.assertEqual(icons.EXIT_CANNOT, code)
        self.assertIn("ERROR: inkscape failed: exit 1", err)
        self.assertFalse((self.root / ic_outputs.MANIFEST).exists())

    def test_an_unknown_critical_chunk_cannot_write(self) -> None:
        odd = _ic_fixtures.tiny_png(_ic_fixtures.png_chunk(b"ZZZZ", b"data"))
        code, _, err = self.main("--mode", "write", run=RecordingRun(output=odd))
        self.assertEqual(icons.EXIT_CANNOT, code)
        self.assertIn("ERROR: inkscape wrote not a PNG: unknown critical chunk", err)
        self.assertFalse((self.root / ic_outputs.MANIFEST).exists())

    def test_an_invalid_chunk_type_cannot_write(self) -> None:
        odd = _ic_fixtures.tiny_png(_ic_fixtures.png_chunk(b"1abc", b"data"))
        code, _, err = self.main("--mode", "write", run=RecordingRun(output=odd))
        self.assertEqual(icons.EXIT_CANNOT, code)
        self.assertIn("ERROR: inkscape wrote not a PNG: invalid chunk type", err)
        self.assertFalse((self.root / ic_outputs.MANIFEST).exists())


class CheckModeTest(CliCase):
    def test_current_outputs_pass(self) -> None:
        self.main("--mode", "write")
        code, out, _ = self.main("--mode", "check")
        self.assertEqual(icons.EXIT_OK, code)
        self.assertIn("icons: 23 current, 0 stale, 0 skipped", out)
        self.assertEqual([], self.recorder.calls[1:], "check never renders")

    def test_stale_outputs_are_named(self) -> None:
        code, out, _ = self.main("--mode", "check")
        self.assertEqual(icons.EXIT_STALE, code)
        self.assertIn(f"stale: {ic_outputs.PNG_TARGET}", out)
        self.assertIn("icons: 0 current, 23 stale, 0 skipped", out)
        self.assertIn("--mode write", out)

    def test_an_unreadable_manifest_cannot_judge(self) -> None:
        (self.root / ic_outputs.MANIFEST).write_text(
            "not json", encoding="utf-8", newline="\n"
        )
        code, _, err = self.main("--mode", "check")
        self.assertEqual(icons.EXIT_CANNOT, code)
        self.assertIn(f"ERROR: {ic_outputs.MANIFEST}", err)


class RootTest(unittest.TestCase):
    def test_no_root_cannot_judge(self) -> None:
        err = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stderr(err):
            code = icons.main(["--mode", "check", "--root", tmp], run=RecordingRun())
        self.assertEqual(icons.EXIT_CANNOT, code)
        self.assertIn("ERROR: no projects/listensmith", err.getvalue())

    def test_left_out_the_root_is_this_tree_and_its_outputs_are_current(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = icons.main(["--mode", "check"], run=RecordingRun())
        self.assertEqual(icons.EXIT_OK, code, out.getvalue())

    def test_the_default_root_is_found_from_this_file(self) -> None:
        self.assertEqual(
            ic_outputs.find_root(Path(icons.__file__)), icons.default_root()
        )


class HelpTest(unittest.TestCase):
    def test_help_names_itself_the_modes_the_default_root_and_inkscape(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as stop:
            icons.main(["--help"], prog="invented", run=RecordingRun())
        self.assertEqual(0, stop.exception.code)
        text = " ".join(out.getvalue().split())
        self.assertIn("usage: invented", text)
        self.assertIn("{write,check}", text)
        self.assertIn("found upward from this file", text)
        self.assertIn("Inkscape", text)
        self.assertIn("$INKSCAPE", text)

    def test_the_role_folder_is_the_fixtures_parent(self) -> None:
        self.assertEqual(_ic_fixtures.ROLE, Path(icons.__file__).resolve().parent)
