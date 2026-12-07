"""The fixtures every icons suite is built on: `src/` on the path and the fake run seam.

Importing this module puts the tool's `src/` and its own folder on `sys.path` and imports
`ic_libs`, which adds the shared libraries `ic_outputs` imports by the same upward search
`icons.py` uses. It also holds `RecordingRun`, the one fake of the Inkscape run the output
and CLI suites share, so no test starts a real Inkscape; the fake writes a real, tiny PNG
built here in code (`tiny_png`), carrying the text chunk Inkscape writes, so nothing
binary is committed and every fake render exercises the metadata strip.

Entry point assumptions: imported only, first in every suite.
"""

from __future__ import annotations

import struct
import subprocess
import sys
import zlib
from collections.abc import Sequence
from pathlib import Path
from typing import Final

#: The icons tool's folder, one level above this one.
ROLE: Final[Path] = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROLE / "src"))
# Appended, not inserted: the role folder lends the CLI suite `icons.py` alone, and must
# never shadow a module the suites import by the same name.
sys.path.append(str(ROLE))

import ic_libs  # noqa: E402, F401 - puts the shared libraries on sys.path

#: The option Inkscape is told its output file by.
_FILENAME_OPTION: Final = "--export-filename="
#: The eight bytes every PNG opens with.
PNG_SIGNATURE: Final = b"\x89PNG\r\n\x1a\n"
#: A 1 by 1 image, 8-bit RGBA, no interlace: width, height, depth, color type and the rest.
_IHDR: Final = struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0)
#: One opaque pixel's scanline (filter byte, then RGBA), compressed.
_IDAT: Final = zlib.compress(b"\x00\x3d\x10\x15\xff")
#: The text chunk Inkscape writes into every PNG, which the strip must drop.
SOFTWARE_TEXT: Final = b"Software\x00www.inkscape.org"


def png_chunk(kind: bytes, data: bytes) -> bytes:
    """One PNG chunk: length, type, data and the CRC over type and data."""
    crc = zlib.crc32(kind + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)


def tiny_png(*middle: bytes) -> bytes:
    """A valid 1 by 1 PNG with the chunks in `middle` between its header and its data."""
    return (
        PNG_SIGNATURE
        + png_chunk(b"IHDR", _IHDR)
        + b"".join(middle)
        + png_chunk(b"IDAT", _IDAT)
        + png_chunk(b"IEND", b"")
    )


#: What the fake writes where Inkscape would write a PNG: a real one, carrying the
#: metadata Inkscape writes, so the strip is exercised on every fake render.
FAKE_PNG: Final = tiny_png(png_chunk(b"tEXt", SOFTWARE_TEXT))


class RecordingRun:
    """A `RunFn` that records each argv and writes the PNG Inkscape was asked for."""

    def __init__(self, exit_code: int = 0, *, output: bytes | None = FAKE_PNG) -> None:
        """`output` is what a successful run writes; None writes nothing at all."""
        self.exit_code = exit_code
        self.output = output
        self.calls: list[list[str]] = []

    def __call__(
        self, argv: Sequence[str], *, cwd: Path, timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """Record `argv`; on success write the named output, as Inkscape would."""
        self.calls.append(list(argv))
        if self.exit_code == 0 and self.output is not None:
            target = next(
                a.split("=", 1)[1] for a in argv if a.startswith(_FILENAME_OPTION)
            )
            Path(target).write_bytes(self.output)
        return subprocess.CompletedProcess(list(argv), self.exit_code, "", "")
