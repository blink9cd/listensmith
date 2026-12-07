"""The relay's own `.lrc` reader: timed lines, and the enhanced-LRC word stamps inside them.

The line grammar matches the `parse_lrc` of lyricsmith, a separate lyrics tool that is not
part of this repository, and the suite pins it by test; nothing is imported from
lyricsmith. Unlike lyricsmith, which removes word stamps, this reader
keeps each one as a `Word`, so the live page can light the words as they are sung.

Entry point assumptions: imported only, with `src/` on `sys.path`; reads only the file
`read_lrc` is given, through `rl_files.read_text_capped`, never following a symlink.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final

import rl_files
from rl_types import Line, TimedLyrics, UntimedLyrics, Word, clamp_offset_ms

#: The most minute digits a stamp may carry: lyricsmith's bound, matched by test.
MAX_STAMP_MINUTE_DIGITS: Final = 9
#: The largest `.lrc` file read; a bigger one is not lyrics.
MAX_LRC_BYTES: Final = 1024 * 1024
#: The most leading line stamps one text line may expand into; further ones are dropped.
#: A real chorus repeats a few dozen times at most. Each copy carries every word of the
#: line, so without this bound one hostile line of N stamps and N word stamps built N*N
#: words.
MAX_LINE_STAMPS: Final = 100
#: The most word stamps one text line may carry; past it the line's body is plain text,
#: with no words. A real line holds a few hundred words at most.
MAX_LINE_WORD_STAMPS: Final = 1000
#: The most timed lines one file may yield; parsing stops before the text line that would
#: pass it. A long real song has a few hundred.
MAX_LINES: Final = 5000
#: The most words one file may yield, across every line and copy; parsing stops before the
#: text line that would pass it. A long real song has a few thousand. It sits above one
#: text line at both caps above, so the first text line is never cut.
MAX_WORDS: Final = 200_000
#: The most text characters one file may emit, counting each line copy's text and every
#: word's text; parsing stops before the text line that would pass it. Every copy of a
#: line carries its whole text twice (as `text` and across `words`), so a 1 MiB file
#: could otherwise answer hundreds of millions of characters. Four times the file cap
#: holds a real file's text, its words and a few dozen repeats with room over, while
#: keeping the answer's text within a small multiple, in characters, of what was read.
#: The wire answer can be larger: JSON written with `ensure_ascii` spells an astral
#: character as two `\uXXXX` escapes, 12 bytes, so up to 12 times this budget.
MAX_LYRICS_CHARS: Final = 4 * MAX_LRC_BYTES

#: The time inside a stamp: minutes, seconds 0 to 59, and an optional 1 to 3 digit
#: fraction after `.` or `:`. Every part is a bounded run, so nothing can backtrack.
_TIME: Final = rf"(\d{{1,{MAX_STAMP_MINUTE_DIGITS}}}):([0-5]?\d)(?:[.:](\d{{1,3}}))?"
#: One leading line stamp, such as `[00:12.00]`, with the whitespace before it.
_LINE_STAMP: Final = re.compile(rf"\s*\[{_TIME}\]")
#: One enhanced-LRC word stamp, such as `<00:12.60>`.
_WORD_STAMP: Final = re.compile(rf"<{_TIME}>")
#: One word stamp opening a line ahead of its first line stamp, with the whitespace
#: before it; lyricsmith skips these, and so does the relay.
_LEADING_WORD_STAMP: Final = re.compile(rf"\s*<{_TIME}>")
#: An `[offset:N]` tag line: the name in any ASCII letter case, `N` an optional sign then
#: 1 to 6 ASCII digits, whitespace around it and around the tag allowed, nothing else on
#: the line (item 46). The name's case-insensitive match is scoped ASCII (`(?ai:...)`),
#: so a Unicode case fold (the long s U+017F as `s`) never spells it.
_OFFSET_TAG: Final = re.compile(r"\s*\[(?ai:offset):\s*([+-]?[0-9]{1,6})\s*\]\s*")
#: Milliseconds per fraction digit, by the fraction's width.
_FRACTION_SCALE: Final = {0: 0, 1: 100, 2: 10, 3: 1}
#: The byte order mark an editor may leave at the start of the text.
_BOM: Final = "\ufeff"
_MS_PER_SECOND: Final = 1000
_MS_PER_MINUTE: Final = 60 * _MS_PER_SECOND


def stamp_ms(match: re.Match[str]) -> int:
    """The milliseconds one line or word stamp match denotes."""
    minutes, seconds, fraction = match.group(1), match.group(2), match.group(3) or ""
    scaled = int(fraction or "0") * _FRACTION_SCALE[len(fraction)]
    return int(minutes) * _MS_PER_MINUTE + int(seconds) * _MS_PER_SECOND + scaled


def squeeze(text: str) -> str:
    """`text` with every whitespace run made one space and both ends stripped."""
    return " ".join(text.split())


def split_words(line_ms: int, body: str) -> tuple[Word, ...] | None:
    """The words a timed line's body holds, or None when it has no word stamp.

    Each word stamp starts a word running to the next one; text before the first is a
    word at the line's own time. A word with no text is dropped. A word the source
    stamps earlier than the word before it (or than its line) starts with that one
    instead, a last resort for out-of-order stamps, so the words are never out of order.
    """
    stamps = list(_WORD_STAMP.finditer(body))
    if not stamps or len(stamps) > MAX_LINE_WORD_STAMPS:
        return None
    starts = [(line_ms, 0, stamps[0].start())]
    ends = [match.start() for match in stamps[1:]] + [len(body)]
    starts += [(stamp_ms(match), match.end(), end) for match, end in zip(stamps, ends)]
    words: list[Word] = []
    floor = line_ms
    for ms, begin, end in starts:
        text = squeeze(body[begin:end])
        floor = max(floor, ms)
        if text:
            words.append(Word(floor, text))
    return tuple(words)


def shift_words(words: tuple[Word, ...], by_ms: int) -> tuple[Word, ...]:
    """`words`, each starting `by_ms` later."""
    return tuple(Word(word.ms + by_ms, word.text) for word in words)


def parse_line(raw: str) -> list[Line]:
    """Every timed line one LRC text line holds: one per leading stamp, else none.

    A line's word stamps are absolute for its first written stamp, so each further copy
    of a repeated chorus takes them shifted by how far its own stamp is from that one.
    Word stamps ahead of the first line stamp are skipped, as lyricsmith skips them;
    after it only line stamps lead, so a line stamp past a word stamp is word text.
    Leading stamps past `MAX_LINE_STAMPS` are read and dropped, so they are not text.
    """
    stamps: list[int] = []
    position = 0
    while match := _LEADING_WORD_STAMP.match(raw, position):
        position = match.end()
    while match := _LINE_STAMP.match(raw, position):
        if len(stamps) < MAX_LINE_STAMPS:
            stamps.append(stamp_ms(match))
        position = match.end()
    if not stamps:
        return []
    body = raw[position:]
    first = stamps[0]
    words = split_words(first, body)
    if words is None:
        return [Line(ms, body.strip(), ()) for ms in stamps]
    text = " ".join(word.text for word in words)
    return [Line(ms, text, shift_words(words, ms - first)) for ms in stamps]


def collect_lines(raws: list[str]) -> list[Line]:
    """The timed lines of `raws` in file order, bounded for a hostile file.

    Stops before the text line that would take the total past `MAX_LINES` lines,
    `MAX_WORDS` words or `MAX_LYRICS_CHARS` characters of text (`emitted_chars`), so
    the lines kept are always whole text lines.
    """
    lines: list[Line] = []
    word_count = 0
    char_count = 0
    for raw in raws:
        parsed = parse_line(raw)
        word_count += sum(len(line.words) for line in parsed)
        char_count += sum(emitted_chars(line) for line in parsed)
        too_many = len(lines) + len(parsed) > MAX_LINES or word_count > MAX_WORDS
        if too_many or char_count > MAX_LYRICS_CHARS:
            break
        lines += parsed
    return lines


def offset_tag_ms(raws: list[str]) -> int:
    """The first well-formed `[offset:]` tag's milliseconds in `raws`, clamped; else 0.

    A malformed tag is passed over, as if it were absent.
    """
    for raw in raws:
        match = _OFFSET_TAG.fullmatch(raw)
        if match is not None:
            return clamp_offset_ms(int(match.group(1)))
    return 0


def emitted_chars(line: Line) -> int:
    """The text characters `line` adds to an answer: its own text and every word's."""
    return len(line.text) + sum(len(word.text) for word in line.words)


