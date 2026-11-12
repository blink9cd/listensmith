"""The lyrics and pictures a playing file carries in its tags, read through mutagen.

`read_tags` answers three parts: an ID3 SYLT frame's line times (H8, an MP3's ID3 frames
only, no word timing), the unsynced lyrics (ID3 USLT, MP4 `©lyr`, Vorbis `LYRICS`), and
the embedded pictures, front cover first (P4). A part that cannot be had is empty: a file
mutagen cannot read, lyrics past `MAX_TAG_LYRICS_BYTES`, a picture past `MAX_ART_BYTES`,
or one whose first bytes are neither JPEG nor PNG. A SYLT frame's lines stop at the
`.lrc` reader's line and text caps (`_sylt_lines`). It never raises for a bad file; each
failure is named in `problems` by its class only, never by a path or tag text, so a
caller can log it without logging content.

The file is opened once without following a final symlink and without blocking, checked
as a regular file through that descriptor, and handed to mutagen as an open file, so a
path swapped for a symlink or a FIFO after `rl_roots.resolve_inside` checked it answers
empty tags rather than reading elsewhere or hanging. mutagen reads a tag's parts whole by
their declared sizes (an MP4 atom may declare 64 bits of length), so it reads through an
`rl_capped.CappedReader` that refuses any one read over `MAX_TAG_READ_BYTES` and any read
that would take the file's total past `MAX_TAG_TOTAL_BYTES` (64 MiB, and the per-read cap
no larger), asking the file for no more than it holds. A refused file answers empty tags with
the `over_cap` problem. So a hostile file makes the relay read at most the per-file
budget, however large a size it declares, and the 32 MiB picture cap applies to what is
kept after that. The budget bounds bytes read, not memory: what mutagen builds from them
costs about 14 to 35 times as much for a file of many tiny frames or entries. The bound is
per read, and reads run concurrently (loopback peers share one `rl_serving.MAX_PER_PEER`
of connections), so several reads may each cost that much.

mutagen also inflates a compressed ID3 frame (v2.3 and v2.4) whole, with no bound, so a
tag of a few kilobytes could declare a frame of any size. Importing this module puts
`BOUNDED_ZLIB` (an `rl_capped.BoundedZlib`) in place of the `zlib` mutagen's ID3 frame
module inflates with: a frame inflates through the current thread's reader, refused past
`MAX_TAG_INFLATE_BYTES` (the picture cap plus a picture frame's slack) or past what the
read's budget has left, without holding the output. What a frame inflates is charged to
that budget before it is kept, and also when the frame then fails, which mutagen skips
quietly, so the frames of one file inflate at most the budget's worth when counted, and
about twice that in all, since a frame within the bounds is inflated once more to keep it.
That bound reaches every format mutagen reads ID3 frames from: MP3, TrueAudio, AIFF, WAVE,
DSF and DSDIFF.

A picture's content type is taken from its bytes, never from the tag's MIME field, which
is client-written text. The caps are read at call time, so a test can lower them.

Entry point assumptions: imported only, with `src/` on `sys.path` and the caller having
confined the path with `rl_roots.resolve_inside`.
"""

from __future__ import annotations

import base64
import binascii
import errno
import os
import stat
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import mutagen
import mutagen.id3._frames as id3_frames
import rl_capped
import rl_files
import rl_lrc
from mutagen.flac import Picture
from mutagen.id3 import ID3
from mutagen.mp3 import HeaderNotFoundError
from mutagen.mp4 import MP4Tags

# No public mutagen module exports the comment base FLAC and Ogg share, nor holds the
# `zlib` the ID3 frame loader inflates with (`id3_frames` above); the private paths are
# safe because mutagen==1.48.1 is pinned exactly. A mutagen change that moved the inflate
# past the shim is caught by the bomb tests, which read crafted files end to end.
from mutagen._vorbis import VCommentDict
from rl_capped import BoundedZlib, CappedReader
from rl_types import Art, Line, TimedLyrics

if sys.platform == "win32":
    # The relay runs on macOS only; this arm also lets a win32 type-check pass treat the
    # POSIX open flags below as unreachable rather than missing.
    raise ImportError("listensmith relay needs POSIX")

