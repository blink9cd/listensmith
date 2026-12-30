"""What the read routes answer: the page's files, and a shown track's lyrics and artist.

`load_static` reads the page's files once, at start, with each one's content type, and
`CSP` is the policy every answer carries for them. `build_id` names those files as read, and
`build_frame` is the `build` event each stream opens with, so a page told a different id
on reconnect knows the relay now serves newer files.

`lyrics_json` is what `/lyrics/<key>` answers: `{"kind": "timed", "lines": [...]}` with
each line's `ms`, `text` and `words` (empty when the line has no word stamps),
`{"kind": "untimed", "text": ...}`, or `{"kind": "none"}`. `artist_json` is the record the
page's `panes.js` reads from `/artist/<key>`: the name, the summary and page link (or
null), whether `/artist-photo/<key>` answers, and the photo's credit (or null).

Entry point assumptions: imported only, with `src/` on `sys.path` through `rl_libs`;
pure functions with no side effects.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Final

import rl_libs  # noqa: F401 - puts linernotes' src/ on sys.path before ln_read
import rl_events
from ln_read import ArtistInfo
from rl_types import Line, Lyrics, TimedLyrics, Word


#: The page's own policy: everything from the relay, nothing from anywhere else, and no
#: framing, base element or form, which the page has none of.
CSP: Final = (
    "default-src 'self'; img-src 'self'; connect-src 'self'; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)
#: Each page file's type, by suffix. Text types state their charset; images do not.
CONTENT_TYPES: Final = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
}


#: The page's files, relative to `live/`: the only ones served, read once at start.
STATIC_FILES: Final = (
    "index.html",
    "live.css",
    "views.css",
    "tile_views.css",
    "picker.css",
    "controls.css",
    "lyrics_polish.css",
    "history_views.css",
    # The tab's icon and the home-screen icon from icons/'s outputs.
    "icon.svg",
    "apple-touch-icon.png",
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
    "page/timed_list.js",
    "page/lyrics_header.js",
    "page/timer.js",
    "page/art_hold.js",
    "page/palette.js",
    "page/art_theme.js",
    "page/cover_view.js",
    "page/lyrics_chrome.js",
    "page/lyrics_pane.js",
    "page/tiles.js",
    "page/render.js",
    "page/wall.js",
    "page/wall_pane.js",
    "page/idle_wall.js",
    "page/layouts.js",
    "page/checks.js",
    "page/when.js",
    "page/sparkline.js",
    "page/facts.js",
    "page/album.js",
    "page/album_view.js",
    "page/song.js",
    "page/status.js",
    "page/history.js",
    "page/answer_keepers.js",
    "page/lyrics_slot.js",
    "page/lyrics_over.js",
    "page/wall_tile.js",
    "page/tile_views.js",
    "page/picker_names.js",
    "page/picker_drawings.js",
    "page/picker_prefs.js",
    "page/media_filter.js",
    "page/setup_store.js",
    "page/copy_link.js",
    "page/scrub.js",
    "page/controls.js",
    "page/picker.js",
    "page/build.js",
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


#: The event each stream opens with, naming the page files the relay serves.
BUILD_EVENT: Final = "build"
#: How many hex digits of the files' SHA-256 the build id keeps: 64 bits, which no two
#: builds a page could meet will share by chance.
BUILD_ID_LENGTH: Final = 16


def build_id(static: Mapping[str, tuple[bytes, str]]) -> str:
    """A short hex name for the page's files `static`, as `load_static` read them.

    The same names and bytes always give the same id, in any order, so a relay restarted
    with unchanged files tells no page to reload. Each name and body goes in with its
    length first, so no name can trade characters with the bytes beside it.
    """
    digest = hashlib.sha256()
    for name in sorted(static):
        for part in (name.encode("utf-8"), static[name][0]):
            digest.update(len(part).to_bytes(8, "big"))
            digest.update(part)
    return digest.hexdigest()[:BUILD_ID_LENGTH]


def build_frame(static: Mapping[str, tuple[bytes, str]]) -> bytes:
    """The `build` event naming `static`, which every event stream opens with."""
    return rl_events.frame_event(BUILD_EVENT, {"id": build_id(static)})


def _word_json(word: Word) -> dict[str, object]:
    """One stamped word, omitting default fields so `.lrc` JSON stays compact."""
    item: dict[str, object] = {"ms": word.ms, "text": word.text}
    if word.end is not None:
        item["end"] = word.end
    if not word.space:
        item["space"] = False
    return item


def line_json(line: Line) -> dict[str, object]:
    """One timed line: its start, its text, words, and optional TTML metadata."""
    item: dict[str, object] = {
        "ms": line.ms,
        "text": line.text,
        "words": [_word_json(word) for word in line.words],
    }
    if line.end is not None:
        item["end"] = line.end
    if line.side is not None:
        item["side"] = line.side
    if line.bg is not None:
        bg: dict[str, object] = {
            "ms": line.bg.ms,
            "text": line.bg.text,
            "words": [_word_json(word) for word in line.bg.words],
        }
        if line.bg.end is not None:
            bg["end"] = line.bg.end
        item["bg"] = bg
    return item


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