def parse_lrc(text: str) -> TimedLyrics | UntimedLyrics:
    """Read LRC `text` as timed lyrics, or as untimed lyrics when no line is timed.

    Each line's leading stamps (`[m:ss]`, `[m:ss.f]`, `[m:ss.ff]`, `[m:ss.fff]`, or `:`
    before the fraction; minutes up to `MAX_STAMP_MINUTE_DIGITS` digits, seconds 0 to
    59) give one timed line each, so a chorus written once with several stamps expands
    in place. Lines with no stamp and `[ar:]`-style tags are skipped. The first
    well-formed `[offset:N]` line (the name in any ASCII case, `N` an optional sign and
    1 to 6 ASCII digits, in ms) is kept, clamped, as the result's `tag_ms` and never as
    a line; the stamps stay as written, shifted only when served
    (`rl_offsets.shift_lyrics`). The result is in time order, ties in file order.

    Word stamps (`<m:ss.ff>`, the same forms) inside a timed line become its `words`
    (`split_words`), and the line's text is those words joined by single spaces; a
    malformed one is text. A line holding none keeps its text as written, stripped.
    Each further copy of a repeated chorus shifts its word stamps by its distance
    from the line's first written stamp (`parse_line`). One leading BOM is dropped; a
    text with no timed line otherwise comes back verbatim as `UntimedLyrics`.

    So a hostile file stays bounded, each text line keeps at most `MAX_LINE_STAMPS`
    copies, a line with over `MAX_LINE_WORD_STAMPS` word stamps is plain text, and the
    file stops at `MAX_LINES` lines, `MAX_WORDS` words or `MAX_LYRICS_CHARS` characters
    of text (`collect_lines`).
    """
    text = text.removeprefix(_BOM)
    raws = text.splitlines()
    lines = collect_lines(raws)
    if not lines:
        return UntimedLyrics(text)
    ordered = tuple(sorted(lines, key=lambda line: line.ms))
    return TimedLyrics(ordered, tag_ms=offset_tag_ms(raws))


def read_lrc(path: Path) -> TimedLyrics | UntimedLyrics | None:
    """The lyrics in the `.lrc` file at `path`, a UTF-8 BOM dropped.

    Read through `rl_files.read_text_capped`, so None when the file is absent, a
    symlink, not a regular file (a FIFO never blocks), unreadable, over `MAX_LRC_BYTES`
    (never read whole), or not UTF-8.
    """
    text = rl_files.read_text_capped(path, MAX_LRC_BYTES)
    return None if text is None else parse_lrc(text)
