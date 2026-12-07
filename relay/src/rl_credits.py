"""Credit lines hidden from the lyrics the relay serves; the files are never changed.

Downloaded lyrics often open with credit lines, most often the Chinese labels lyrics sites
add (作词, 作曲, 编曲) and sometimes English ones ("Written by:") or a bare URL. Those
lines are timed in an `.lrc`, so they played as the song's first lyrics. `hide_credits`
drops every line a pattern matches, from timed and untimed lyrics alike; a
dropped timed line leaves nothing in its place, so credits at the top of a song give
way to the page's intro mark. The defaults need a label and its colon, or a line that
is only a URL, so a lyric that merely mentions writing or a website is kept. The config's
`hide_lyric_lines` replaces them, and an empty list turns the filter off (relay.md).

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import replace
from typing import Final, TypeAlias

from rl_types import Lyrics, TimedLyrics, UntimedLyrics

#: Compiled patterns, any one of which hides a line.
Patterns: TypeAlias = tuple[re.Pattern[str], ...]

#: Chinese credit labels, simplified and traditional: lyrics, music, arrangement,
#: producer, supervising producer, mixing, mastering, recording, and backing vocals.
_CHINESE_LABELS: Final = (
    "作词|作詞|作曲|编曲|編曲|词|詞|曲|制作人|製作人|监制|監製|混音|母带|母帶"
    "|录音|錄音|和声|和聲"
)
#: English credit labels, each needing its colon.
_ENGLISH_LABELS: Final = (
    "lyrics|lyrics by|lyricist|words|words by|written by|writers?|composers?"
    "|composed by|music|music by|arrangers?|arranged by|producers?|produced by"
)
#: The default patterns: a credit label and a colon, ASCII or full-width, or a line
#: that is only a URL. Plain strings, the form `hide_lyric_lines` takes in the config.
DEFAULT_PATTERNS: Final[tuple[str, ...]] = (
    rf"^\s*(?:{_CHINESE_LABELS})\s*[:：]",
    rf"(?i)^\s*(?:{_ENGLISH_LABELS})\s*[:：]",
    r"(?i)^\s*(?:https?://|www\.)\S+\s*$",
)


def compile_patterns(patterns: Sequence[str]) -> Patterns:
    """Each of `patterns` compiled; ValueError names the first that will not compile.

    The error names the pattern by its place, counted from 1, and the regex engine's
    reason, never the text, so a config error reads the same in any log.
    """
    compiled = []
    for place, pattern in enumerate(patterns, start=1):
        try:
            compiled.append(re.compile(pattern))
        except re.error as error:
            raise ValueError(
                f"pattern {place} is not a valid regular expression ({error.msg})"
            ) from None
    return tuple(compiled)


#: The defaults, compiled once: what the table uses unless told otherwise.
DEFAULTS: Final[Patterns] = compile_patterns(DEFAULT_PATTERNS)


def is_credit(text: str, patterns: Patterns) -> bool:
    """Whether any of `patterns` finds a match in the line `text`."""
    return any(pattern.search(text) for pattern in patterns)


def _hide_timed(lyrics: TimedLyrics, patterns: Patterns) -> Lyrics:
    """`lyrics` without its credit lines; None when nothing else is left."""
    kept = tuple(line for line in lyrics.lines if not is_credit(line.text, patterns))
    if len(kept) == len(lyrics.lines):
        return lyrics
    return replace(lyrics, lines=kept) if kept else None


def _hide_untimed(lyrics: UntimedLyrics, patterns: Patterns) -> Lyrics:
    """`lyrics` without its credit lines, nor the blank lines they led; None if blank.

    Line endings are kept as written. Blank lines are dropped only at the very top, where
    credits leave them, so the spacing between verses stays as it was.
    """
    lines = lyrics.text.splitlines(keepends=True)
    kept = [line for line in lines if not is_credit(line, patterns)]
    if len(kept) == len(lines):
        return lyrics
    while kept and not kept[0].strip():
        kept.pop(0)
    return UntimedLyrics("".join(kept)) if kept else None


# fuzz-target
def hide_credits(lyrics: Lyrics, patterns: Patterns) -> Lyrics:
    """`lyrics` with every line a pattern matches dropped; the same object if none is.

    Timed and untimed lyrics alike. Lyrics left with no line become None, so a file
    holding only credits counts as no lyrics.
    """
    if isinstance(lyrics, TimedLyrics):
        return _hide_timed(lyrics, patterns)
    if isinstance(lyrics, UntimedLyrics):
        return _hide_untimed(lyrics, patterns)
    return None
