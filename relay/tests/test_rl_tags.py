"""Tests for rl_tags: SYLT, unsynced lyrics and pictures read through mutagen, never raising."""

from __future__ import annotations

import base64
import errno
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

import _relay_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import _rl_fixtures
import rl_files
import rl_tags
from hypothesis import given, settings
from hypothesis import strategies as st
from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC, ID3, SYLT
from rl_types import Art, Line, TimedLyrics

if sys.platform == "win32":
    # POSIX only, as the relay is; also lets a win32 type-check pass skip os.mkfifo.
    raise unittest.SkipTest("the relay runs on POSIX only")

ARTIST, TITLE, ALBUM = _rl_fixtures.ARTIST, _rl_fixtures.TITLE, _rl_fixtures.ALBUM
JPEG = Art(_rl_fixtures.tiny_jpeg(), "image/jpeg")
PNG = Art(_rl_fixtures.tiny_png(), "image/png")
#: A GIF's first bytes: a picture type the relay does not serve.
GIF = b"GIF89a\x01\x00\x01\x00\x00\x00\x00;"
#: The ID3 and FLAC picture types for a back cover and a front cover.
BACK_COVER, FRONT_COVER = 4, 3
#: SYLT's timestamp formats: MPEG frames, and milliseconds.
MPEG_FRAMES, MILLISECONDS = 1, 2
EMPTY = rl_tags.FileTags(sylt=None, unsynced=None, pictures=())


def parts(tags: rl_tags.FileTags) -> tuple[object, ...]:
    """The three tag parts, without the problem classes."""
    return tags.sylt, tags.unsynced, tags.pictures


LINES = [(12000, "Lanterns low"), (15500, "over the harbor")]
UNSYNCED = "Lanterns low\nover the harbor\n"


