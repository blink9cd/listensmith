"""Tests for rl_tags' bound on compressed ID3 frames: mutagen inflates through a shim.

mutagen inflates a compressed ID3 frame (v2.3 and v2.4) with `zlib.decompress`, which has
no output bound, so a tag of a few kilobytes can declare a picture of any size. These
prove the relay's shim refuses a frame that inflates past its cap, counts what it inflates
against the read's budget, still decodes a small frame, and is the `zlib` mutagen's frame
module uses. Every artist, title, album, lyric and image is invented.
"""

from __future__ import annotations

import sys
import tracemalloc
import unittest
import zlib
from pathlib import Path
from unittest import mock

import _rl_fixtures
import mutagen
import mutagen.id3._frames as id3_frames
import rl_capped
import rl_tags
from rl_types import Art

if sys.platform == "win32":
    raise unittest.SkipTest("the relay runs on POSIX only")  # pragma: only-on win32

ARTIST, TITLE, ALBUM = _rl_fixtures.ARTIST, _rl_fixtures.TITLE, _rl_fixtures.ALBUM
JPEG = Art(_rl_fixtures.tiny_jpeg(), "image/jpeg")

#: The bytes in an ID3v2 header.
ID3_HEADER_BYTES = 10
#: Frame format flags: v2.4 compression with its data-length indicator, and v2.3's.
V24_COMPRESSED = 0x08 | 0x01
V23_COMPRESSED = 0x80
#: An APIC body's fixed parts: Latin-1 text, a MIME type, the front cover, no description.
APIC_HEAD = b"\x00image/jpeg\x00\x03\x00"
#: What the bomb frame inflates to: the reviewer's 64 MiB, past the inflate cap.
BOMB_BYTES = 64 * 1024 * 1024
#: The most refusing a bomb may hold at its peak: the file read and the parse around it,
#: and none of what the bomb would inflate to.
PEAK_BYTES = 4 * 1024 * 1024
#: The most a crafted file may weigh for the bomb test to show a tiny file: 1 MiB.
TINY_FILE_BYTES = 1024 * 1024
#: What each cut-short frame inflates to before it fails: under the inflate cap alone.
CUT_FRAME_BYTES = 1024 * 1024
#: The bytes cut from each frame's stream: its checksum, so it inflates whole, then fails.
CUT_BYTES = 4


def synchsafe(value: int) -> bytes:
    """`value` as ID3's four-byte synchsafe integer: seven bits per byte."""
    return bytes((value >> shift) & 0x7F for shift in (21, 14, 7, 0))


def compressed_frame(frame_id: bytes, body: bytes, version: int, cut: int = 0) -> bytes:
    """One `frame_id` frame holding `body`, zlib-compressed, for ID3v2.`version`.

    `cut` bytes are dropped from the stream's end, so it can be made to fail.
    """
    packed = zlib.compress(body, 9)
    packed = packed[: len(packed) - cut]
    if version == 4:
        data, size, flags = synchsafe(len(body)) + packed, synchsafe, V24_COMPRESSED
    else:
        data = len(body).to_bytes(4, "big") + packed
        size, flags = (lambda value: value.to_bytes(4, "big")), V23_COMPRESSED
    return frame_id + size(len(data)) + bytes((0, flags)) + data


def compressed_apic(image: bytes, version: int) -> bytes:
    """One APIC front cover holding `image`, zlib-compressed, for ID3v2.`version`."""
    return compressed_frame(b"APIC", APIC_HEAD + image, version)


def write_tagged(path: Path, frame: bytes, version: int) -> Path:
    """A silent MP3 at `path` whose ID3v2.`version` tag holds the frames `frame`."""
    _rl_fixtures.make_mp3(path, title=TITLE, artist=ARTIST, album=ALBUM)
    data = path.read_bytes()
    old_size = int.from_bytes(bytes(b & 0x7F for b in data[6:10]), "big")  # synchsafe
    audio = data[ID3_HEADER_BYTES + old_size :]
    header = b"ID3" + bytes((version, 0, 0)) + synchsafe(len(frame))
    path.write_bytes(header + frame + audio)
    return path


