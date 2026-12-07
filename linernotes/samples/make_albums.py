"""Write the sample albums folder: three invented artists' tagged, empty `.mp3` files.

No binary is committed: the tags are written here, at run time, with mutagen, into files
that hold ID3 frames and no audio. The three artists exercise linernotes' three artist
paths: The Glass Orchards carry a tagged MusicBrainz artist ID (sure without a search),
Marigold Static's search gives one candidate whose albums match (sure by the album match), and Velvet
Orchard's gives two that both match (review). Each track carries a title, for song notes.
Every name and ID is invented,
and each ID matches what `responses/` answers for it.

Entry point assumptions: run as a script with the venv's Python (3.12 or newer), as
`README.md` shows.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

_SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(_SRC))

import ln_libs  # noqa: E402, F401 - puts help_formatter on sys.path
import help_formatter  # noqa: E402 - on sys.path once ln_libs is imported
from mutagen.id3 import ID3, TALB, TIT2, TPE1, TRCK, TXXX  # noqa: E402 - after the bootstrap

#: Each invented track: (artist, album, track number, title, tagged MusicBrainz artist ID).
TRACKS: Final = (
    (
        "The Glass Orchards",
        "Harbor Lights",
        1,
        "Lantern Tide",
        "00000000-0000-4000-8000-000000000001",
    ),
    (
        "The Glass Orchards",
        "Harbor Lights",
        2,
        "Copper Morning",
        "00000000-0000-4000-8000-000000000001",
    ),
    ("Marigold Static", "Night Transit", 1, "Quiet Engines", None),
    ("Velvet Orchard", "Low Tide", 1, "Slow Current", None),
)
#: ID3's UTF-8 text encoding.
UTF8: Final = 3


def write_track(
    path: Path, names: tuple[str, str, str], number: int, mbid: str | None
) -> None:
    """An empty file at `path` holding only the ID3 tags linernotes reads.

    `names` is the track's (artist, album, title).
    """
    artist, album, title = names
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    frames = ID3()
    frames.add(TPE1(encoding=UTF8, text=[artist]))
    frames.add(TALB(encoding=UTF8, text=[album]))
    frames.add(TRCK(encoding=UTF8, text=[str(number)]))
    frames.add(TIT2(encoding=UTF8, text=[title]))
    if mbid is not None:
        frames.add(TXXX(encoding=UTF8, desc="MusicBrainz Artist Id", text=[mbid]))
    frames.save(path)


def make_albums(out: Path) -> list[Path]:
    """Write every sample track under `out` as `<artist>/<album>/NN.mp3`; the paths."""
    written = []
    for artist, album, number, title, mbid in TRACKS:
        path = out / artist / album / f"{number:02d}.mp3"
        write_track(path, (artist, album, title), number, mbid)
        written.append(path)
    return written


def build_parser() -> argparse.ArgumentParser:
    """The command line: one required output folder."""
    parser = argparse.ArgumentParser(
        description="Write linernotes' invented sample albums folder.",
        epilog="Prerequisites: Python 3.12 or newer, with the project's pinned mutagen. "
        "Exit codes: 0 written; 2 usage.",
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    parser.add_argument(
        "--out",
        type=Path,
        required=True,
        metavar="DIR",
        help="the folder to write into",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Write the sample albums folder."""
    args = build_parser().parse_args(argv)
    make_albums(args.out)
    return 0


if __name__ == "__main__":  # pragma: no cover - the script entry point
    sys.exit(main())