#: The most bytes of lyrics read from one tag, SYLT and unsynced alike.
MAX_TAG_LYRICS_BYTES: Final = 1024 * 1024
#: The largest picture served, embedded or from a file.
MAX_ART_BYTES: Final = 32 * 1024 * 1024
#: The most bytes mutagen may read from one file, across every read (and every frame it
#: inflates). It bounds bytes read, not memory: parsed tags cost about 14 to 35 times
#: the bytes read when a file holds many tiny frames or entries, so the budget is kept
#: low. A real tag still fits: two 20 MiB pictures, or one at the 32 MiB picture cap,
#: with the small reads around it (headers, stream info, frame sync).
MAX_TAG_TOTAL_BYTES: Final = 64 * 1024 * 1024
#: The largest single read mutagen may make: no more than the whole budget, since an ID3
#: tag is read in one piece, so a tag holding large art still reads. Formats that declare
#: wider sizes (an MP4 atom may declare 64 bits) are held to the same bound.
MAX_TAG_READ_BYTES: Final = MAX_TAG_TOTAL_BYTES
#: A picture's MIME type and description travel with its image (a Vorbis comment's base64
#: FLAC picture block, an ID3 APIC frame), so this much is allowed past the image cap.
PICTURE_BLOCK_SLACK: Final = 64 * 1024
#: The most bytes one compressed ID3 frame may inflate to. mutagen inflates a frame whole,
#: so a tag of a few kilobytes could otherwise declare a frame of any size. The largest
#: frame the relay keeps is a picture, so this is the picture cap plus a picture frame's
#: slack: no frame inflating past it could be kept anyway.
MAX_TAG_INFLATE_BYTES: Final = MAX_ART_BYTES + PICTURE_BLOCK_SLACK
#: SYLT's timestamp format for milliseconds, the one lyricsmith writes.
SYLT_MILLISECONDS: Final = 2
#: The picture type ID3 and FLAC both give a front cover.
FRONT_COVER: Final = 3
#: The Vorbis comment keys for unsynced lyrics and for a picture block.
VORBIS_LYRICS: Final = "lyrics"
VORBIS_PICTURE: Final = "metadata_block_picture"
#: The MP4 atoms for lyrics and cover art.
MP4_LYRICS: Final = "\xa9lyr"
MP4_COVERS: Final = "covr"
#: SYLT line text is stored with the line break of the line before; drop it.
LINE_BREAKS: Final = "\r\n"
#: The problem classes this module names itself; a load failure is named by its exception.
OVER_CAP: Final = "over_cap"
NOT_IMAGE: Final = "not_image"
NOT_REGULAR_FILE: Final = "not_regular_file"
UNKNOWN_FORMAT: Final = "unknown_format"
BAD_PICTURE_BLOCK: Final = "bad_picture_block"
#: How the file is opened: read-only, no final symlink, and no wait on a FIFO's writer.
OPEN_FLAGS: Final = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


@dataclass(frozen=True)
class FileTags:
    """What a file's tags give the relay; each part is empty when the file has none."""

    sylt: TimedLyrics | None
    unsynced: str | None
    pictures: tuple[Art, ...]
    #: Each failure's class (an exception's type or errno name, or one of the names above),
    #: once each, in the order met; never a path or any tag text.
    problems: tuple[str, ...] = ()


EMPTY_TAGS: Final = FileTags(sylt=None, unsynced=None, pictures=())


def _inflate_cap() -> int:
    """The inflate cap outside a read, read at each call so a test can lower it."""
    return MAX_TAG_INFLATE_BYTES


#: The shim, put in place of the `zlib` name mutagen's ID3 frame module inflates with.
BOUNDED_ZLIB: Final = BoundedZlib(_inflate_cap)
# setattr, because the module attribute is typed as a module and the shim stands in for it.
setattr(id3_frames, "zlib", BOUNDED_ZLIB)


def problem_class(error: BaseException) -> str:
    """The class a failure is logged by: an OSError's errno name, else the exception type."""
    # Only an OSError carries an errno; anything else, or one without, misses the table.
    code = getattr(error, "errno", None)
    return errno.errorcode.get(
        code if isinstance(code, int) else -1, type(error).__name__
    )


def _within_lyrics_cap(text: str, problems: list[str]) -> bool:
    """Whether `text` is at most `MAX_TAG_LYRICS_BYTES` in UTF-8; length first, cheaply."""
    cap = MAX_TAG_LYRICS_BYTES
    if len(text) <= cap and len(text.encode("utf-8", "replace")) <= cap:
        return True
    problems.append(OVER_CAP)
    return False


