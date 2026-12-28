"""The committed outputs: where each goes, whether each is current, and the PNG's strip."""

from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path

import _ic_fixtures  # also puts src/ on sys.path
import _ic_fuzz_profile  # noqa: F401 - loads the deterministic profile before @given
import ic_art
import ic_menu
import ic_outputs
from _ic_fixtures import RecordingRun, png_chunk, tiny_png
from hypothesis import given
from hypothesis import strategies as st

#: The favicon's committed path, the one SVG the page serves.
_FAVICON = "projects/listensmith/live/icon.svg"
#: The Scrobbler's project, the one target outside listensmith.
_SCROBBLER_PROJECT = "projects/apple_music_toolbox"


class TempRootCase(unittest.TestCase):
    """A temporary repository root holding every target's project folder."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for path in ic_outputs.svg_targets():
            (self.root / path).parent.mkdir(parents=True, exist_ok=True)
        self.recorder = RecordingRun()


class TargetsTest(unittest.TestCase):
    def test_every_app_has_a_full_and_a_small_svg(self) -> None:
        targets = ic_outputs.svg_targets()
        for folder in (
            "projects/listensmith/monitor",
            "projects/listensmith/relay",
            "projects/listensmith/podcasts_adapter",
            "projects/listensmith/tray",
            "projects/apple_music_toolbox/scrobbler",
        ):
            self.assertIn(f"{folder}/icon/app-icon.svg", targets)
            self.assertIn(f"{folder}/icon/app-icon-small.svg", targets)
        self.assertIn("projects/listensmith/monitor/icon/launcher-icon.svg", targets)
        self.assertIn(
            "projects/listensmith/monitor/icon/launcher-icon-small.svg", targets
        )
        self.assertEqual(ic_art.favicon_svg(), targets[_FAVICON])

    def test_lyricsmith_has_its_app_icon_at_both_details_and_its_menu_icon(
        self,
    ) -> None:
        targets = ic_outputs.svg_targets()
        folder = "projects/lyricsmith/dock/icon"
        self.assertEqual(
            ic_art.app_icon_svg("lyricsmith", small=False),
            targets[f"{folder}/app-icon.svg"],
        )
        self.assertEqual(
            ic_art.app_icon_svg("lyricsmith", small=True),
            targets[f"{folder}/app-icon-small.svg"],
        )
        self.assertEqual(
            ic_menu.menu_icon_svg("lyricsmith"), targets[f"{folder}/menu-icon.svg"]
        )

    def test_tagsmith_has_its_app_icon_at_both_details_and_its_menu_icon(
        self,
    ) -> None:
        targets = ic_outputs.svg_targets()
        folder = "projects/tagsmith/dock/icon"
        self.assertEqual(
            ic_art.app_icon_svg("tagsmith", small=False),
            targets[f"{folder}/app-icon.svg"],
        )
        self.assertEqual(
            ic_art.app_icon_svg("tagsmith", small=True),
            targets[f"{folder}/app-icon-small.svg"],
        )
        self.assertEqual(
            ic_menu.menu_icon_svg("tagsmith"), targets[f"{folder}/menu-icon.svg"]
        )

    def test_albumsmith_has_its_app_icon_at_both_details_and_its_menu_icon(
        self,
    ) -> None:
        targets = ic_outputs.svg_targets()
        folder = "projects/albumsmith/dock/icon"
        self.assertEqual(
            ic_art.app_icon_svg("albumsmith", small=False),
            targets[f"{folder}/app-icon.svg"],
        )
        self.assertEqual(
            ic_art.app_icon_svg("albumsmith", small=True),
            targets[f"{folder}/app-icon-small.svg"],
        )
        self.assertEqual(
            ic_menu.menu_icon_svg("albumsmith"), targets[f"{folder}/menu-icon.svg"]
        )

    def test_the_small_svg_holds_the_small_art(self) -> None:
        targets = ic_outputs.svg_targets()
        small = targets["projects/listensmith/relay/icon/app-icon-small.svg"]
        self.assertEqual(ic_art.app_icon_svg("relay", small=True), small)
        launcher_small = targets[
            "projects/listensmith/monitor/icon/launcher-icon-small.svg"
        ]
        self.assertEqual(ic_art.app_icon_svg("launcher", small=True), launcher_small)


class WriteAndCheckTest(TempRootCase):
    def test_written_outputs_are_current(self) -> None:
        manifest = ic_outputs.write_all(self.root, run=self.recorder)
        self.assertEqual([], ic_outputs.stale(self.root, manifest))
        self.assertEqual(1, len(self.recorder.calls))
        self.assertIn(f"--export-width={ic_outputs.PNG_PX}", self.recorder.calls[0])
        self.assertIn(f"--export-height={ic_outputs.PNG_PX}", self.recorder.calls[0])

    def test_inkscape_never_writes_into_the_tree(self) -> None:
        ic_outputs.write_all(self.root, run=self.recorder)
        target = next(
            a for a in self.recorder.calls[0] if a.startswith("--export-filename=")
        )
        self.assertNotIn(str(self.root), target)

    def test_the_manifest_records_the_home_icons_source(self) -> None:
        manifest = ic_outputs.write_all(self.root, run=self.recorder)
        expected = hashlib.sha256(ic_art.home_icon_svg().encode("utf-8")).hexdigest()
        self.assertEqual({ic_outputs.PNG_TARGET: expected}, manifest)

    def test_the_committed_png_carries_no_text_metadata(self) -> None:
        ic_outputs.write_all(self.root, run=self.recorder)
        written = (self.root / ic_outputs.PNG_TARGET).read_bytes()
        self.assertNotIn(b"tEXt", written)
        self.assertNotIn(b"inkscape", written)
        self.assertEqual(tiny_png(), written)

    def test_an_edited_svg_is_stale(self) -> None:
        manifest = ic_outputs.write_all(self.root, run=self.recorder)
        (self.root / _FAVICON).write_text("<svg/>", encoding="utf-8", newline="\n")
        self.assertEqual([_FAVICON], ic_outputs.stale(self.root, manifest))

    def test_a_missing_svg_is_stale(self) -> None:
        manifest = ic_outputs.write_all(self.root, run=self.recorder)
        (self.root / _FAVICON).unlink()
        self.assertEqual([_FAVICON], ic_outputs.stale(self.root, manifest))

    def test_a_png_from_an_older_source_is_stale(self) -> None:
        ic_outputs.write_all(self.root, run=self.recorder)
        old = {ic_outputs.PNG_TARGET: hashlib.sha256(b"an older drawing").hexdigest()}
        self.assertEqual([ic_outputs.PNG_TARGET], ic_outputs.stale(self.root, old))

    def test_a_missing_png_is_stale(self) -> None:
        manifest = ic_outputs.write_all(self.root, run=self.recorder)
        (self.root / ic_outputs.PNG_TARGET).unlink()
        self.assertEqual([ic_outputs.PNG_TARGET], ic_outputs.stale(self.root, manifest))

    def test_a_target_whose_project_is_absent_is_skipped_not_stale(self) -> None:
        manifest = ic_outputs.write_all(self.root, run=self.recorder)
        scrobbler = self.root / _SCROBBLER_PROJECT / "scrobbler"
        for name in ("app-icon.svg", "app-icon-small.svg"):
            (scrobbler / "icon" / name).unlink()
        (scrobbler / "icon").rmdir()
        scrobbler.rmdir()
        (self.root / _SCROBBLER_PROJECT).rmdir()
        self.assertEqual([], ic_outputs.stale(self.root, manifest))
        self.assertEqual(2, len(ic_outputs.skipped(self.root)))

    def test_write_leaves_an_absent_project_absent(self) -> None:
        (self.root / _SCROBBLER_PROJECT / "scrobbler" / "icon").rmdir()
        (self.root / _SCROBBLER_PROJECT / "scrobbler").rmdir()
        (self.root / _SCROBBLER_PROJECT).rmdir()
        ic_outputs.write_all(self.root, run=self.recorder)
        self.assertFalse((self.root / _SCROBBLER_PROJECT).exists())

    def test_a_full_tree_skips_nothing(self) -> None:
        self.assertEqual([], ic_outputs.skipped(self.root))


class RenderFailureTest(TempRootCase):
    def test_inkscape_failing_raises(self) -> None:
        with self.assertRaisesRegex(ic_outputs.RenderError, "exit 1"):
            ic_outputs.write_all(self.root, run=RecordingRun(exit_code=1))
        self.assertFalse((self.root / ic_outputs.PNG_TARGET).exists())

    def test_inkscape_writing_nothing_raises(self) -> None:
        with self.assertRaisesRegex(ic_outputs.RenderError, "no PNG"):
            ic_outputs.write_all(self.root, run=RecordingRun(output=None))

    def test_inkscape_writing_a_broken_png_raises(self) -> None:
        with self.assertRaisesRegex(ic_outputs.RenderError, "not a PNG"):
            ic_outputs.write_all(self.root, run=RecordingRun(output=b"\x89PNG broken"))

    def test_inkscape_writing_an_unknown_critical_chunk_raises(self) -> None:
        odd = tiny_png(png_chunk(b"ZZZZ", b"data"))
        with self.assertRaisesRegex(ic_outputs.RenderError, "unknown critical chunk"):
            ic_outputs.write_all(self.root, run=RecordingRun(output=odd))
        self.assertFalse((self.root / ic_outputs.PNG_TARGET).exists())

    def test_an_oversized_png_raises(self) -> None:
        huge = b"\x00" * (ic_outputs.MAX_PNG_BYTES + 1)
        with self.assertRaisesRegex(ic_outputs.RenderError, "larger than"):
            ic_outputs.write_all(self.root, run=RecordingRun(output=huge))

    def test_inkscape_missing_raises(self) -> None:
        def absent(
            argv: Sequence[str], *, cwd: Path, timeout: float
        ) -> subprocess.CompletedProcess[str]:
            raise FileNotFoundError(argv[0])

        with self.assertRaisesRegex(ic_outputs.RenderError, "could not run"):
            ic_outputs.write_all(self.root, run=absent)


class StripTest(unittest.TestCase):
    def test_text_and_time_chunks_are_dropped(self) -> None:
        dirty = tiny_png(
            png_chunk(b"tEXt", _ic_fixtures.SOFTWARE_TEXT),
            png_chunk(b"tIME", b"\x07\xea\x0b\x18\x00\x00\x00"),
            png_chunk(b"pHYs", b"\x00\x00\x04\x96\x00\x00\x04\x96\x01"),
        )
        self.assertEqual(tiny_png(), ic_outputs.strip_png_metadata(dirty))

    def test_color_chunks_are_kept(self) -> None:
        clean = tiny_png(
            png_chunk(b"sRGB", b"\x00"), png_chunk(b"gAMA", b"\x00\x00\xb1\x8f")
        )
        self.assertEqual(clean, ic_outputs.strip_png_metadata(clean))

    def test_a_wrong_signature_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "signature"):
            ic_outputs.strip_png_metadata(b"GIF89a" + tiny_png()[6:])

    def test_a_truncated_chunk_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "truncated"):
            ic_outputs.strip_png_metadata(tiny_png()[:20])

    def test_a_png_without_its_end_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "IEND"):
            ic_outputs.strip_png_metadata(tiny_png()[:-12])

    def test_bytes_after_the_end_are_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "after IEND"):
            ic_outputs.strip_png_metadata(tiny_png() + b"trailing")

    def test_an_unknown_critical_chunk_is_refused(self) -> None:
        # An uppercase first letter marks a chunk a decoder must understand: dropping
        # it would commit a different, likely corrupt, image rather than a stripped one.
        with self.assertRaisesRegex(ValueError, "unknown critical chunk"):
            ic_outputs.strip_png_metadata(tiny_png(png_chunk(b"ZZZZ", b"data")))

    def test_a_chunk_type_that_is_not_four_ascii_letters_is_refused(self) -> None:
        # Neither critical nor ancillary can be read from a type outside A-Z and a-z,
        # so such a chunk is refused rather than guessed ancillary and dropped.
        for kind in (b"\x00ZZZ", b"1abc", b"ab-c", b"\xc3\xa9bc"):
            with self.subTest(kind=kind):
                odd = tiny_png(png_chunk(kind, b"data"))
                with self.assertRaisesRegex(ValueError, "invalid chunk type"):
                    ic_outputs.strip_png_metadata(odd)

    def test_an_unknown_ancillary_chunk_is_dropped(self) -> None:
        dirty = tiny_png(png_chunk(b"zzzZ", b"data"))
        self.assertEqual(tiny_png(), ic_outputs.strip_png_metadata(dirty))


class StripPropertyTest(unittest.TestCase):
    @given(st.binary(max_size=256))
    def test_fuzz_strip_png_metadata(self, tail: bytes) -> None:
        # Any input either is refused with ValueError or comes back as a PNG that
        # strips to itself: the strip never crashes and never leaves metadata behind.
        for data in (tail, _ic_fixtures.PNG_SIGNATURE + tail, tiny_png()[:33] + tail):
            try:
                stripped = ic_outputs.strip_png_metadata(data)
            except ValueError:
                continue
            self.assertTrue(stripped.startswith(_ic_fixtures.PNG_SIGNATURE))
            self.assertEqual(stripped, ic_outputs.strip_png_metadata(stripped))


class ManifestTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / ic_outputs.MANIFEST).parent.mkdir(parents=True)

    def test_a_written_manifest_reads_back(self) -> None:
        manifest = {ic_outputs.PNG_TARGET: "0" * 64}
        ic_outputs.write_manifest(self.root, manifest)
        self.assertEqual(manifest, ic_outputs.read_manifest(self.root))
        self.assertTrue((self.root / ic_outputs.MANIFEST).read_text().endswith("}\n"))

    def test_a_missing_manifest_is_empty(self) -> None:
        self.assertEqual({}, ic_outputs.read_manifest(self.root))

    def test_a_malformed_manifest_is_refused(self) -> None:
        for text in ("not json", "[]", json.dumps({"a": 1})):
            with self.subTest(text=text):
                (self.root / ic_outputs.MANIFEST).write_text(
                    text, encoding="utf-8", newline="\n"
                )
                with self.assertRaises(ic_outputs.ManifestError):
                    ic_outputs.read_manifest(self.root)

    def test_an_unreadable_manifest_is_refused(self) -> None:
        (self.root / ic_outputs.MANIFEST).mkdir()
        with self.assertRaises(ic_outputs.ManifestError):
            ic_outputs.read_manifest(self.root)


class FindRootTest(unittest.TestCase):
    def test_the_root_is_the_folder_holding_the_project(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            deep = root / "projects" / "listensmith" / "icons" / "tests"
            deep.mkdir(parents=True)
            self.assertEqual(root, ic_outputs.find_root(deep / "test_x.py"))

    def test_no_root_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ic_outputs.RootNotFound):
                ic_outputs.find_root(Path(tmp) / "nowhere.py")


class RealTreeTest(unittest.TestCase):
    def test_the_committed_outputs_are_current(self) -> None:
        root = ic_outputs.find_root(Path(__file__))
        manifest = ic_outputs.read_manifest(root)
        self.assertEqual(
            [],
            ic_outputs.stale(root, manifest),
            "run icons.py --mode write and commit what it writes",
        )
