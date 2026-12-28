"""The relay's own `.ttml` reader: Apple/lyricsmith word-by-word timing, duet sides, and x-bg.

Reads UTF-8 TTML sidecars through `rl_files.read_text_capped` (never following a symlink,
capped at 1 MiB) with XML DOCTYPE / entity expansion refused before expat parses any DTD
subset. Enforces the same line, word, and character budgets as `rl_lrc`.

Entry point assumptions: imported only, with `src/` on `sys.path`; reads only the file
`read_ttml` is given.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Final

import rl_files
import rl_lrc
from rl_types import BackgroundLine, DuetSide, Line, TimedLyrics, Word

#: The largest `.ttml` file read: matches `rl_lrc.MAX_LRC_BYTES` (1 MiB).
MAX_TTML_BYTES: Final = rl_lrc.MAX_LRC_BYTES
#: Budget caps matching `rl_lrc`, read at call time so tests can lower them.
MAX_LINES: Final = rl_lrc.MAX_LINES
MAX_LINE_WORDS: Final = rl_lrc.MAX_LINE_WORD_STAMPS
MAX_WORDS: Final = rl_lrc.MAX_WORDS
MAX_LYRICS_CHARS: Final = rl_lrc.MAX_LYRICS_CHARS

#: Clock timestamp: optional hours, minutes, seconds 0..59, optional 1..3 digit fraction.
_CLOCK_RE: Final = re.compile(r"^(?:(\d{1,6}):)?(\d{1,9}):([0-5]?\d)(?:\.(\d{1,3}))?$")
#: Offset-seconds timestamp: `12.345s` or `5s`.
_SECONDS_RE: Final = re.compile(r"^(\d{1,9})(?:\.(\d{1,3}))?s$")
_FRACTION_SCALE: Final = {0: 0, 1: 100, 2: 10, 3: 1}
_MS_PER_SECOND: Final = 1000
_MS_PER_MINUTE: Final = 60 * _MS_PER_SECOND
_MS_PER_HOUR: Final = 60 * _MS_PER_MINUTE
_SKIPPED_ROLES: Final = frozenset({"x-translation", "x-roman"})


class _NoDoctypeBuilder(ET.TreeBuilder):
    """TreeBuilder that refuses any XML DOCTYPE to prevent entity-expansion attacks."""

    def doctype(self, name: str, pubid: str | None, system: str | None) -> None:
        """Raise ValueError as soon as a DOCTYPE declaration is encountered."""
        raise ValueError("DOCTYPE declarations are not allowed in TTML")


def _local(tag: str) -> str:
    """The XML element's local name with any `{namespace}` prefix removed."""
    return tag.rsplit("}", 1)[-1]


def _attr(elem: ET.Element, name: str) -> str | None:
    """The value of attribute `name` on `elem`, matching bare or any XML namespace."""
    direct = elem.attrib.get(name)
    if direct is not None:
        return direct
    suffix = f"}}{name}"
    for key, value in elem.attrib.items():
        if key.endswith(suffix):
            return value
    return None


def parse_time_ms(raw: str | None) -> int | None:
    """Parse one TTML `begin`/`end` timestamp into milliseconds, or None when invalid."""
    if raw is None:
        return None
    text = raw.strip()
    match = _CLOCK_RE.match(text)
    if match is not None:
        hours_s, mins_s, secs_s, frac_s = match.groups()
        frac = frac_s or ""
        return (
            int(hours_s or "0") * _MS_PER_HOUR
            + int(mins_s) * _MS_PER_MINUTE
            + int(secs_s) * _MS_PER_SECOND
            + int(frac or "0") * _FRACTION_SCALE[len(frac)]
        )
    sec_match = _SECONDS_RE.match(text)
    if sec_match is not None:
        secs_s, frac_s = sec_match.groups()
        frac = frac_s or ""
        return (
            int(secs_s) * _MS_PER_SECOND + int(frac or "0") * _FRACTION_SCALE[len(frac)]
        )
    return None