class InflateCase(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = _rl_fixtures.temp_home(self)

    def tagged(self, image: bytes, version: int = 4) -> Path:
        frame = compressed_apic(image, version)
        return write_tagged(self.folder / f"v2{version}.mp3", frame, version)


class CompressedFrameTest(InflateCase):
    def test_a_frame_inflating_past_the_cap_is_over_cap_from_a_tiny_file(self) -> None:
        # Regression: mutagen inflated a compressed frame unbounded, so a 65 KB tag
        # held a 64 MiB frame and the relay's peak passed 192 MiB. The bomb is a
        # private frame the relay never keeps, so only the inflate bound refuses it.
        bomb = b"com.example\x00" + bytes(BOMB_BYTES)
        for version in (3, 4):
            with self.subTest(version=version):
                frames = compressed_frame(b"PRIV", bomb, version)
                frames += compressed_apic(JPEG.data, version)
                path = write_tagged(self.folder / f"b{version}.mp3", frames, version)
                self.assertLess(path.stat().st_size, TINY_FILE_BYTES)
                tags = rl_tags.read_tags(path)
                self.assertEqual(tags.pictures, ())
                self.assertEqual(tags.problems, (rl_tags.OVER_CAP,))

    def test_many_cut_short_frames_end_over_cap(self) -> None:
        # Regression: a frame whose stream failed after inflating charged nothing, and
        # mutagen swallows the failure per frame, so a tag of many such frames inflated
        # far past the read's budget. Each frame is charged what it inflated now.
        count = rl_tags.MAX_TAG_TOTAL_BYTES // CUT_FRAME_BYTES + 1
        body = b"com.example\x00" + bytes(CUT_FRAME_BYTES - len(b"com.example\x00"))
        frame = compressed_frame(b"PRIV", body, 4, cut=CUT_BYTES)
        path = write_tagged(self.folder / "cut.mp3", frame * count, 4)
        self.assertLess(path.stat().st_size, TINY_FILE_BYTES)
        tags = rl_tags.read_tags(path)
        self.assertEqual(tags.problems, (rl_tags.OVER_CAP,))

    def test_refusing_a_bomb_holds_none_of_it(self) -> None:
        bomb = compressed_frame(b"PRIV", b"com.example\x00" + bytes(BOMB_BYTES), 4)
        path = write_tagged(self.folder / "peak.mp3", bomb, 4)
        tracemalloc.start()
        try:
            tags = rl_tags.read_tags(path)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertEqual(tags.problems, (rl_tags.OVER_CAP,))
        self.assertLess(peak, PEAK_BYTES)

    def test_a_compressed_frame_under_the_cap_still_decodes(self) -> None:
        for version in (3, 4):
            with self.subTest(version=version):
                tags = rl_tags.read_tags(self.tagged(JPEG.data, version))
                self.assertEqual(tags.pictures, (JPEG,))
                self.assertEqual(tags.problems, ())

    def test_what_a_frame_inflates_counts_against_the_read_s_budget(self) -> None:
        image = JPEG.data + bytes(64 * 1024)
        path = self.tagged(image)
        tight = path.stat().st_size + len(image) // 2
        with mock.patch.object(rl_tags, "MAX_TAG_TOTAL_BYTES", tight):
            tags = rl_tags.read_tags(path)
        self.assertEqual(tags.pictures, ())
        self.assertEqual(tags.problems, (rl_tags.OVER_CAP,))

    def test_mutagen_s_frame_module_inflates_through_the_shim(self) -> None:
        # Only that importing rl_tags put the shim in place: this cannot see a mutagen
        # change that inflates elsewhere. The bomb tests above catch that, since their
        # crafted files would then no longer end over_cap.
        self.assertIs(id3_frames.zlib, rl_tags.BOUNDED_ZLIB)
        self.assertIs(id3_frames.zlib.error, zlib.error)
        self.assertEqual(id3_frames.zlib.crc32(b"x"), zlib.crc32(b"x"))

    def test_a_refusal_mutagen_wraps_is_still_over_cap(self) -> None:
        bomb = zlib.compress(bytes(rl_tags.MAX_TAG_INFLATE_BYTES + 1))

        def wrapping_load(reader: rl_capped.CappedReader) -> object:
            try:
                id3_frames.zlib.decompress(bomb)
            except OSError as error:
                raise mutagen.MutagenError("wrapped") from error
            return None  # pragma: no cover - the shim always refuses the bomb

        with mock.patch.object(rl_tags.mutagen, "File", wrapping_load):
            tags = rl_tags.read_tags(self.tagged(JPEG.data))
        self.assertEqual(tags.problems, (rl_tags.OVER_CAP,))


class ShimTest(unittest.TestCase):
    def test_outside_a_read_the_frame_cap_alone_applies(self) -> None:
        small = b"lanterns" * 8
        self.assertEqual(rl_tags.BOUNDED_ZLIB.decompress(zlib.compress(small)), small)
        with mock.patch.object(rl_tags, "MAX_TAG_INFLATE_BYTES", len(small) - 1):
            with self.assertRaises(rl_capped.ReadOverCap):
                rl_tags.BOUNDED_ZLIB.decompress(zlib.compress(small))

    def test_the_inflate_cap_holds_a_whole_picture(self) -> None:
        self.assertGreater(rl_tags.MAX_TAG_INFLATE_BYTES, rl_tags.MAX_ART_BYTES)
        self.assertLessEqual(rl_tags.MAX_TAG_INFLATE_BYTES, rl_tags.MAX_TAG_TOTAL_BYTES)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
