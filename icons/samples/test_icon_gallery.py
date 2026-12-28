"""The gallery holds what `icon_gallery.md` says: every drawing, and a page naming each."""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

_SAMPLES = Path(__file__).resolve().parent
sys.path.insert(0, str(_SAMPLES))

import icon_gallery  # noqa: E402 - the sample, beside this file
import ic_art  # noqa: E402 - on sys.path once icon_gallery is imported
import ic_menu  # noqa: E402 - on sys.path once icon_gallery is imported


class IconGalleryTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name) / "gallery"
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            self.assertEqual(0, icon_gallery.main(["--out", str(self.out)]))
        self.printed = printed.getvalue()

    def test_every_app_has_a_full_and_a_small_drawing(self) -> None:
        for app in ic_art.APPS:
            full = (self.out / f"{app}.svg").read_text(encoding="utf-8")
            self.assertEqual(ic_art.app_icon_svg(app, small=False), full)
            self.assertTrue((self.out / f"{app}-small.svg").is_file())

    def test_each_menu_icon_is_drawn(self) -> None:
        for app in ic_art.UNBADGED_APPS:
            menu = (self.out / f"{app}-menu-icon.svg").read_text(encoding="utf-8")
            self.assertEqual(ic_menu.menu_icon_svg(app), menu)

    def test_the_page_shows_every_drawing_and_is_named(self) -> None:
        page = (self.out / icon_gallery.INDEX).read_text(encoding="utf-8")
        for name in icon_gallery.drawings():
            self.assertIn(f'src="{name}"', page)
        self.assertIn(str(self.out / icon_gallery.INDEX), self.printed)

    def test_the_page_shows_each_drawing_at_every_size(self) -> None:
        page = icon_gallery.index_page(["a.svg"])
        for side in icon_gallery.SIZES:
            self.assertIn(f'width="{side}"', page)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
