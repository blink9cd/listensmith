"""What the read routes answer: the page's files, and a shown track's lyrics and artist.

`load_static` reads the page's files once, at start, with each one's content type, and
`CSP` is the policy every answer carries for them.

`lyrics_json` is what `/lyrics/<key>` answers: `{"kind": "timed", "lines": [...]}` with
each line's `ms`, `text` and `words` (empty when the line has no word stamps),
`{"kind": "untimed", "text": ...}`, or `{"kind": "none"}`. `artist_json` is the record the
page's `panes.js` reads from `/artist/<key>`: the name, the summary and page link (or
null), whether `/artist-photo/<key>` answers, and the photo's credit (or null).

Entry point assumptions: imported only, with `src/` on `sys.path` through `rl_libs`;
pure functions with no side effects.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path, PurePosixPath
from typing import Final

import rl_libs  # noqa: F401 - puts linernotes' src/ on sys.path before ln_read
from ln_read import ArtistInfo
from rl_types import Line, Lyrics, TimedLyrics


#: The page's own policy: everything from the relay, nothing from anywhere else, and no
#: framing, base element or form, which the page has none of.
CSP: Final = (
    "default-src 'self'; img-src 'self'; connect-src 'self'; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)
#: Each page file's type, by suffix.
CONTENT_TYPES: Final = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
}


#: The page's files, relative to `live/`: the only ones served, read once at start.
STATIC_FILES: Final = (
    "index.html",
    "live.css",
    "page/position.js",
    "page/lyrics.js",
    "page/steps.js",
    "page/scroll.js",
    "page/clock.js",
    "page/awake.js",
    "page/idle_grace.js",
    "page/frame_loop.js",
    "page/manual_scroll.js",
    "page/panes.js",
    "page/lyrics_pane.js",
    "page/render.js",
    "page/stream.js",
    "page/main.js",
)


def load_static(live_dir: Path, names: Sequence[str]) -> dict[str, tuple[bytes, str]]:
    """Each of the page's files `names` under `live_dir`, as its bytes and type.

    Raises OSError when one is missing, so a broken page stops the start.
    """
    return {
        name: (
            live_dir.joinpath(name).read_bytes(),
            CONTENT_TYPES[PurePosixPath(name).suffix],
        )
        for name in names
    }


def line_json(line: Line) -> dict[str, object]:
    """One timed line: its start, its text, and each stamped word's start and text."""
    return {
        "ms": line.ms,
        "text": line.text,
        "words": [{"ms": word.ms, "text": word.text} for word in line.words],
    }


def lyrics_json(lyrics: Lyrics) -> dict[str, object]:
    """What `/lyrics/<key>` answers for `lyrics`."""
    if lyrics is None:
        return {"kind": "none"}
    if isinstance(lyrics, TimedLyrics):
        return {"kind": "timed", "lines": [line_json(line) for line in lyrics.lines]}
    return {"kind": "untimed", "text": lyrics.text}


def artist_json(info: ArtistInfo) -> dict[str, object]:
    """What `/artist/<key>` answers for `info`; `photo` says whether its photo route answers."""
    credit = info.credit
    return {
        "name": info.name,
        "summary": info.summary,
        "page_url": info.page_url,
        "photo": info.photo is not None,
        "credit": None
        if credit is None
        else {
            "author": credit.author,
            "license": credit.license,
            "source_url": credit.source_url,
        },
    }