def _art(data: bytes, problems: list[str]) -> Art | None:
    """`data` as Art when it is within the cap and sniffs as JPEG or PNG."""
    if len(data) > MAX_ART_BYTES:
        problems.append(OVER_CAP)
        return None
    content_type = rl_files.sniff(data)
    if content_type is None:
        problems.append(NOT_IMAGE)
        return None
    return Art(bytes(data), content_type)


def front_first(
    pictures: Iterable[tuple[int, bytes]], problems: list[str]
) -> tuple[Art, ...]:
    """The servable pictures of `(type, data)` pairs: the first front cover, then file order."""
    kept = [
        (kind, art)
        for kind, data in pictures
        if (art := _art(data, problems)) is not None
    ]
    fronts = [index for index, (kind, _) in enumerate(kept) if kind == FRONT_COVER]
    if fronts:
        kept.insert(0, kept.pop(fronts[0]))
    return tuple(art for _, art in kept)


def _unsynced(values: Sequence[object], problems: list[str]) -> str | None:
    """The first value when it is non-blank text within the lyrics cap."""
    if not values or not isinstance(values[0], str):
        return None
    text = values[0]
    return text if text.strip() and _within_lyrics_cap(text, problems) else None


def _sylt_lines(entries: Iterable[tuple[str, int]]) -> list[Line]:
    """SYLT `(text, ms)` entries as lines, in file order, held to the `.lrc` caps.

    Stops before the entry that would pass `rl_lrc.MAX_LINES` lines or
    `rl_lrc.MAX_LYRICS_CHARS` characters of text, as the `.lrc` reader does, so a frame
    of many tiny entries cannot build a line per entry without bound.
    """
    lines: list[Line] = []
    char_count = 0
    for text, ms in entries:
        line = Line(int(ms), text.strip(LINE_BREAKS), ())
        char_count += rl_lrc.emitted_chars(line)
        if len(lines) >= rl_lrc.MAX_LINES or char_count > rl_lrc.MAX_LYRICS_CHARS:
            break
        lines.append(line)
    return lines


def _sylt(tags: ID3, problems: list[str]) -> TimedLyrics | None:
    """The first millisecond SYLT frame's lines, in time order; None when none or over cap."""
    for frame in tags.getall("SYLT"):
        if frame.format != SYLT_MILLISECONDS:
            continue  # MPEG-frame stamps need the stream's frame rate; lyricsmith writes ms
        if not _within_lyrics_cap("".join(text for text, _ in frame.text), problems):
            return None
        lines = sorted(_sylt_lines(frame.text), key=lambda line: line.ms)
        return TimedLyrics(tuple(lines)) if lines else None
    return None


def _id3_tags(tags: ID3, problems: list[str]) -> FileTags:
    """SYLT, USLT and APIC from an ID3 tag."""
    uslt = [frame.text for frame in tags.getall("USLT")]
    apic = [(frame.type, frame.data) for frame in tags.getall("APIC")]
    return FileTags(
        _sylt(tags, problems), _unsynced(uslt, problems), front_first(apic, problems)
    )


def _mp4_tags(tags: MP4Tags, problems: list[str]) -> FileTags:
    """`©lyr` and `covr` from an MP4 tag; MP4 covers carry no picture type."""
    covers = [(0, bytes(cover)) for cover in tags.get(MP4_COVERS, [])]
    lyrics = _unsynced(tags.get(MP4_LYRICS, []), problems)
    return FileTags(None, lyrics, front_first(covers, problems))


def _picture_block(encoded: str, problems: list[str]) -> tuple[int, bytes] | None:
    """A base64 FLAC picture block as `(type, data)`; None when over cap or malformed."""
    if len(encoded) * 3 // 4 > MAX_ART_BYTES + PICTURE_BLOCK_SLACK:  # decoded size
        # Refused before decoding: its image would be over cap.
        problems.append(OVER_CAP)
        return None
    try:
        picture = Picture(base64.b64decode(encoded, validate=True))
    except (binascii.Error, mutagen.MutagenError, ValueError, IndexError):
        problems.append(BAD_PICTURE_BLOCK)  # not base64, or not a picture block
        return None
    return picture.type, picture.data


