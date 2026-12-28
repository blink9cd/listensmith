"""A track's lyrics in order, from its sidecar files and its tags.

`lyrics_for` takes the first of: a `<stem>.lrc` with a timed line, the file's SYLT, the
untimed text of a stampless `.lrc`, a `<stem>.txt` sidecar, and the tags' unsynced lyrics.
Else None. A timed `.lrc` beats SYLT even where both exist, because the `.lrc` can
carry word stamps and SYLT never does.

The `.lrc` is read by `rl_lrc.read_lrc` and the `.txt` by `read_sidecar`, both through
`rl_files.read_text_capped`: opened once without following a symlink and without
blocking, checked as a regular file through that descriptor, and read at most one byte
past the 1 MiB cap, then decoded as UTF-8 with a BOM dropped. So a sidecar that is a
symlink (which could point out of the music roots, so it is never followed, as with
`rl_art`'s folder covers), a FIFO, over the cap, or not UTF-8 is treated as absent. One
that exists (`os.path.lexists`) but reads as None is named to `on_problem` by class
(`lrc_unreadable`, `txt_unreadable`), never by path. A blank sidecar is no lyrics, not a
problem, just as blank unsynced tags are none.

Entry point assumptions: imported only, with `src/` on `sys.path` and the audio path
already confined by `rl_roots.resolve_inside`, so its folder is inside a root.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Final

import rl_files
import rl_lrc
import rl_ttml
from rl_tags import FileTags
from rl_types import Lyrics, TimedLyrics, UntimedLyrics

#: The largest `.txt` read: the `.lrc` cap, 1 MiB.
MAX_SIDECAR_BYTES: Final = rl_lrc.MAX_LRC_BYTES
#: The sidecar suffixes, and the problem class each names when present but unreadable.
TTML_SUFFIX: Final = ".ttml"
LRC_SUFFIX: Final = ".lrc"
TXT_SUFFIX: Final = ".txt"
TTML_UNREADABLE: Final = "ttml_unreadable"
LRC_UNREADABLE: Final = "lrc_unreadable"
TXT_UNREADABLE: Final = "txt_unreadable"


def read_sidecar(path: Path) -> str | None:
    """The UTF-8 text of the regular file at `path`, a BOM dropped; None when unreadable.

    None whenever `rl_files.read_text_capped` refuses the file at `MAX_SIDECAR_BYTES`:
    unreadable, not a regular file, over the cap, or not UTF-8.
    """
    return rl_files.read_text_capped(path, MAX_SIDECAR_BYTES)


def _present(audio: Path, suffix: str) -> Path | None:
    """`<stem><suffix>` beside `audio` when an entry is there; None when missing.

    Any entry counts, a dangling symlink included (`os.path.lexists`), which is what tells
    a missing sidecar from an unreadable one.
    """
    path = audio.with_suffix(suffix)
    return path if os.path.lexists(path) else None


def _ttml(audio: Path, on_problem: Callable[[str], None]) -> TimedLyrics | None:
    """The `.ttml` beside `audio`; `ttml_unreadable` named when present but unread."""
    path = _present(audio, TTML_SUFFIX)
    if path is None:
        return None
    lyrics = rl_ttml.read_ttml(path)
    if lyrics is None:
        on_problem(TTML_UNREADABLE)
    return lyrics


def _lrc(
    audio: Path, on_problem: Callable[[str], None]
) -> TimedLyrics | UntimedLyrics | None:
    """The `.lrc` beside `audio`; `lrc_unreadable` named when present but unread."""
    path = _present(audio, LRC_SUFFIX)
    if path is None:
        return None
    lyrics = rl_lrc.read_lrc(path)
    if lyrics is None:
        on_problem(LRC_UNREADABLE)
    return lyrics


def _txt(audio: Path, on_problem: Callable[[str], None]) -> str | None:
    """The `.txt` beside `audio`; `txt_unreadable` named when present but unread."""
    path = _present(audio, TXT_SUFFIX)
    if path is None:
        return None
    text = read_sidecar(path)
    if text is None:
        on_problem(TXT_UNREADABLE)
    return text


def _untimed(text: str | None) -> UntimedLyrics | None:
    """`text` as untimed lyrics, or None when it is absent or blank."""
    return UntimedLyrics(text) if text is not None and text.strip() else None


def lyrics_for(
    audio: Path,
    tags: FileTags,
    *,
    on_problem: Callable[[str], None] = lambda _cls: None,
) -> Lyrics:
    """The lyrics of the confined file `audio`, whose tags are `tags`, in priority order.

    `on_problem` is called with a sidecar's problem class when it exists but cannot be
    read; it never receives a path or any lyric text.
    """
    ttml = _ttml(audio, on_problem)
    if ttml is not None:
        return ttml
    lrc = _lrc(audio, on_problem)
    if isinstance(lrc, TimedLyrics):
        return lrc
    if tags.sylt is not None:
        return tags.sylt
    stampless = _untimed(None if lrc is None else lrc.text)
    if stampless is not None:
        return stampless
    txt = _untimed(_txt(audio, on_problem))
    if txt is not None:
        return txt
    return _untimed(tags.unsynced)
