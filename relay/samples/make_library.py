"""Write the relay sample's library: one invented album of three tagged, silent tracks.

No binary is committed: the audio (about a second of silent MPEG frames), the ID3 tags and
the cover are all made here, at run time. The three tracks exercise the relay's three
lyrics paths: the first has a `.lrc` beside it whose lines carry word stamps, the second
carries only a SYLT frame, and the third has no lyrics at all. The album folder's
`cover.png` is every track's art. Every name, title and lyric is invented. Its building
blocks are public because they are a shared contract (`make_library.md` says why).

Entry point assumptions: run as a script with the venv's Python (3.12 or newer), as
`README.md` shows, or imported for its building blocks; importing it puts the relay's
`src/` on `sys.path`.
"""

from __future__ import annotations

import argparse
import struct
import sys
import zlib
from collections.abc import Sequence
from pathlib import Path
from typing import Final

_SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(_SRC))

import rl_libs  # noqa: E402, F401 - puts help_formatter on sys.path
import help_formatter  # noqa: E402 - on sys.path once rl_libs is imported
from mutagen.id3 import ID3, SYLT, TALB, TIT2, TPE1, TRCK  # noqa: E402 - a pinned dependency

ARTIST: Final = "The Paper Lanterns"
ALBUM: Final = "Saltwater Almanac"
#: The album's folder inside the library, which the sample records' paths name.
ALBUM_DIR: Final = Path(ARTIST) / ALBUM
#: Each track's file name and title, in album order.
TRACKS: Final = (
    ("01 Harbor Lights at Noon.mp3", "Harbor Lights at Noon"),
    ("02 Lanterns Over the Breakwater.mp3", "Lanterns Over the Breakwater"),
    ("03 Tidewater Interlude.mp3", "Tidewater Interlude"),
)
#: The first track's `.lrc`: timed lines whose words carry their own stamps.
LRC_TEXT: Final = (
    "[00:02.00]<00:02.00>Paper <00:02.60>lanterns <00:03.20>on <00:03.50>the "
    "<00:03.80>water\n"
    "[00:06.00]<00:06.00>Harbor <00:06.70>lights <00:07.40>at <00:07.80>noon\n"
    "[00:10.00]<00:10.00>Every <00:10.60>bell <00:11.10>a <00:11.40>little "
    "<00:11.90>late\n"
    "[00:14.00]<00:14.00>And <00:14.40>the <00:14.70>tide <00:15.30>keeps "
    "<00:15.90>time\n"
)
#: The second track's SYLT lines: (milliseconds, text), line-timed only.
SYLT_LINES: Final = (
    (2000, "Rope and tar and a lantern swinging"),
    (6000, "Over the breakwater, the gulls are singing"),
    (10000, "Count the waves until the light comes round"),
    (14000, "Every keeper knows the sound"),
)
#: MPEG-1 Layer III, 128 kbps, 44.1 kHz, mono: 417 bytes a frame; 38 frames make about
#: a second.
MP3_HEADER: Final = b"\xff\xfb\x90\xc0"
MP3_FRAME_BYTES: Final = 417
MP3_FRAMES: Final = 38
#: ID3's UTF-8 text encoding, SYLT's millisecond stamps and its lyrics content type.
UTF8, MILLISECONDS, LYRICS_TYPE = 3, 2, 1
#: The eight bytes every PNG file opens with.
PNG_SIGNATURE: Final = b"\x89PNG\r\n\x1a\n"
#: The cover's side, in pixels: big enough to see, small enough to build in code.
COVER_SIDE: Final = 96


def silent_mp3() -> bytes:
    """About a second of zero-payload MPEG frames."""
    frame = MP3_HEADER + bytes(MP3_FRAME_BYTES - len(MP3_HEADER))
    return frame * MP3_FRAMES


def sylt_frame(lines: Sequence[tuple[int, str]]) -> SYLT:
    """An English SYLT lyrics frame of `(milliseconds, text)` lines, in UTF-8."""
    # mutagen takes each line as (text, stamp), the reverse of the order a reader thinks in.
    return SYLT(
        encoding=UTF8,
        lang="eng",
        format=MILLISECONDS,
        type=LYRICS_TYPE,
        desc="",
        text=[(text, ms) for ms, text in lines],
    )


def write_track(path: Path, title: str, number: int, *, sylt: bool) -> None:
    """A silent MP3 at `path`, ID3v2.4-tagged, with SYLT lyrics when `sylt`."""
    path.write_bytes(silent_mp3())
    tags = ID3()
    tags.add(TIT2(encoding=UTF8, text=[title]))
    tags.add(TPE1(encoding=UTF8, text=[ARTIST]))
    tags.add(TALB(encoding=UTF8, text=[ALBUM]))
    tags.add(TRCK(encoding=UTF8, text=[str(number)]))
    if sylt:
        tags.add(sylt_frame(SYLT_LINES))
    tags.save(path, v2_version=4)


def png_chunk(kind: bytes, body: bytes) -> bytes:
    """One PNG chunk: its length, its type, its body and the CRC over type and body."""
    crc = zlib.crc32(kind + body)
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", crc)


def cover_png(side: int = COVER_SIDE) -> bytes:
    """A `side`-pixel square RGB PNG: a teal-to-amber gradient, built in code."""
    rows = b"".join(
        b"\x00"
        + b"".join(
            bytes((16 + 200 * x // side, 64 + 100 * y // side, 64)) for x in range(side)
        )
        for y in range(side)
    )
    header = struct.pack(">IIBBBBB", side, side, 8, 2, 0, 0, 0)
    return (
        PNG_SIGNATURE
        + png_chunk(b"IHDR", header)
        + png_chunk(b"IDAT", zlib.compress(rows))
        + png_chunk(b"IEND", b"")
    )


def write_library(out: Path) -> Path:
    """Write the album under `out` and return its folder."""
    album = out / ALBUM_DIR
    album.mkdir(parents=True, exist_ok=True)
    for number, (name, title) in enumerate(TRACKS, start=1):
        write_track(album / name, title, number, sylt=number == 2)
    lrc = (album / TRACKS[0][0]).with_suffix(".lrc")
    lrc.write_text(LRC_TEXT, encoding="utf-8", newline="\n")
    (album / "cover.png").write_bytes(cover_png())
    return album


def build_parser() -> argparse.ArgumentParser:
    """The command line."""
    parser = argparse.ArgumentParser(
        description="Write the relay sample's invented library: one album, three tracks.",
        epilog="Prerequisites: Python 3.12 or newer, with the project's pinned mutagen. "
        "Exit codes: 0 written; 2 usage.",
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    parser.add_argument(
        "--out", type=Path, required=True, metavar="DIR", help="the library folder"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Write the library and print the album's folder."""
    args = build_parser().parse_args(argv)
    print(f"wrote {write_library(args.out)}")
    return 0


if __name__ == "__main__":  # pragma: no cover - the script entry point
    sys.exit(main())
