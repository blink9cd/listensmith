"""Tests for rl_tags' read caps: mutagen reads through a reader that refuses huge reads.

mutagen reads a tag's parts whole by their declared sizes, and an MP4 atom may declare 64
bits of length; these prove a hostile file is refused before it is read, whether by one
huge read or by many reads that together pass the per-file budget, and that a normal file
still reads. Every artist, title, album, lyric and image is invented.
"""

from __future__ import annotations

import errno
import io
import json
import os
import sys
import tracemalloc
import unittest
from pathlib import Path
from unittest import mock

import _rl_fixtures
import rl_capped
import rl_lrc
import rl_resources
import rl_tags
from mutagen.id3 import ID3
from mutagen.mp4 import MP4, MP4FreeForm
from rl_types import Art

if sys.platform == "win32":
    raise unittest.SkipTest("the relay runs on POSIX only")  # pragma: only-on win32

ARTIST, TITLE, ALBUM = _rl_fixtures.ARTIST, _rl_fixtures.TITLE, _rl_fixtures.ALBUM
JPEG = Art(_rl_fixtures.tiny_jpeg(), "image/jpeg")
UNSYNCED = "Lanterns low\nover the harbor\n"
EMPTY = rl_tags.FileTags(sylt=None, unsynced=None, pictures=())


def parts(tags: rl_tags.FileTags) -> tuple[object, ...]:
    """The three tag parts, without the problem classes."""
    return tags.sylt, tags.unsynced, tags.pictures


