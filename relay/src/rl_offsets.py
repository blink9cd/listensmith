"""The lyrics nudge: the saved per-track table, the request, and the shift.

**The timing rule.** A served line or word stamp is `max(0, stamp_ms - total_ms)`, where
`total_ms` is the `.lrc`'s `[offset:]` tag (`TimedLyrics.tag_ms`) plus the track's saved
nudge, each clamped to `rl_types.OFFSET_LIMIT_MS` either way. So a positive total shows
lyrics sooner, the LRC sign. `shift_lyrics` applies it to timed lyrics only; untimed
lyrics are never shifted.

**The table.** `lyric_offsets.json` beside the relay's config (`table_path`), shaped
`{"version": 1, "offsets": {"<file path>": <int ms>}}`, owner-only in an owner-only
folder and replaced atomically, as `rl_config.write_config` writes. `OffsetTable` reads
it once, when the relay starts, and holds it in memory; each change rewrites it. A missing
file is an empty table. One that cannot be read (a symlink, not a regular file, gone
between the check and the read, over `MAX_TABLE_BYTES`, not UTF-8) or is not the shape
above is an empty table, its problem named by class to `on_problem`
(`OFFSETS_UNREADABLE`, `OFFSETS_MALFORMED`), and is replaced on the next change. An entry at 0 is removed. A new track past `MAX_ENTRIES`, or
a change that would take the file past `MAX_TABLE_BYTES` (which a restart would refuse
whole), is refused with `TableFull`; changes to existing entries still work.

**The request.** `POST /1/lyrics-offset` carries `{"key": ..., "step": ...}` within
`MAX_REQUEST_BYTES`; `parse_request` reads it and `next_nudge` turns a step into the
new nudge. `STEP_MS` is the one place the step's size lives: clients send the word.

Entry point assumptions: imported only, with `src/` on `sys.path`. A changed entry is
swapped in whole, after its save, so `get` needs no lock; callers serialize `step`
(`rl_relay.Relay.nudge_lyrics` runs under the relay's lock).
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Final

import rl_libs  # noqa: F401 - puts the store on sys.path
import rl_files
from rl_types import (
    OFFSET_LIMIT_MS,
    BackgroundLine,
    Line,
    Lyrics,
    TimedLyrics,
    Word,
    clamp_offset_ms,
)

import atomic_write
import store_config

#: The table's file name, in the folder `store_config.config_dir` names.
FILE_NAME: Final = "lyric_offsets.json"
#: The table's shape version.
VERSION: Final = 1
#: How far one `earlier` or `later` moves the nudge, in ms.
STEP_MS: Final = 250
#: The furthest the nudge moves either way, in ms: the tag's limit too.
LIMIT_MS: Final = OFFSET_LIMIT_MS
#: The most tracks the table holds; read at call time, so a test can lower it.
MAX_ENTRIES: Final = 10_000
#: The largest table file read or written; read at call time, so a test can lower it.
MAX_TABLE_BYTES: Final = 1024 * 1024
#: The largest request body the route reads.
MAX_REQUEST_BYTES: Final = 512
#: Each step a request may name, and the nudge change it makes; `RESET` sets it to 0.
STEPS: Final = {"earlier": STEP_MS, "later": -STEP_MS}
RESET: Final = "reset"
#: The problem classes the table names, never with a path.
OFFSETS_UNREADABLE: Final = "offsets_unreadable"
OFFSETS_MALFORMED: Final = "offsets_malformed"
OFFSETS_UNWRITABLE: Final = "offsets_unwritable"
#: The keys a request and a table file hold, exactly.
_REQUEST_KEYS: Final = frozenset({"key", "step"})
_TABLE_KEYS: Final = frozenset({"version", "offsets"})


class TableFull(Exception):
    """The table cannot take this change: too many tracks, or too many bytes."""


def table_path(home: Path) -> Path:
    """The table file under `home`, beside the relay's config."""
    return store_config.config_dir(home) / FILE_NAME


def _shift_ms(ms: int, total_ms: int) -> int:
    """One stamp shifted by `total_ms`, never below 0."""
    return max(0, ms - total_ms)


def _shift_opt(ms: int | None, total_ms: int) -> int | None:
    """Shift an optional stamp, preserving None."""
    return None if ms is None else _shift_ms(ms, total_ms)


def _shift_words(words: tuple[Word, ...], total_ms: int) -> tuple[Word, ...]:
    """Shift each word's start and optional end, preserving `space`."""
    return tuple(
        Word(_shift_ms(w.ms, total_ms), w.text, _shift_opt(w.end, total_ms), w.space)
        for w in words
    )


def _shift_line(line: Line, total_ms: int) -> Line:
    """`line`, its words, and any backing vocal shifted by `total_ms`."""
    bg = (
        None
        if line.bg is None
        else BackgroundLine(
            _shift_ms(line.bg.ms, total_ms),
            line.bg.text,
            _shift_words(line.bg.words, total_ms),
            _shift_opt(line.bg.end, total_ms),
        )
    )
    return Line(
        _shift_ms(line.ms, total_ms),
        line.text,
        _shift_words(line.words, total_ms),
        end=_shift_opt(line.end, total_ms),
        side=line.side,
        bg=bg,
    )