class TagsCase(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = _rl_fixtures.temp_home(self)

    def mp3(
        self,
        *,
        sylt: list[tuple[int, str]] | None = None,
        uslt: str | None = None,
        pictures: tuple[Art, ...] = (),
    ) -> Path:
        return _rl_fixtures.make_mp3(
            self.folder / "03.mp3",
            title=TITLE,
            artist=ARTIST,
            album=ALBUM,
            sylt=sylt,
            uslt=uslt,
            pictures=pictures,
        )

    def add_apic(self, path: Path, *pictures: tuple[int, str, bytes]) -> None:
        """Append APIC frames (type, mime, data) in order, after the file's own."""
        tags = ID3(path)
        for index, (kind, mime, data) in enumerate(pictures):
            tags.add(
                APIC(encoding=3, mime=mime, type=kind, desc=f"p{index}", data=data)
            )
        tags.save(path, v2_version=4)

    def add_sylt(self, path: Path, lines: list[tuple[str, int]], fmt: int) -> None:
        tags = ID3(path)
        tags.add(SYLT(encoding=3, lang="eng", format=fmt, type=1, desc="x", text=lines))
        tags.save(path, v2_version=4)


class Mp3Test(TagsCase):
    def test_sylt_uslt_and_the_front_cover_first(self) -> None:
        path = self.mp3(sylt=LINES, uslt=UNSYNCED)
        self.add_apic(
            path,
            (BACK_COVER, "image/png", PNG.data),
            (FRONT_COVER, "image/jpeg", JPEG.data),
        )
        tags = rl_tags.read_tags(path)
        self.assertEqual(
            tags.sylt,
            TimedLyrics(
                (
                    Line(12000, "Lanterns low", ()),
                    Line(15500, "over the harbor", ()),
                )
            ),
        )
        self.assertEqual(tags.unsynced, UNSYNCED)
        self.assertEqual(tags.pictures, (JPEG, PNG))

    def test_with_no_front_cover_the_pictures_keep_file_order(self) -> None:
        path = self.mp3()
        self.add_apic(
            path,
            (BACK_COVER, "image/png", PNG.data),
            (BACK_COVER, "image/jpeg", JPEG.data),
        )
        self.assertEqual(rl_tags.read_tags(path).pictures, (PNG, JPEG))

    def test_the_content_type_comes_from_the_bytes_not_the_mime(self) -> None:
        path = self.mp3()
        self.add_apic(path, (FRONT_COVER, "image/jpeg", PNG.data))
        self.assertEqual(rl_tags.read_tags(path).pictures, (PNG,))

    def test_a_gif_picture_is_ignored(self) -> None:
        path = self.mp3()
        self.add_apic(
            path,
            (FRONT_COVER, "image/gif", GIF),
            (BACK_COVER, "image/jpeg", JPEG.data),
        )
        tags = rl_tags.read_tags(path)
        self.assertEqual(tags.pictures, (JPEG,))
        self.assertEqual(tags.problems, ("not_image",))

    def test_an_over_cap_picture_is_ignored(self) -> None:
        assert len(JPEG.data) != len(PNG.data), "the cap test needs two sizes"
        small, big = sorted((JPEG, PNG), key=lambda art: len(art.data))
        path = self.mp3(pictures=(big, small))
        with mock.patch.object(rl_tags, "MAX_ART_BYTES", len(small.data)):
            tags = rl_tags.read_tags(path)
        self.assertEqual(tags.pictures, (small,))
        self.assertEqual(tags.problems, ("over_cap",))

    def test_a_picture_at_the_cap_is_kept(self) -> None:
        path = self.mp3(pictures=(JPEG,))
        with mock.patch.object(rl_tags, "MAX_ART_BYTES", len(JPEG.data)):
            self.assertEqual(rl_tags.read_tags(path).pictures, (JPEG,))

    def test_sylt_lines_come_back_in_time_order(self) -> None:
        path = self.mp3(sylt=list(reversed(LINES)))
        sylt = rl_tags.read_tags(path).sylt
        assert sylt is not None
        self.assertEqual([line.ms for line in sylt.lines], [12000, 15500])

    def test_line_breaks_around_a_sylt_line_are_dropped(self) -> None:
        path = self.mp3(sylt=[(12000, "\nLanterns low\r\n")])
        sylt = rl_tags.read_tags(path).sylt
        assert sylt is not None
        self.assertEqual(sylt.lines[0].text, "Lanterns low")

    def test_a_sylt_in_mpeg_frames_is_ignored(self) -> None:
        path = self.mp3()
        self.add_sylt(path, [("Lanterns low", 300)], MPEG_FRAMES)
        self.assertIsNone(rl_tags.read_tags(path).sylt)

    def test_the_first_millisecond_sylt_wins_over_an_earlier_frame_sylt(self) -> None:
        path = self.mp3()
        self.add_sylt(path, [("in frames", 300)], MPEG_FRAMES)
        self.add_sylt(path, [("in ms", 900)], MILLISECONDS)
        sylt = rl_tags.read_tags(path).sylt
        self.assertEqual(sylt, TimedLyrics((Line(900, "in ms", ()),)))

    def test_an_empty_sylt_is_none(self) -> None:
        path = self.mp3(sylt=[])
        self.assertIsNone(rl_tags.read_tags(path).sylt)

    def test_over_cap_lyrics_are_ignored(self) -> None:
        path = self.mp3(sylt=LINES, uslt=UNSYNCED)
        with mock.patch.object(rl_tags, "MAX_TAG_LYRICS_BYTES", len("Lanterns low")):
            tags = rl_tags.read_tags(path)
        self.assertIsNone(tags.sylt)
        self.assertIsNone(tags.unsynced)
        self.assertEqual(tags.problems, ("over_cap",))

    def test_lyrics_at_the_cap_are_kept(self) -> None:
        path = self.mp3(uslt=UNSYNCED)
        cap = len(UNSYNCED.encode("utf-8"))
        with mock.patch.object(rl_tags, "MAX_TAG_LYRICS_BYTES", cap):
            self.assertEqual(rl_tags.read_tags(path).unsynced, UNSYNCED)

    def test_whitespace_only_unsynced_lyrics_are_none(self) -> None:
        path = self.mp3(uslt=" \n\t")
        self.assertIsNone(rl_tags.read_tags(path).unsynced)

    def test_an_untagged_mp3_has_empty_tags(self) -> None:
        path = self.mp3()
        ID3(path).delete(path)
        self.assertEqual(rl_tags.read_tags(path), EMPTY)

    def test_id3_tags_on_a_file_with_no_audio_frames_still_read(self) -> None:
        path = self.mp3(uslt=UNSYNCED)
        tags = ID3(path)
        path.write_bytes(b"")
        tags.save(path, v2_version=4)
        self.assertEqual(rl_tags.read_tags(path).unsynced, UNSYNCED)


class OtherFormatsTest(TagsCase):
    def test_m4a_lyrics_and_covers(self) -> None:
        path = _rl_fixtures.make_m4a(
            self.folder / "03.m4a",
            title=TITLE,
            artist=ARTIST,
            album=ALBUM,
            lyrics=UNSYNCED,
            pictures=[PNG, JPEG],
        )
        tags = rl_tags.read_tags(path)
        self.assertEqual(tags, rl_tags.FileTags(None, UNSYNCED, (PNG, JPEG)))

    def test_m4a_with_no_lyrics_or_covers(self) -> None:
        path = _rl_fixtures.make_m4a(
            self.folder / "03.m4a", title=TITLE, artist=ARTIST, album=None
        )
        self.assertEqual(rl_tags.read_tags(path), EMPTY)

    def test_flac_lyrics_and_picture(self) -> None:
        path = _rl_fixtures.make_flac(
            self.folder / "03.flac",
            title=TITLE,
            artist=ARTIST,
            album=ALBUM,
            lyrics=UNSYNCED,
            pictures=[JPEG],
        )
        self.assertEqual(
            rl_tags.read_tags(path), rl_tags.FileTags(None, UNSYNCED, (JPEG,))
        )

    def test_flac_front_cover_first_across_blocks_and_comments(self) -> None:
        path = _rl_fixtures.make_flac(
            self.folder / "03.flac", title=TITLE, artist=ARTIST, album=ALBUM
        )
        audio = FLAC(path)
        back = Picture()
        back.type, back.mime, back.data = BACK_COVER, "image/png", PNG.data
        audio.add_picture(back)
        front = Picture()
        front.type, front.mime, front.data = FRONT_COVER, "image/jpeg", JPEG.data
        encoded = base64.b64encode(front.write()).decode("ascii")
        audio["metadata_block_picture"] = [encoded, "not base64 at all!"]
        audio.save()
        self.assertEqual(rl_tags.read_tags(path).pictures, (JPEG, PNG))

    def test_an_over_cap_vorbis_comment_picture_is_not_decoded(self) -> None:
        path = _rl_fixtures.make_flac(
            self.folder / "03.flac", title=TITLE, artist=ARTIST, album=ALBUM
        )
        audio = FLAC(path)
        front = Picture()
        front.type, front.mime, front.data = FRONT_COVER, "image/jpeg", JPEG.data
        audio["metadata_block_picture"] = [base64.b64encode(front.write()).decode()]
        audio.save()
        # The reader's caps do not follow the picture cap, so lowering it leaves the
        # file readable, and this check, not the reader, is what stops the picture.
        with (
            mock.patch.object(rl_tags, "MAX_ART_BYTES", len(JPEG.data) // 2),
            mock.patch.object(rl_tags, "PICTURE_BLOCK_SLACK", 0),
            mock.patch.object(rl_tags.base64, "b64decode") as decode,
        ):
            self.assertEqual(rl_tags.read_tags(path).pictures, ())
        decode.assert_not_called()

    def test_a_vorbis_picture_within_the_slack_is_decoded_then_capped(self) -> None:
        path = _rl_fixtures.make_flac(
            self.folder / "03.flac", title=TITLE, artist=ARTIST, album=ALBUM
        )
        audio = FLAC(path)
        front = Picture()
        front.type, front.mime, front.data = FRONT_COVER, "image/jpeg", JPEG.data
        audio["metadata_block_picture"] = [base64.b64encode(front.write()).decode()]
        audio.save()
        with mock.patch.object(rl_tags, "MAX_ART_BYTES", len(JPEG.data) - 1):
            self.assertEqual(rl_tags.read_tags(path).pictures, ())

    def test_a_flac_without_tags_has_empty_tags(self) -> None:
        path = _rl_fixtures.make_flac(
            self.folder / "03.flac", title=TITLE, artist=ARTIST, album=None
        )
        audio = FLAC(path)
        audio.delete()
        self.assertEqual(rl_tags.read_tags(path), EMPTY)


class BadFileTest(TagsCase):
    def test_random_bytes_named_mp3_give_empty_tags(self) -> None:
        path = self.folder / "03.mp3"
        path.write_bytes(bytes(range(256)) * 8)
        tags = rl_tags.read_tags(path)
        self.assertEqual(parts(tags), parts(EMPTY))
        self.assertEqual(tags.problems, ("ID3NoHeaderError",))

    def test_a_file_mutagen_does_not_know_gives_empty_tags(self) -> None:
        path = self.folder / "notes.bin"
        path.write_bytes(b"invented")
        tags = rl_tags.read_tags(path)
        self.assertEqual(parts(tags), parts(EMPTY))
        self.assertEqual(tags.problems, ("unknown_format",))

    def test_a_missing_file_gives_empty_tags(self) -> None:
        tags = rl_tags.read_tags(self.folder / "absent.mp3")
        self.assertEqual(parts(tags), parts(EMPTY))
        self.assertEqual(tags.problems, ("ENOENT",))

    def test_a_fifo_gives_empty_tags_without_blocking(self) -> None:
        fifo = self.folder / "03.mp3"
        os.mkfifo(fifo)
        tags = rl_tags.read_tags(fifo)
        self.assertEqual(parts(tags), parts(EMPTY))
        self.assertEqual(tags.problems, ("not_regular_file",))

    def test_a_directory_swapped_in_is_not_a_regular_file(self) -> None:
        # Checked before the descriptor is wrapped, so a directory is named for what it
        # is, not for the EISDIR the file object would raise.
        folder = self.folder / "04.mp3"
        folder.mkdir()
        tags = rl_tags.read_tags(folder)
        self.assertEqual(parts(tags), parts(EMPTY))
        self.assertEqual(tags.problems, ("not_regular_file",))

    def test_a_symlink_swapped_in_is_not_followed(self) -> None:
        target = self.mp3(uslt=UNSYNCED)
        link = self.folder / "swapped.mp3"
        link.symlink_to(target)
        tags = rl_tags.read_tags(link)
        self.assertEqual(parts(tags), parts(EMPTY))
        self.assertEqual(tags.problems, ("ELOOP",))

    def test_an_fstat_error_gives_empty_tags_and_closes_the_file(self) -> None:
        path = self.mp3(uslt=UNSYNCED)
        with (
            mock.patch.object(
                rl_files.os, "fstat", side_effect=OSError(errno.EIO, "io")
            ),
            mock.patch.object(rl_files.os, "close", wraps=os.close) as close,
        ):
            tags = rl_tags.read_tags(path)
        self.assertEqual(parts(tags), parts(EMPTY))
        self.assertEqual(tags.problems, ("EIO",))
        # rl_files.open_regular checks before any file object wraps the descriptor.
        close.assert_called_once()

    def test_an_open_error_closes_the_raw_descriptor(self) -> None:
        path = self.mp3(uslt=UNSYNCED)
        opened: list[int] = []
        real_open = os.open

        def track_open(*args: object) -> int:
            descriptor = real_open(*args)  # type: ignore[arg-type]  # os.open's own arguments
            opened.append(descriptor)
            return descriptor

        with (
            mock.patch.object(rl_tags.os, "open", side_effect=track_open),
            mock.patch.object(
                rl_tags, "open", create=True, side_effect=OSError(errno.EMFILE, "x")
            ),
            mock.patch.object(rl_tags.os, "close", wraps=os.close) as close,
        ):
            tags = rl_tags.read_tags(path)
        self.assertEqual(parts(tags), parts(EMPTY))
        self.assertEqual(tags.problems, ("EMFILE",))
        close.assert_called_once_with(opened[0])

    def test_any_other_open_error_closes_the_descriptor_and_propagates(self) -> None:
        path = self.mp3(uslt=UNSYNCED)
        with (
            mock.patch.object(rl_tags, "open", create=True, side_effect=MemoryError),
            mock.patch.object(rl_tags.os, "close", wraps=os.close) as close,
        ):
            with self.assertRaises(MemoryError):
                rl_tags.read_tags(path)
        close.assert_called_once()

    def test_a_frame_of_the_wrong_shape_gives_empty_tags(self) -> None:
        # mutagen promises a SYLT's `text` is (text, time) pairs; a stub breaks that,
        # and the extraction must answer empty tags rather than raise to the caller.
        stub = SYLT(encoding=3, lang="eng", format=MILLISECONDS, type=1, desc="x")
        stub.text = 7
        loaded = ID3()
        loaded.add(stub)
        with mock.patch.object(rl_tags, "_parse", return_value=loaded):
            tags = rl_tags.read_tags(self.mp3(uslt=UNSYNCED))
        self.assertEqual(parts(tags), parts(EMPTY))
        self.assertEqual(tags.problems, ("TypeError",))

    def test_a_clean_file_reports_no_problems(self) -> None:
        self.assertEqual(rl_tags.read_tags(self.mp3(uslt=UNSYNCED)).problems, ())

    @settings(max_examples=60, deadline=None)
    @given(
        st.binary(max_size=512),
        st.sampled_from([".mp3", ".m4a", ".flac", ".ogg", ".bin"]),
    )
    def test_fuzz_read_tags(self, data: bytes, suffix: str) -> None:
        path = self.folder / f"fuzz{suffix}"
        path.write_bytes(data)
        tags = rl_tags.read_tags(path)
        self.assertIsInstance(tags, rl_tags.FileTags)
        for problem in tags.problems:
            self.assertNotIn(str(self.folder), problem)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