def _agent_types(root: ET.Element) -> dict[str, str]:
    """Map each `<ttm:agent xml:id=... type=...>` declared in `<head>` to its type."""
    types: dict[str, str] = {}
    for elem in root.iter():
        if _local(elem.tag) != "agent":
            continue
        agent_id = _attr(elem, "id")
        if agent_id:
            types[agent_id] = (_attr(elem, "type") or "person").strip().lower()
    return types


def _join_words(words: list[Word]) -> str:
    """Reconstruct display text from `words`, inserting spaces only where `word.space` holds."""
    parts: list[str] = []
    for index, word in enumerate(words):
        parts.append(word.text)
        if word.space and index + 1 < len(words):
            parts.append(" ")
    return "".join(parts).strip()


def _strip_bg_parens(text: str, words: list[Word]) -> tuple[str, list[Word]]:
    """Strip surrounding parentheses from a backing-vocal line and its outer words."""
    stripped = text.strip()
    if not (len(stripped) >= 2 and stripped[0] == "(" and stripped[-1] == ")"):
        return stripped, words
    inner = stripped[1:-1].strip()
    if not words:
        return inner, words
    updated = list(words)
    first = updated[0]
    updated[0] = Word(first.ms, first.text[1:], end=first.end, space=first.space)
    last = updated[-1]
    updated[-1] = Word(last.ms, last.text[:-1], end=last.end, space=last.space)
    updated = [w for w in updated if w.text]
    return inner, updated


def _has_inline_space(tail: str | None) -> bool:
    """Whether a span's trailing text carries a non-newline space (AMLL whitespace rule)."""
    if not tail or "\n" in tail or "\r" in tail:
        return False
    return bool(tail.strip() == "" and len(tail) > 0)


def _extract_words(container: ET.Element) -> list[Word]:
    """Extract timed word `<span>` children of `container`, respecting `MAX_LINE_WORDS`."""
    raw: list[tuple[int, int | None, str, bool]] = []
    for child in container:
        role = (_attr(child, "role") or "").strip().lower()
        if role == "x-bg" or role in _SKIPPED_ROLES:
            continue
        begin = parse_time_ms(_attr(child, "begin"))
        if begin is None:
            continue
        text = rl_lrc.squeeze("".join(child.itertext()))
        if not text:
            continue
        end = parse_time_ms(_attr(child, "end"))
        if end is not None and end < begin:
            end = begin
        raw.append((begin, end, text, _has_inline_space(child.tail)))
        if len(raw) > MAX_LINE_WORDS:
            return []
    words: list[Word] = []
    for index, (begin, end, text, tail_space) in enumerate(raw):
        space = True if index + 1 == len(raw) else tail_space
        words.append(Word(begin, text, end=end, space=space))
    return words


def _plain_text(container: ET.Element) -> str:
    """Flatten text of `container`, excluding `x-bg`, `x-translation`, and `x-roman`."""
    parts: list[str] = []
    if container.text:
        parts.append(container.text)
    for child in container:
        role = (_attr(child, "role") or "").strip().lower()
        if role != "x-bg" and role not in _SKIPPED_ROLES:
            parts.append("".join(child.itertext()))
        if child.tail:
            parts.append(child.tail)
    return rl_lrc.squeeze("".join(parts))


def _parse_bg(
    elem: ET.Element, parent_begin: int, parent_end: int | None
) -> BackgroundLine | None:
    """Parse one `<span ttm:role="x-bg">` into a `BackgroundLine`, or None when empty."""
    words = _extract_words(elem)
    raw_text = _join_words(words) if words else rl_lrc.squeeze("".join(elem.itertext()))
    text, words = _strip_bg_parens(raw_text, words)
    if not text:
        return None
    begin = parse_time_ms(_attr(elem, "begin"))
    end = parse_time_ms(_attr(elem, "end"))
    if words:
        begin = words[0].ms if begin is None else min(begin, words[0].ms)
        word_ends = [w.end for w in words if w.end is not None]
        if word_ends:
            last_end = max(word_ends)
            end = last_end if end is None else max(end, last_end)
    if begin is None:
        begin = parent_begin
    if end is None:
        end = parent_end
    return BackgroundLine(ms=begin, text=text, words=tuple(words), end=end)