def shift_lyrics(lyrics: Lyrics, nudge_ms: int) -> Lyrics:
    """`lyrics` as served with `nudge_ms`: timed stamps moved by the tag plus the nudge.

    Untimed lyrics, no lyrics, and a total of 0 come back as they are. Shifted lyrics
    carry `tag_ms` 0, since the tag is spent. Clamping at 0 only merges equal times, so
    the stamps stay in order.
    """
    if not isinstance(lyrics, TimedLyrics):
        return lyrics
    total_ms = clamp_offset_ms(lyrics.tag_ms) + clamp_offset_ms(nudge_ms)
    if total_ms == 0:
        return lyrics
    lines = tuple(_shift_line(line, total_ms) for line in lyrics.lines)
    return replace(lyrics, lines=lines, tag_ms=0)


def next_nudge(current_ms: int, step: str) -> int:
    """The nudge after `step` from `current_ms`, clamped to `LIMIT_MS` either way."""
    if step == RESET:
        return 0
    return max(-LIMIT_MS, min(LIMIT_MS, current_ms + STEPS[step]))


def parse_request(body: bytes) -> tuple[str, str] | None:
    """The key and step a request body names; None when it is not exactly that.

    The body must be a UTF-8 JSON object holding `key` (a string) and `step` (one of
    `STEPS` or `RESET`) and nothing else.
    """
    try:
        document = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    if not isinstance(document, dict) or set(document) != _REQUEST_KEYS:
        return None
    key, step = document["key"], document["step"]
    if not isinstance(key, str) or (step not in STEPS and step != RESET):
        return None
    return key, step


def _is_offset(value: object) -> bool:
    """Whether `value` is an int (not a bool) a saved nudge may hold."""
    return type(value) is int and -LIMIT_MS <= value <= LIMIT_MS


def offsets_of(document: object) -> dict[str, int] | None:
    """The nonzero nudges a parsed table file holds; None when it is wrongly shaped."""
    if not isinstance(document, dict) or set(document) != _TABLE_KEYS:
        return None
    version, offsets = document["version"], document["offsets"]
    if type(version) is not int or version != VERSION:
        return None
    if not isinstance(offsets, dict) or len(offsets) > MAX_ENTRIES:
        return None
    if not all(path and _is_offset(ms) for path, ms in offsets.items()):
        return None
    return {path: ms for path, ms in offsets.items() if ms != 0}


def table_bytes(offsets: Mapping[str, int]) -> bytes:
    """The table file for `offsets`, ASCII JSON, so any path string encodes."""
    document = {"version": VERSION, "offsets": dict(sorted(offsets.items()))}
    return (json.dumps(document, indent=1) + "\n").encode("ascii")


class OffsetTable:
    """The saved nudges, by file path; with no path, held in memory and never saved."""

    def __init__(
        self,
        path: Path | None,
        *,
        on_problem: Callable[[str], None] = lambda _cls: None,
    ) -> None:
        """The table at `path`, read now; a problem with it is named to `on_problem`."""
        self.path = path
        self.on_problem = on_problem
        self._offsets: Mapping[str, int] = {} if path is None else self._load(path)

    def _load(self, path: Path) -> dict[str, int]:
        """The nudges saved at `path`; empty, the problem named, when it cannot be used."""
        if not os.path.lexists(path):
            return {}
        text = rl_files.read_text_capped(path, MAX_TABLE_BYTES)
        if text is None:
            self.on_problem(OFFSETS_UNREADABLE)
            return {}
        try:
            offsets = offsets_of(json.loads(text))
        except (ValueError, RecursionError):
            offsets = None
        if offsets is None:
            self.on_problem(OFFSETS_MALFORMED)
            return {}
        return offsets

    def get(self, file_path: str) -> int:
        """The saved nudge for `file_path`, 0 when none."""
        return self._offsets.get(file_path, 0)

    def step(self, file_path: str, step: str) -> int:
        """Apply `step` to `file_path`'s nudge, save the table, and answer the new nudge.

        Raises `TableFull` for a new track past `MAX_ENTRIES` or a table past
        `MAX_TABLE_BYTES`, and the OSError of a failed save; either way nothing held
        changes.
        """
        current = self._offsets
        nudge = next_nudge(current.get(file_path, 0), step)
        if nudge == current.get(file_path, 0):
            return nudge
        changed = {path: ms for path, ms in current.items() if path != file_path}
        if nudge != 0:
            if file_path not in current and len(current) >= MAX_ENTRIES:
                raise TableFull("too many tracks")
            changed[file_path] = nudge
        self._save(changed)
        self._offsets = changed
        return nudge

    def _save(self, offsets: Mapping[str, int]) -> None:
        """Write `offsets` atomically, owner-only, unless the table is memory-only."""
        data = table_bytes(offsets)
        if len(data) > MAX_TABLE_BYTES:
            raise TableFull("too many bytes")
        if self.path is None:
            return
        store_config.make_private_folder(self.path.parent)
        atomic_write.replace_bytes(self.path, data, mode=store_config.FILE_MODE)
