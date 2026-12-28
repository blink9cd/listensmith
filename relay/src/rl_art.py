"""A track's art in order: embedded, then the album folder's cover, then linernotes'.

`art_for` takes the first of: the file's first embedded picture (front cover first, as
`rl_tags` orders them), a `cover`, `folder` or `front` image beside the file, and, when
no file was read (a stream, or a path the roots check refused or that is missing), the
cover linernotes holds by catalog ID and then by artist and album. A file that was
read never falls through to linernotes. Else None, and the page draws its placeholder.

Only JPEG, PNG, and WebP are served, recognized by `rl_files.sniff` from their first bytes, and
an image file is read through `rl_files.read_regular_capped`, at most
`rl_tags.MAX_ART_BYTES` plus one byte, so an over-cap file is refused without being read
whole. A folder cover is read only from the playing file's own folder,
which `rl_roots.resolve_inside` already confined, and never through a symlink, which could
point out of the music roots.

Entry point assumptions: imported only, with `src/` on `sys.path` through `rl_libs`.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Final

import rl_libs  # noqa: F401 - puts linernotes' src/ on sys.path before ln_read
import ln_read
import rl_files
import rl_tags
from ln_types import Paths
from rl_types import Art

#: An image file's names, in the order they win: stem first, then suffix.
COVER_STEMS: Final = ("cover", "folder", "front")
COVER_SUFFIXES: Final = (".jpg", ".jpeg", ".png")
#: Each cover file name, lower-cased, with its rank in the winning order.
_COVER_RANKS: Final = {
    stem + suffix: rank
    for rank, (stem, suffix) in enumerate(
        (stem, suffix) for stem in COVER_STEMS for suffix in COVER_SUFFIXES
    )
}


def read_image(path: Path, *, follow_symlinks: bool) -> Art | None:
    """The image at `path` when it is a regular file within the cap that sniffs as one.

    Read through `rl_files.read_regular_capped` (with `O_NOFOLLOW` unless
    `follow_symlinks`), so the file checked is the file read and an over-cap one is never
    read whole. Any failure answers None, so one unreadable image falls to the next.
    """
    data = rl_files.read_regular_capped(
        path, rl_tags.MAX_ART_BYTES, follow_symlinks=follow_symlinks
    )
    content_type = None if data is None else rl_files.sniff(data)
    return None if data is None or content_type is None else Art(data, content_type)


def _cover_names(folder: Path) -> list[str]:
    """The cover-named entries of `folder` in the order they win; [] when unreadable."""
    try:
        names = [entry.name for entry in os.scandir(folder)]
    except OSError:
        return []
    covers = [name for name in names if name.lower() in _COVER_RANKS]
    return sorted(covers, key=lambda name: (_COVER_RANKS[name.lower()], name))


def folder_cover(folder: Path) -> Art | None:
    """The first cover image in `folder` that reads, matched without regard to case."""
    for name in _cover_names(folder):
        art = read_image(folder / name, follow_symlinks=False)
        if art is not None:
            return art
    return None


def art_for(
    audio: Path | None,
    tags: rl_tags.FileTags | None,
    *,
    ln_paths: Paths,
    catalog_id: str | None,
    artist: str,
    album: str | None,
    catalog_provider: str | None = None,
) -> Art | None:
    """A track's art in order; `audio` is the confined file, None when none was read.

    Raises:
        ln_overrides.OverrideError, sqlite3.Error: from `ln_read.cover_for`, on
            purpose: a broken overrides file or cache must surface, and the caller logs
            it by class. Every other failure answers None.
    """
    if tags is not None and tags.pictures:
        return tags.pictures[0]
    if audio is not None:
        return folder_cover(audio.parent)
    held = ln_read.cover_for(
        ln_paths,
        catalog_id=catalog_id,
        catalog_provider=catalog_provider,
        artist=artist,
        album=album,
    )
    # linernotes wrote the file or the listener named it, so a symlink there is followed.
    return None if held is None else read_image(held, follow_symlinks=True)
