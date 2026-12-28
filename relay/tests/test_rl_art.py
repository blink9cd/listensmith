"""Tests for rl_art: the art order, the folder cover and the held linernotes cover."""

from __future__ import annotations

import errno
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

import _rl_fixtures
import ln_cache
import ln_names
import ln_paths
import rl_art
import rl_tags
from rl_types import Art


ARTIST, ALBUM = _rl_fixtures.ARTIST, _rl_fixtures.ALBUM
JPEG = Art(_rl_fixtures.tiny_jpeg(), "image/jpeg")
PNG = Art(_rl_fixtures.tiny_png(), "image/png")
WEBP = Art(
    b"RIFF\x1a\x00\x00\x00WEBPVP8 \x0e\x00\x00\x00\x00\x00\x00\x00", "image/webp"
)
GIF = b"GIF89a\x01\x00\x01\x00\x00\x00\x00;"
#: An invented catalog ID, digits only as linernotes' cover key wants.
CATALOG_ID = "1700000123"
#: An invented time the held cover was fetched.
NOW = 1793000000


class FolderCoverTest(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = _rl_fixtures.temp_home(self) / ALBUM
        self.folder.mkdir()

    def put(self, name: str, data: bytes) -> Path:
        path = self.folder / name
        path.write_bytes(data)
        return path

    def test_an_upper_case_cover_is_found(self) -> None:
        self.put("Cover.JPG", JPEG.data)
        self.assertEqual(rl_art.folder_cover(self.folder), JPEG)

    def test_folder_png_is_found_when_there_is_no_cover(self) -> None:
        self.put("folder.png", PNG.data)
        self.put("notes.txt", b"invented")
        self.assertEqual(rl_art.folder_cover(self.folder), PNG)

    def test_cover_wins_over_folder_and_front(self) -> None:
        self.put("front.jpg", JPEG.data)
        self.put("folder.jpg", JPEG.data)
        self.put("cover.png", PNG.data)
        self.assertEqual(rl_art.folder_cover(self.folder), PNG)

    def test_jpg_wins_over_png_for_the_same_stem(self) -> None:
        self.put("cover.png", PNG.data)
        self.put("cover.jpeg", JPEG.data)
        self.assertEqual(rl_art.folder_cover(self.folder), JPEG)

    def test_a_cover_that_is_not_an_image_falls_to_the_next(self) -> None:
        self.put("cover.jpg", GIF)
        self.put("front.png", PNG.data)
        self.assertEqual(rl_art.folder_cover(self.folder), PNG)

    def test_an_over_cap_cover_falls_to_the_next(self) -> None:
        assert len(JPEG.data) != len(PNG.data), "the cap test needs two sizes"
        small, big = sorted((JPEG, PNG), key=lambda art: len(art.data))
        self.put("cover" + (".jpg" if big is JPEG else ".png"), big.data)
        self.put("front" + (".jpg" if small is JPEG else ".png"), small.data)
        with mock.patch.object(rl_tags, "MAX_ART_BYTES", len(small.data)):
            self.assertEqual(rl_art.folder_cover(self.folder), small)

    def fail_first(self, name: str) -> mock._patch[mock.MagicMock]:
        """A patch of `rl_art.os.<name>` whose first call raises EIO, then calls through."""
        real = getattr(os, name)
        calls = []

        def flaky(*args: object) -> object:
            calls.append(args)
            if len(calls) == 1:
                raise OSError(errno.EIO, "invented I/O error")
            return real(*args)

        return mock.patch.object(rl_art.os, name, side_effect=flaky)

    def test_a_cover_that_fails_to_read_falls_to_the_next(self) -> None:
        self.put("cover.jpg", JPEG.data)
        self.put("front.png", PNG.data)
        with self.fail_first("read"):
            self.assertEqual(rl_art.folder_cover(self.folder), PNG)

    def test_a_cover_that_fails_to_stat_falls_to_the_next(self) -> None:
        self.put("cover.jpg", JPEG.data)
        self.put("front.png", PNG.data)
        with self.fail_first("fstat"):
            self.assertEqual(rl_art.folder_cover(self.folder), PNG)

    def test_a_symlinked_cover_is_refused(self) -> None:
        target = self.folder.parent / "elsewhere.jpg"
        target.write_bytes(JPEG.data)
        (self.folder / "cover.jpg").symlink_to(target)
        self.assertIsNone(rl_art.folder_cover(self.folder))

    def test_a_directory_named_like_a_cover_is_skipped(self) -> None:
        (self.folder / "cover.jpg").mkdir()
        self.assertIsNone(rl_art.folder_cover(self.folder))

    def test_a_fifo_named_like_a_cover_is_skipped(self) -> None:
        if sys.platform == "win32":
            self.skipTest("Windows has no named pipes in the file system")
        os.mkfifo(self.folder / "cover.jpg")
        self.put("front.jpg", JPEG.data)
        self.assertEqual(rl_art.folder_cover(self.folder), JPEG)

    def test_other_names_are_not_covers(self) -> None:
        for name in ("cover.gif", "covers.jpg", "back.jpg", "cover", "cover.jpg.txt"):
            self.put(name, JPEG.data)
        self.assertIsNone(rl_art.folder_cover(self.folder))

    def test_a_missing_folder_has_no_cover(self) -> None:
        self.assertIsNone(rl_art.folder_cover(self.folder / "absent"))


class ArtForTest(unittest.TestCase):
    def setUp(self) -> None:
        self.home = _rl_fixtures.temp_home(self)
        self.paths = ln_paths.paths_for(self.home)
        self.folder = self.home / "Music" / ALBUM
        self.folder.mkdir(parents=True)
        self.audio = self.folder / "03.mp3"

    def hold_cover(self, key: str, data: bytes) -> None:
        """A held cover in a linernotes cache built through linernotes' own modules."""
        self.paths.covers.mkdir(parents=True, exist_ok=True)
        (self.paths.covers / f"{key}.img").write_bytes(data)
        conn = ln_cache.open_cache(self.paths.cache_db)
        try:
            ln_cache.put_cover(conn, key=key, state="held", now=NOW, file=f"{key}.img")
        finally:
            conn.close()

    def art_for(
        self,
        audio: Path | None,
        tags: rl_tags.FileTags | None,
        *,
        catalog_id: str | None = None,
        catalog_provider: str | None = None,
    ) -> Art | None:
        return rl_art.art_for(
            audio,
            tags,
            ln_paths=self.paths,
            catalog_id=catalog_id,
            catalog_provider=catalog_provider,
            artist=ARTIST,
            album=ALBUM,
        )

    def test_the_first_tag_picture_wins(self) -> None:
        (self.folder / "cover.png").write_bytes(PNG.data)
        tags = rl_tags.FileTags(None, None, (JPEG, PNG))
        self.assertEqual(self.art_for(self.audio, tags), JPEG)

    def test_with_no_tag_picture_the_folder_cover(self) -> None:
        (self.folder / "cover.png").write_bytes(PNG.data)
        tags = rl_tags.FileTags(None, None, ())
        self.assertEqual(self.art_for(self.audio, tags), PNG)
        self.assertEqual(self.art_for(self.audio, None), PNG)

    def test_a_local_file_never_falls_to_linernotes(self) -> None:
        self.hold_cover(ln_names.album_cover_key(ARTIST, ALBUM), JPEG.data)
        self.assertIsNone(self.art_for(self.audio, None))

    def test_a_stream_takes_the_held_cover_by_names(self) -> None:
        self.hold_cover(ln_names.album_cover_key(ARTIST, ALBUM), JPEG.data)
        self.assertEqual(self.art_for(None, None), JPEG)

    def test_a_stream_takes_the_held_cover_by_catalog_id(self) -> None:
        self.hold_cover(ln_names.catalog_cover_key(CATALOG_ID), PNG.data)
        self.assertEqual(self.art_for(None, None, catalog_id=CATALOG_ID), PNG)

    def test_a_stream_takes_the_held_cover_by_provider_and_webp(self) -> None:
        self.hold_cover(ln_names.catalog_cover_key("abc123", "spotify"), WEBP.data)
        self.assertEqual(
            self.art_for(None, None, catalog_id="abc123", catalog_provider="spotify"),
            WEBP,
        )
        self.assertIsNone(
            self.art_for(
                None, None, catalog_id="abc123", catalog_provider="youtube_music"
            )
        )

    def test_a_stream_with_nothing_held_has_no_art(self) -> None:
        self.assertIsNone(self.art_for(None, None))

    def test_a_held_cover_that_is_not_an_image_is_none(self) -> None:
        self.hold_cover(ln_names.album_cover_key(ARTIST, ALBUM), GIF)
        self.assertIsNone(self.art_for(None, None))

    def test_an_over_cap_held_cover_is_none(self) -> None:
        self.hold_cover(ln_names.album_cover_key(ARTIST, ALBUM), JPEG.data)
        with mock.patch.object(rl_tags, "MAX_ART_BYTES", len(JPEG.data) - 1):
            self.assertIsNone(self.art_for(None, None))


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