def _iter_paragraphs(root: ET.Element) -> list[ET.Element]:
    """All `<p>` elements inside `<body>` (either `body/p` or `body/div/p`), in order."""
    body = next((child for child in root if _local(child.tag) == "body"), None)
    if body is None:
        return []
    paragraphs: list[ET.Element] = []
    for child in body:
        local = _local(child.tag)
        if local == "p":
            paragraphs.append(child)
        elif local == "div":
            paragraphs.extend(p for p in child if _local(p.tag) == "p")
    return paragraphs


class _DuetTracker:
    """Assigns duet sides (`None` for left, `'right'` for right) using AMLL's alternation rule."""

    def __init__(self, agent_types: dict[str, str]) -> None:
        self._types = agent_types
        self._last_singer: str | None = None
        self._is_right = False

    def side_for(self, agent_id: str | None) -> DuetSide | None:
        """The side for a `<p>` naming `agent_id`."""
        if not agent_id:
            return None
        kind = self._types.get(agent_id, "person")
        if kind == "group":
            return None
        if self._last_singer is None:
            self._is_right = kind == "other"
            self._last_singer = agent_id
        elif agent_id != self._last_singer:
            self._is_right = not self._is_right
            self._last_singer = agent_id
        return "right" if self._is_right else None


def _parse_paragraph(p: ET.Element, duet: _DuetTracker) -> Line | None:
    """Parse one `<p>` into a `Line`, or None when it carries no usable timing."""
    words = _extract_words(p)
    begin = parse_time_ms(_attr(p, "begin"))
    end = parse_time_ms(_attr(p, "end"))
    if words:
        begin = words[0].ms if begin is None else min(begin, words[0].ms)
        word_ends = [w.end for w in words if w.end is not None]
        if word_ends:
            last_end = max(word_ends)
            end = last_end if end is None else max(end, last_end)
    if begin is None:
        return None
    if end is not None and end < begin:
        end = begin
    text = _join_words(words) if words else _plain_text(p)
    bg: BackgroundLine | None = None
    for child in p:
        if (_attr(child, "role") or "").strip().lower() == "x-bg":
            parsed_bg = _parse_bg(child, begin, end)
            if parsed_bg is not None:
                bg = parsed_bg
    side = duet.side_for(_attr(p, "agent"))
    return Line(ms=begin, text=text, words=tuple(words), end=end, side=side, bg=bg)


def _line_chars(line: Line) -> int:
    """Character cost of `line` (text, words, and optional bg) for `MAX_LYRICS_CHARS`."""
    total = len(line.text) + sum(len(w.text) for w in line.words)
    if line.bg is not None:
        total += len(line.bg.text) + sum(len(w.text) for w in line.bg.words)
    return total


# fuzz-target
def parse_ttml(text: str) -> TimedLyrics | None:
    """Parse UTF-8 TTML `text` into `TimedLyrics`, or None when invalid or empty."""
    parser = ET.XMLParser(target=_NoDoctypeBuilder())
    try:
        parser.feed(text)
        root = parser.close()
    except (ET.ParseError, ValueError, RecursionError):
        return None
    if _local(root.tag) != "tt":
        return None
    duet = _DuetTracker(_agent_types(root))
    lines: list[Line] = []
    word_count = 0
    char_count = 0
    for p in _iter_paragraphs(root):
        line = _parse_paragraph(p, duet)
        if line is None:
            continue
        added_words = len(line.words) + (0 if line.bg is None else len(line.bg.words))
        added_chars = _line_chars(line)
        if (
            len(lines) + 1 > MAX_LINES
            or word_count + added_words > MAX_WORDS
            or char_count + added_chars > MAX_LYRICS_CHARS
        ):
            break
        lines.append(line)
        word_count += added_words
        char_count += added_chars
    if not lines:
        return None
    lines.sort(key=lambda item: item.ms)
    return TimedLyrics(tuple(lines))


def read_ttml(path: Path) -> TimedLyrics | None:
    """Read and parse the regular TTML file at `path`; None when unreadable or empty."""
    text = rl_files.read_text_capped(path, MAX_TTML_BYTES)
    return None if text is None else parse_ttml(text)
