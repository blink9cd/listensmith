"""The fixtures every relay suite is built on: a socket tripwire, a temp home, a fake clock.

Importing this module puts the role's `src/` on `sys.path`, imports `rl_libs` (which adds
the shared libraries, the store, the contract and linernotes), and installs a tripwire that
fails the test with an `AssertionError` on any socket connection to an address other than
127.0.0.1, ::1 or a Unix path. It also builds tagged MP3, M4A and FLAC files and tiny
images in code, so nothing binary is committed, and names the six view samples under
`live/fixtures/views/`. Every artist, title, album, lyric, path and image is invented.

Entry point assumptions: imported only, first in every suite.
"""

from __future__ import annotations

import socket
import struct
import sys
import tempfile
import unittest
import zlib
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Final

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import rl_libs  # noqa: E402, F401 - puts the shared libraries on sys.path
import rl_types  # noqa: E402 - on sys.path above
from mutagen.flac import FLAC, Picture  # noqa: E402 - a pinned project dependency
from mutagen.id3 import APIC, ID3, SYLT, TALB, TIT2, TPE1, USLT  # noqa: E402 - same
from mutagen.mp4 import MP4, MP4Cover  # noqa: E402 - same

if sys.platform == "win32":
    # POSIX only, as the relay is; also lets a win32 type-check pass skip POSIX names.
    raise unittest.SkipTest("the relay runs on POSIX only")

#: The listensmith project folder, two levels above this one.
PROJECT: Final[Path] = Path(__file__).resolve().parents[2]
#: The contract's sample records.
CONTRACT_SAMPLES: Final[Path] = PROJECT / "contract" / "samples"
#: The six view samples the page's tests also read.
VIEWS_DIR: Final[Path] = PROJECT / "live" / "fixtures" / "views"
#: The invented names the contract's samples use.
ARTIST: Final[str] = "The Paper Lanterns"
TITLE: Final[str] = "Harbor Lights at Noon"
ALBUM: Final[str] = "Saltwater Almanac"
#: The fake wall clock's default start, a Unix time in late 2026.
CLOCK_START: Final[float] = 1793000000.0

#: The only addresses a test may connect to.
_LOOPBACK: Final = frozenset({"127.0.0.1", "::1"})
_NETWORK_MESSAGE: Final = "relay test reached past loopback"
#: The real entry points, kept so the tripwire can call through.
_REAL_CONNECT = socket.socket.connect
_REAL_CONNECT_EX = socket.socket.connect_ex


def refuse_unless_loopback(sock: socket.socket, address: Any) -> None:
    """Raise AssertionError unless `address` is loopback or `sock` is a Unix socket."""
    if sock.family == socket.AF_UNIX:
        return
    if address[0] not in _LOOPBACK:
        raise AssertionError(_NETWORK_MESSAGE)


def _connect(self: socket.socket, address: Any) -> None:
    refuse_unless_loopback(self, address)
    return _REAL_CONNECT(self, address)


def _connect_ex(self: socket.socket, address: Any) -> int:
    refuse_unless_loopback(self, address)
    return _REAL_CONNECT_EX(self, address)


socket.socket.connect = _connect  # type: ignore[method-assign,assignment]  # the tripwire's whole point
socket.socket.connect_ex = _connect_ex  # type: ignore[method-assign,assignment]  # same


def temp_home(test: unittest.TestCase) -> Path:
    """A fresh temporary home folder, resolved, removed when `test` ends."""
    folder = tempfile.TemporaryDirectory()
    test.addCleanup(folder.cleanup)
    return Path(folder.name).resolve()


class FakeClock:
    """A wall clock that moves only when told: call it for the time, `advance` to move."""

    def __init__(self, start: float = CLOCK_START) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        """Move the clock forward by `seconds`."""
        self.now += seconds


# --- Images ------------------------------------------------------------------------

_PNG_SIGNATURE: Final = b"\x89PNG\r\n\x1a\n"
#: A one-pixel image: width, height, bit depth 8, color type 2 (RGB), then defaults.
_PNG_IHDR: Final = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
#: The one pixel's row: filter byte 0, then an invented dark teal.
_PNG_ROW: Final = b"\x00\x10\x40\x40"


def _png_chunk(kind: bytes, body: bytes) -> bytes:
    """One PNG chunk: length, type, body and the CRC over type and body."""
    crc = zlib.crc32(kind + body)
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", crc)


def tiny_png() -> bytes:
    """A valid one-pixel PNG, built in code."""
    return (
        _PNG_SIGNATURE
        + _png_chunk(b"IHDR", _PNG_IHDR)
        + _png_chunk(b"IDAT", zlib.compress(_PNG_ROW))
        + _png_chunk(b"IEND", b"")
    )


