"""The export's shape: listensmith alone, its folders at the root, the Scrobbler absent.

`project_export` ships this project with its own folders (`icons/`, `live/`, `monitor/`,
`relay/`) directly under the export root, beside `listensmith.py`, and without the
Scrobbler's project. The tool must find that root, write and judge each listensmith
output there, and skip the Scrobbler's, so the exported suite passes as this one does.
"""

from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

import _ic_fixtures  # noqa: F401 - src/ and this tool's folder on sys.path
import ic_art
import ic_outputs
from _ic_fixtures import RecordingRun

import icons  # on sys.path once _ic_fixtures is imported

#: The project's front module, which marks an export's root.
_FRONT = "listensmith.py"
#: The outputs of the other projects, the Scrobbler's two and lyricsmith's and tagsmith's
#: three each, which an export of listensmith does not hold.
_OTHERS = [
    "projects/apple_music_toolbox/scrobbler/icon/app-icon.svg",
    "projects/apple_music_toolbox/scrobbler/icon/app-icon-small.svg",
    "projects/lyricsmith/dock/icon/app-icon.svg",
    "projects/lyricsmith/dock/icon/app-icon-small.svg",
    "projects/tagsmith/dock/icon/app-icon.svg",
    "projects/tagsmith/dock/icon/app-icon-small.svg",
    "projects/albumsmith/dock/icon/app-icon.svg",
    "projects/albumsmith/dock/icon/app-icon-small.svg",
    "projects/lyricsmith/dock/icon/menu-icon.svg",
    "projects/tagsmith/dock/icon/menu-icon.svg",
    "projects/albumsmith/dock/icon/menu-icon.svg",
]


class ExportCase(unittest.TestCase):
    """A temporary export root: the front module and the project's own folders."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        (self.root / _FRONT).touch()
        for folder in ("icons", "live", "monitor", "relay"):
            (self.root / folder).mkdir()
        self.recorder = RecordingRun()


class ExportRootTest(ExportCase):
    def test_the_export_root_is_found(self) -> None:
        start = self.root / "icons" / "tests" / "test_x.py"
        self.assertEqual(self.root, ic_outputs.find_root(start))

    def test_both_shapes_are_tree_roots_and_nothing_else_is(self) -> None:
        self.assertTrue(ic_outputs.is_tree_root(self.root))
        self.assertFalse(ic_outputs.is_tree_root(self.root / "live"))
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "projects" / "listensmith").mkdir(parents=True)
            self.assertTrue(ic_outputs.is_tree_root(Path(tmp)))

    def test_the_repository_wins_over_the_project_folder_inside_it(self) -> None:
        # The project folder in the repository also holds the front module, so a
        # repository's own project folder is passed over and the repository wins.
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp).resolve()
            project = repo / "projects" / "listensmith"
            (project / "icons" / "tests").mkdir(parents=True)
            (project / _FRONT).touch()
            start = project / "icons" / "tests" / "test_x.py"
            self.assertEqual(repo, ic_outputs.find_root(start))

    def test_an_export_inside_a_repository_is_its_own_root(self) -> None:
        # An export written inside a checkout (an --out under a worktree, say) must
        # judge its own files, never the enclosing repository's.
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp).resolve()
            (repo / "projects" / "listensmith").mkdir(parents=True)
            export = repo / "scratch" / "export"
            (export / "icons" / "tests").mkdir(parents=True)
            (export / _FRONT).touch()
            start = export / "icons" / "tests" / "test_x.py"
            self.assertEqual(export, ic_outputs.find_root(start))


class ExportWriteTest(ExportCase):
    def test_each_listensmith_output_lands_under_the_export_root(self) -> None:
        ic_outputs.write_all(self.root, run=self.recorder)
        favicon = (self.root / "live" / "icon.svg").read_text(encoding="utf-8")
        self.assertEqual(ic_art.favicon_svg(), favicon)
        self.assertTrue((self.root / "live" / "apple-touch-icon.png").is_file())
        self.assertTrue((self.root / "relay" / "icon" / "app-icon-small.svg").is_file())
        self.assertTrue(
            (self.root / "monitor" / "icon" / "launcher-icon-small.svg").is_file()
        )
        self.assertFalse((self.root / "projects").exists())

    def test_the_scrobbler_is_skipped_and_the_rest_is_current(self) -> None:
        ic_outputs.write_manifest(
            self.root, ic_outputs.write_all(self.root, run=self.recorder)
        )
        self.assertTrue((self.root / "icons" / "png-sources.json").is_file())
        self.assertEqual(_OTHERS, ic_outputs.skipped(self.root))
        manifest = ic_outputs.read_manifest(self.root)
        self.assertEqual([], ic_outputs.stale(self.root, manifest))

    def test_the_cli_writes_and_checks_an_export(self) -> None:
        for mode in ("write", "check"):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                code = icons.main(
                    ["--mode", mode, "--root", str(self.root)], run=self.recorder
                )
            self.assertEqual(icons.EXIT_OK, code, out.getvalue())
        self.assertIn("icons: 12 current, 0 stale, 11 skipped", out.getvalue())