class TagsCase(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = _rl_fixtures.temp_home(self)


#: A declared atom length no relay should ever try to allocate: far past any real file.
HUGE_ATOM_LENGTH = 1 << 62


def declare_huge_covr(path: Path) -> None:
    """Rewrite the `covr` atom in the M4A at `path` to declare `HUGE_ATOM_LENGTH` bytes.

    The 32-bit size becomes 1, the marker for a 64-bit size, which takes the place of
    the atom's first 8 data bytes; the file's own size is unchanged.
    """
    data = bytearray(path.read_bytes())
    at = data.index(b"covr") - 4
    data[at : at + 16] = (
        (1).to_bytes(4, "big") + b"covr" + HUGE_ATOM_LENGTH.to_bytes(8, "big")
    )
    path.write_bytes(bytes(data))


#: ext4's largest file, in bytes: a seek past it fails with EINVAL instead of moving.
EXT4_MAX_OFFSET = 1 << 44


class Ext4Reader(io.BufferedReader):
    """A file object whose seek fails as ext4's does past its largest file."""

    def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
        """Fail an offset past `EXT4_MAX_OFFSET` as ext4 does, else seek as usual."""
        if offset > EXT4_MAX_OFFSET:
            raise OSError(errno.EINVAL, os.strerror(errno.EINVAL))
        return super().seek(offset, whence)


def ext4_open(descriptor: int, mode: str) -> Ext4Reader:
    """`open(descriptor, "rb")` as rl_tags calls it, on a file that seeks as ext4's."""
    assert mode == "rb", mode
    return Ext4Reader(io.FileIO(descriptor, "r"))


#: The most the per-file read budget may be: parsed tags cost many times what was read.
PER_FILE_CEILING = 64 * 1024 * 1024
#: The most a small file's read may allocate at its peak: a few read chunks, far under
#: any cap, so a read to the end is not asked for the budget at once.
SMALL_READ_PEAK = 8 * 1024 * 1024
#: SYLT entries in the flood test: twice the `.lrc` line cap.
SYLT_FLOOD_ENTRIES = 10_000
#: The most `/lyrics` bytes the capped flood may answer: each empty line is a few dozen.
SYLT_FLOOD_BODY_BYTES = 256 * 1024
#: The freeform atoms the total-budget test adds, and the bytes each one holds.
ATOM_COUNT = 16
ATOM_BYTES = 4096
#: The bytes of each large test picture: under the picture cap, and over half of it, so
#: two of them pass the picture cap together.
LARGE_ART_BYTES = 20 * 1024 * 1024
#: The bytes of the boundary test's picture: past the 160-byte footer read mutagen's APEv2
#: probe makes at the end of every file, so the lowered read cap refuses only the cover.
BOUNDARY_ART_BYTES = 1024


def covr_datalength(path: Path) -> int:
    """The data length the `covr` atom in the M4A at `path` declares: its size less 8."""
    data = path.read_bytes()
    at = data.index(b"covr") - 4
    return int.from_bytes(data[at : at + 4], "big") - 8


def padded_jpeg(size: int, fill: bytes) -> Art:
    """A JPEG of `size` bytes: a real JPEG's bytes padded with `fill`."""
    head = _rl_fixtures.tiny_jpeg()
    return Art(head + fill * (size - len(head)), "image/jpeg")


class ReadCapTest(TagsCase):
    """mutagen reads an atom whole by its declared size; the relay refuses a huge one."""

    def m4a(self) -> Path:
        return _rl_fixtures.make_m4a(
            self.folder / "03.m4a",
            title=TITLE,
            artist=ARTIST,
            album=ALBUM,
            lyrics=UNSYNCED,
            pictures=[JPEG],
        )

    def test_a_covr_atom_declaring_a_huge_length_is_a_problem(self) -> None:
        # Regression: mutagen did `read(declared length)`, so the relay allocated it.
        path = self.m4a()
        declare_huge_covr(path)
        tags = rl_tags.read_tags(path)
        self.assertEqual(parts(tags), parts(EMPTY))
        self.assertEqual(tags.problems, (rl_tags.OVER_CAP,))

    def test_a_huge_covr_atom_is_a_problem_where_the_skip_itself_fails(self) -> None:
        # Regression: mutagen skips an atom by seeking past its declared length; ext4
        # refuses that seek with EINVAL, which mutagen re-raised as its own error, so
        # on Linux the file read as `error` rather than over the cap.
        path = self.m4a()
        declare_huge_covr(path)
        with mock.patch.object(rl_tags, "open", ext4_open, create=True):
            tags = rl_tags.read_tags(path)
        self.assertEqual(parts(tags), parts(EMPTY))
        self.assertEqual(tags.problems, (rl_tags.OVER_CAP,))

    def test_a_normal_m4a_with_art_still_reads(self) -> None:
        tags = rl_tags.read_tags(self.m4a())
        self.assertEqual(tags, rl_tags.FileTags(None, UNSYNCED, (JPEG,)))

    def test_the_read_caps_bound_what_parsing_costs(self) -> None:
        # Regression: the per-file budget was 272 MiB, and parsed tags cost 14 to 35
        # times the bytes read, so the budget bounded reads, not memory. Two large
        # pictures still fit (the two-picture test below), and no one read passes it.
        self.assertLessEqual(rl_tags.MAX_TAG_TOTAL_BYTES, PER_FILE_CEILING)
        self.assertLessEqual(rl_tags.MAX_TAG_READ_BYTES, rl_tags.MAX_TAG_TOTAL_BYTES)
        self.assertGreater(rl_tags.MAX_TAG_READ_BYTES, 2 * LARGE_ART_BYTES)

    def test_reading_a_small_file_allocates_far_less_than_the_budget(self) -> None:
        # Regression: a read to the end (mutagen's APEv2 probe makes one on every file)
        # asked the file object for the whole budget at once, which allocates it.
        path = self.m4a()
        tracemalloc.start()
        try:
            tags = rl_tags.read_tags(path)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertEqual(tags, rl_tags.FileTags(None, UNSYNCED, (JPEG,)))
        self.assertLess(peak, SMALL_READ_PEAK)

    def test_many_atoms_each_under_the_read_cap_are_refused_by_the_total(self) -> None:
        # Regression: only one read was capped, so a file of many atoms each under the
        # cap made the relay read and keep every one of them.
        path = self.m4a()
        audio = MP4(path)
        for index in range(ATOM_COUNT):
            audio[f"----:com.example:note{index}"] = [MP4FreeForm(b"x" * ATOM_BYTES)]
        audio.save()
        generous = 4 * path.stat().st_size
        with mock.patch.object(rl_tags, "MAX_TAG_READ_BYTES", 2 * ATOM_BYTES):
            with mock.patch.object(rl_tags, "MAX_TAG_TOTAL_BYTES", 4 * ATOM_BYTES):
                refused = rl_tags.read_tags(path)
            with mock.patch.object(rl_tags, "MAX_TAG_TOTAL_BYTES", generous):
                read = rl_tags.read_tags(path)
        self.assertEqual(parts(refused), parts(EMPTY))
        self.assertEqual(refused.problems, (rl_tags.OVER_CAP,))
        self.assertEqual(read, rl_tags.FileTags(None, UNSYNCED, (JPEG,)))

    def test_an_atom_declaring_one_past_the_read_cap_is_refused(self) -> None:
        cover = padded_jpeg(BOUNDARY_ART_BYTES, b"c")
        path = _rl_fixtures.make_m4a(
            self.folder / "03.m4a",
            title=TITLE,
            artist=ARTIST,
            album=ALBUM,
            lyrics=UNSYNCED,
            pictures=[cover],
        )
        datalength = covr_datalength(path)
        cases = {datalength - 1: parts(EMPTY), datalength: (None, UNSYNCED, (cover,))}
        for cap, expected in cases.items():
            with (
                self.subTest(cap=cap),
                mock.patch.object(rl_tags, "MAX_TAG_READ_BYTES", cap),
            ):
                self.assertEqual(parts(rl_tags.read_tags(path)), expected)

    def test_a_tag_holding_two_large_pictures_still_reads(self) -> None:
        # Regression: one read was capped at the picture cap plus slack, so an ID3 tag
        # holding two large pictures, each under the picture cap, lost every part.
        pictures = [
            padded_jpeg(LARGE_ART_BYTES, b"a"),
            padded_jpeg(LARGE_ART_BYTES, b"b"),
        ]
        path = _rl_fixtures.make_mp3(
            self.folder / "03.mp3",
            title=TITLE,
            artist=ARTIST,
            album=ALBUM,
            uslt=UNSYNCED,
            pictures=pictures,
        )
        tags = rl_tags.read_tags(path)
        self.assertEqual(tags, rl_tags.FileTags(None, UNSYNCED, tuple(pictures)))

    def test_a_refusal_mutagen_swallows_still_drops_the_file(self) -> None:
        # A loader that catches the OSError would hand back a half-read file.
        def swallowing_load(reader: rl_capped.CappedReader) -> object:
            try:
                reader.read(rl_tags.MAX_TAG_READ_BYTES + 1)
            except OSError:
                pass
            return ID3()

        with mock.patch.object(rl_tags.mutagen, "File", swallowing_load):
            tags = rl_tags.read_tags(self.m4a())
        self.assertEqual(parts(tags), parts(EMPTY))
        self.assertEqual(tags.problems, (rl_tags.OVER_CAP,))


class SyltBoundTest(TagsCase):
    """A SYLT frame is held to the `.lrc` reader's line and text caps."""

    def mp3(self, sylt: list[tuple[int, str]]) -> Path:
        return _rl_fixtures.make_mp3(
            self.folder / "03.mp3", title=TITLE, artist=ARTIST, album=ALBUM, sylt=sylt
        )

    def test_many_empty_entries_stop_at_the_line_cap(self) -> None:
        # Regression: only the joined text was capped, so a frame of empty entries,
        # each a few bytes, built one Line per entry without bound.
        entries = [(ms, "") for ms in range(SYLT_FLOOD_ENTRIES)]
        sylt = rl_tags.read_tags(self.mp3(entries)).sylt
        assert sylt is not None
        self.assertEqual(len(sylt.lines), rl_lrc.MAX_LINES)
        self.assertEqual([line.ms for line in sylt.lines[:2]], [0, 1])
        body = json.dumps(rl_resources.lyrics_json(sylt))
        self.assertLess(len(body), SYLT_FLOOD_BODY_BYTES)

    def test_entries_stop_before_the_text_budget(self) -> None:
        entries = [(ms, "Lanterns") for ms in range(4)]
        with mock.patch.object(rl_lrc, "MAX_LYRICS_CHARS", 3 * len("Lanterns")):
            sylt = rl_tags.read_tags(self.mp3(entries)).sylt
        assert sylt is not None
        self.assertEqual(len(sylt.lines), 3)

    def test_entries_are_kept_in_file_order_then_sorted(self) -> None:
        entries = [(9, "late"), (1, "early"), (5, "cut")]
        with mock.patch.object(rl_lrc, "MAX_LINES", 2):
            sylt = rl_tags.read_tags(self.mp3(entries)).sylt
        assert sylt is not None
        self.assertEqual([line.text for line in sylt.lines], ["early", "late"])


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