def _jpeg_segment(marker: int, body: bytes) -> bytes:
    """One JPEG marker segment: 0xFF, the marker, the length (counting itself), the body."""
    return bytes((0xFF, marker)) + struct.pack(">H", len(body) + 2) + body


#: A Huffman table holding one symbol, 0x00, under the one-bit code "0".
_ONE_CODE_COUNTS: Final = bytes([1] + [0] * 15) + b"\x00"


def tiny_jpeg() -> bytes:
    """A valid 8x8 gray baseline JPEG of one flat block, built in code.

    The one block's DC difference is category 0 and its AC run is an end-of-block, each
    the one-bit code "0" of its one-symbol table, so the scan is the bits `00` padded
    with ones: 0x3F.
    """
    return (
        b"\xff\xd8"
        + _jpeg_segment(0xDB, b"\x00" + bytes([1] * 64))
        + _jpeg_segment(0xC0, struct.pack(">BHHB", 8, 8, 8, 1) + b"\x01\x11\x00")
        + _jpeg_segment(0xC4, b"\x00" + _ONE_CODE_COUNTS)
        + _jpeg_segment(0xC4, b"\x10" + _ONE_CODE_COUNTS)
        + _jpeg_segment(0xDA, b"\x01\x01\x00\x00\x3f\x00")
        + b"\x3f\xff\xd9"
    )


# --- Audio files -------------------------------------------------------------------

#: MPEG-1 Layer III, 128 kbps, 44.1 kHz, mono, no CRC, no padding: 417 bytes a frame.
_MP3_HEADER: Final = b"\xff\xfb\x90\xc0"
_MP3_FRAME_BYTES: Final = 417
#: About a second of silent frames (1152 samples each).
_MP3_FRAMES: Final = 38
#: ID3's UTF-8 text encoding, SYLT's millisecond stamps and lyrics content type.
_UTF8, _MILLISECONDS, _LYRICS_TYPE = 3, 2, 1
#: The picture type both ID3 and FLAC give a front cover.
_FRONT_COVER: Final = 3
#: An `mvhd` timescale of 1000, a duration of 0, then the box's fixed remainder.
_MVHD_BODY: Final = bytes(12) + struct.pack(">II", 1000, 0) + bytes(80)
#: A STREAMINFO block: 4096-sample blocks, 44.1 kHz, mono, 16 bits, no samples, no MD5.
_STREAMINFO: Final = (
    struct.pack(">HH", 4096, 4096) + bytes(6) + b"\x0a\xc4\x40\xf0" + bytes(20)
)
#: The STREAMINFO header byte: block type 0, with the last-block flag set.
_LAST_STREAMINFO: Final = 0x80


def _silent_mp3_frames() -> bytes:
    """About a second of zero-payload MPEG frames."""
    frame = _MP3_HEADER + bytes(_MP3_FRAME_BYTES - len(_MP3_HEADER))
    return frame * _MP3_FRAMES


def make_mp3(
    path: Path,
    *,
    title: str,
    artist: str,
    album: str | None,
    sylt: Sequence[tuple[int, str]] | None = None,
    uslt: str | None = None,
    pictures: Sequence[rl_types.Art] = (),
) -> Path:
    """A silent MP3 at `path`, ID3v2.4-tagged; `sylt` holds `(ms, text)` lines."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_silent_mp3_frames())
    tags = ID3()
    tags.add(TIT2(encoding=_UTF8, text=[title]))
    tags.add(TPE1(encoding=_UTF8, text=[artist]))
    if album is not None:
        tags.add(TALB(encoding=_UTF8, text=[album]))
    if sylt is not None:
        lines = [(text, ms) for ms, text in sylt]
        tags.add(
            SYLT(
                encoding=_UTF8,
                lang="eng",
                format=_MILLISECONDS,
                type=_LYRICS_TYPE,
                desc="",
                text=lines,
            )
        )
    if uslt is not None:
        tags.add(USLT(encoding=_UTF8, lang="eng", desc="", text=uslt))
    for index, art in enumerate(pictures):
        tags.add(
            APIC(
                encoding=_UTF8,
                mime=art.content_type,
                type=_FRONT_COVER,
                desc=str(index),
                data=art.data,
            )
        )
    tags.save(path, v2_version=4)
    return path


def _mp4_box(kind: bytes, body: bytes) -> bytes:
    """One MP4 box: its size (counting the header), its type, its body."""
    return struct.pack(">I", len(body) + 8) + kind + body


def _cover_format(content_type: str) -> int:
    """The MP4 cover format mutagen gives a content type."""
    if content_type == "image/png":
        return MP4Cover.FORMAT_PNG
    return MP4Cover.FORMAT_JPEG


def make_m4a(
    path: Path,
    *,
    title: str,
    artist: str,
    album: str | None,
    lyrics: str | None = None,
    pictures: Sequence[rl_types.Art] = (),
) -> Path:
    """A minimal M4A at `path` (an `ftyp` and a `moov` holding only `mvhd`), tagged."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(
        _mp4_box(b"ftyp", b"M4A \x00\x00\x00\x00M4A isom")
        + _mp4_box(b"moov", _mp4_box(b"mvhd", _MVHD_BODY))
    )
    tags = MP4(path)
    tags["\xa9nam"] = [title]
    tags["\xa9ART"] = [artist]
    if album is not None:
        tags["\xa9alb"] = [album]
    if lyrics is not None:
        tags["\xa9lyr"] = [lyrics]
    if pictures:
        tags["covr"] = [
            MP4Cover(art.data, _cover_format(art.content_type)) for art in pictures
        ]
    tags.save()
    return path