def _vorbis_tags(
    tags: VCommentDict, blocks: Sequence[Picture], problems: list[str]
) -> FileTags:
    """`LYRICS` and pictures from Vorbis comments, FLAC picture blocks first."""
    found = [(block.type, block.data) for block in blocks]
    for encoded in tags.get(VORBIS_PICTURE, []):
        picture = _picture_block(encoded, problems)
        if picture is not None:
            found.append(picture)
    lyrics = _unsynced(tags.get(VORBIS_LYRICS, []), problems)
    return FileTags(None, lyrics, front_first(found, problems))


def _parse(reader: CappedReader, problems: list[str]) -> Any:
    """What mutagen reads through `reader`, or None with the failure's class noted.

    An MP3 with no audio frames comes back as its ID3 tag alone. A read the reader
    refused is `over_cap`, whatever mutagen turned it into, and drops the file even when
    mutagen caught it, since what it then hands back is only part of the file.
    """
    try:
        try:
            loaded = mutagen.File(reader)
        except HeaderNotFoundError:
            # An MP3 with ID3 tags and no audio frames: the tags are still there to read.
            reader.seek(0)
            loaded = ID3(reader)
    except Exception as error:  # noqa: BLE001 - mutagen raises many types on a malformed file
        problems.append(OVER_CAP if reader.refused else problem_class(error))
        return None
    if reader.refused:
        # mutagen swallowed the refusal: the result is partial.
        problems.append(OVER_CAP)
        return None
    if loaded is None:
        problems.append(UNKNOWN_FORMAT)
    return loaded


def _load(path: Path, problems: list[str]) -> Any:
    """What mutagen reads at `path`, opened once without following a final symlink.

    None, with the failure's class noted, when the file cannot be opened, is not a
    regular file, or cannot be read. The raw descriptor is closed on every path, even
    when wrapping it in a file object fails.
    """
    try:
        descriptor = os.open(path, OPEN_FLAGS)
    except OSError as error:
        problems.append(problem_class(error))  # missing, unreadable, or a symlink
        return None
    try:
        handle = open(descriptor, "rb")
    except OSError as error:
        os.close(descriptor)  # the file object never took the descriptor over
        problems.append(problem_class(error))
        return None
    except BaseException:
        os.close(descriptor)  # likewise, before the error goes on
        raise
    with handle:
        try:
            mode = os.fstat(descriptor).st_mode
        except OSError as error:
            problems.append(problem_class(error))  # an I/O error on the open file
            return None
        if not stat.S_ISREG(mode):
            problems.append(NOT_REGULAR_FILE)  # a FIFO, device or directory
            return None
        # mutagen picks a format partly by file name, which an open descriptor lacks.
        reader = CappedReader(
            handle,
            MAX_TAG_READ_BYTES,
            MAX_TAG_TOTAL_BYTES,
            str(path),
            inflate_cap=MAX_TAG_INFLATE_BYTES,
        )
        # What this thread's compressed frames inflate through, and count against.
        with rl_capped.reading(reader):
            return _parse(reader, problems)


def _tags_of(loaded: Any, problems: list[str]) -> FileTags:
    """The parts of whatever mutagen loaded, by the kind of tag it carries."""
    tags = loaded if isinstance(loaded, ID3) else getattr(loaded, "tags", None)
    if isinstance(tags, ID3):
        return _id3_tags(tags, problems)
    if isinstance(tags, MP4Tags):
        return _mp4_tags(tags, problems)
    if isinstance(tags, VCommentDict):
        return _vorbis_tags(tags, getattr(loaded, "pictures", []), problems)
    return EMPTY_TAGS


def _tags_or_empty(loaded: Any, problems: list[str]) -> FileTags:
    """`_tags_of(loaded)`, or the empty tags with the failure's class noted.

    mutagen promises each frame's attribute types, but a malformed file can break the
    promise, and an escape here would drop the scrobbler's write; so extraction is
    guarded as loading is.
    """
    try:
        return _tags_of(loaded, problems)
    except Exception as error:  # noqa: BLE001 - a malformed frame can raise any type
        problems.append(problem_class(error))
        return EMPTY_TAGS


def read_tags(path: Path) -> FileTags:
    """The SYLT, unsynced lyrics and pictures of the file at `path`; empty parts on failure.

    Every failure's class is in the answer's `problems`, once each.
    """
    problems: list[str] = []
    found = _tags_or_empty(_load(path, problems), problems)
    return FileTags(
        found.sylt, found.unsynced, found.pictures, tuple(dict.fromkeys(problems))
    )