def make_flac(
    path: Path,
    *,
    title: str,
    artist: str,
    album: str | None,
    lyrics: str | None = None,
    pictures: Sequence[rl_types.Art] = (),
) -> Path:
    """A minimal FLAC at `path` (the marker and one STREAMINFO block), tagged."""
    path.parent.mkdir(parents=True, exist_ok=True)
    header = bytes([_LAST_STREAMINFO]) + len(_STREAMINFO).to_bytes(3, "big")
    path.write_bytes(b"fLaC" + header + _STREAMINFO)
    tags = FLAC(path)
    tags["title"] = title
    tags["artist"] = artist
    if album is not None:
        tags["album"] = album
    if lyrics is not None:
        tags["lyrics"] = lyrics
    for art in pictures:
        picture = Picture()
        picture.type = _FRONT_COVER
        picture.mime = art.content_type
        picture.data = art.data
        tags.add_picture(picture)
    tags.save()
    return path


# --- Records and views ---------------------------------------------------------------


def now_record(**changes: Any) -> rl_types.NowRecord:
    """The contract's local-file `playing_now` sample as a NowRecord, with `changes`."""
    fields: dict[str, Any] = {
        "player": rl_types.PlayerKey("scrobbler", ""),
        "play_id": "3f2b8c1e-9a4d-4e7b-8c21-5d6e7f809a1b",
        "state": "playing",
        "position_s": 42.5,
        "measured_at": 1793000042.5,
        "rate": 1.0,
        "artist": ARTIST,
        "title": TITLE,
        "album": ALBUM,
        "duration_s": 214.0,
        "media_type": "music",
        "file_path": (
            "/Volumes/Library/Music/The Paper Lanterns/Saltwater Almanac/"
            "03 Harbor Lights at Noon.mp3"
        ),
        "catalog_id": None,
    }
    fields.update(changes)
    return rl_types.NowRecord(**fields)


def _view(
    state: rl_types.ShownState,
    position_s: float,
    record: rl_types.NowRecord,
    track: rl_types.TrackInfo,
) -> rl_types.View:
    """A shown view of `record`, its rate taken from the record."""
    return rl_types.View(state, position_s, record.rate, record, track)


def fixture_views() -> dict[str, rl_types.View]:
    """The View behind each sample under `live/fixtures/views/`, keyed by file stem."""
    info = rl_types.TrackInfo
    ferry = now_record(title="Night Ferry Waltz", duration_s=187.0, state="paused")
    podcast = now_record(
        player=rl_types.PlayerKey("scrobbler", "Music"),
        artist="Field Notes Weekly",
        title="Episode 12: Tide Tables",
        album=None,
        duration_s=2400.0,
        media_type="podcast",
        rate=1.5,
    )
    return {
        "playing-timed": _view(
            "playing", 61.25, now_record(), info("k_3f2b8c1e9a4d", "timed", True, False)
        ),
        "paused-untimed": _view(
            "paused", 95.5, ferry, info("k_9c0d7e6f5a4b", "untimed", False, False)
        ),
        "stale": _view(
            "stale", 140.0, now_record(), info("k_3f2b8c1e9a4d", "timed", True, False)
        ),
        "artist-panel": _view(
            "playing", 12.0, now_record(), info("k_5e4d3c2b1a09", "none", False, True)
        ),
        "art-only": _view(
            "playing", 600.75, podcast, info("k_a1b2c3d4e5f6", "none", True, False)
        ),
        "idle": rl_types.View("idle", 0.0, 1.0, None, None),
    }
