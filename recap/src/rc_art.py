"""Read-only local artist photo and album cover loader for `listensmith recap`.

Resolves cached artist photos and album covers from `linernotes` (read-only) plus
local folder cover images beside listened audio files, and encodes them as bounded
inline `data:image/...;base64,...` URIs so the recap HTML remains 100% offline.

Entry point assumptions: imported only, with `src/` on `sys.path` via `rc_libs`.
"""

from __future__ import annotations

import base64
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import rc_libs  # noqa: F401 - puts linernotes and relay modules on sys.path
import ln_overrides
import ln_paths
import ln_read
import ln_types
import rl_files
import rl_tags
import store_config
from rc_read import Listen
from rc_stats import RecapReport

#: Per-image raw byte cap so embedded offline HTML stays fast and compact.
DEFAULT_MAX_IMAGE_BYTES: Final = 2 * 1024 * 1024

#: Compilation album-artist label allowed to fall back across track artists by album title.
_COMPILATION_ARTIST: Final = "Various Artists"

#: Common local folder cover filenames checked beside an audio file.
_FOLDER_COVER_NAMES: Final = (
    "cover.jpg",
    "cover.jpeg",
    "cover.png",
    "cover.webp",
    "folder.jpg",
    "folder.png",
    "front.jpg",
    "front.png",
)


@dataclass(frozen=True)
class RecapArt:
    """Inline `data:` URIs for artist photos and album covers in one recap."""

    artist_photos: Mapping[str, str]
    album_covers: Mapping[tuple[str, str], str]


EMPTY_ART: Final = RecapArt(artist_photos={}, album_covers={})


def linernotes_paths_for_store(store_db_path: Path) -> ln_types.Paths:
    """Derive linernotes cache paths beside `store_db_path` without reading host config."""
    data = store_db_path.parent
    root = data / ln_paths.ROOT_NAME
    return ln_types.Paths(
        root=root,
        cache_db=root / "linernotes.sqlite3",
        photos=root / "photos",
        covers=root / "covers",
        overrides_file=root / "overrides.toml",
        overrides_dir=root / "overrides",
        lock=root / "run.lock",
        pace=root / "musicbrainz.last",
        store_db=data / store_config.DATABASE_NAME,
    )


def image_mime(head: bytes) -> str | None:
    """Identify JPEG, PNG, or WebP from leading magic bytes; None otherwise."""
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return None


def encode_image_bytes(
    raw: bytes, *, max_bytes: int = DEFAULT_MAX_IMAGE_BYTES
) -> str | None:
    """Encode raw JPEG/PNG/WebP bytes under `max_bytes` as a `data:` URI."""
    if not raw or len(raw) > max_bytes:
        return None
    mime = image_mime(raw[:12])
    if mime is None:
        return None
    encoded = base64.b64encode(raw).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def encode_image_file(
    path: Path, *, max_bytes: int = DEFAULT_MAX_IMAGE_BYTES
) -> str | None:
    """Read a regular non-symlink image file under `max_bytes` as a `data:` URI."""
    raw = rl_files.read_regular_capped(path, max_bytes)
    if raw is None:
        return None
    return encode_image_bytes(raw, max_bytes=max_bytes)


def _folder_cover_for(listen: Listen) -> Path | None:
    """Return the first local folder cover image beside `listen.file_path`, if any."""
    if listen.file_path is None:
        return None
    folder = Path(listen.file_path).parent
    for name in _FOLDER_COVER_NAMES:
        candidate = folder / name
        if not candidate.is_symlink() and candidate.is_file():
            return candidate
    return None


def _embedded_cover_for(listen: Listen, *, max_bytes: int) -> str | None:
    """Extract the first embedded cover picture from `listen.file_path`, if any."""
    if listen.file_path is None:
        return None
    tags = rl_tags.read_tags(Path(listen.file_path))
    if not tags.pictures:
        return None
    return encode_image_bytes(tags.pictures[0].data, max_bytes=max_bytes)


def _samples_by_album(
    listens: Sequence[Listen],
) -> tuple[dict[tuple[str, str], list[Listen]], dict[str, list[Listen]]]:
    """Index deduplicated candidate listens by `(artist, album)` and by `album`."""
    by_pair: dict[tuple[str, str], list[Listen]] = {}
    by_album: dict[str, list[Listen]] = {}
    seen_pair: set[tuple[str, str, str | None, str | None, str | None]] = set()
    seen_album: set[tuple[str, str | None, str | None, str | None]] = set()
    for listen in listens:
        if listen.album is None or (
            listen.catalog_id is None and listen.file_path is None
        ):
            continue
        p_sig = (
            listen.artist,
            listen.album,
            listen.catalog_id,
            listen.catalog_provider,
            listen.file_path,
        )
        if p_sig not in seen_pair:
            seen_pair.add(p_sig)
            by_pair.setdefault((listen.artist, listen.album), []).append(listen)
        a_sig = (
            listen.album,
            listen.catalog_id,
            listen.catalog_provider,
            listen.file_path,
        )
        if a_sig not in seen_album:
            seen_album.add(a_sig)
            by_album.setdefault(listen.album, []).append(listen)
    return by_pair, by_album


def _album_targets(report: RecapReport) -> list[tuple[str, str]]:
    """Distinct `(artist, album)` pairs displayed in the HTML recap."""
    targets: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    candidates = [(a.artist, a.album) for a in report.top_albums[:6]]
    for moment in (report.intro_track, report.closing_track):
        if moment is not None and moment.album is not None:
            candidates.append((moment.artist, moment.album))
    for pair in candidates:
        if pair not in seen:
            seen.add(pair)
            targets.append(pair)
    return targets


def _resolve_album_cover(
    artist: str,
    album: str,
    samples: Sequence[Listen],
    *,
    paths: ln_types.Paths | None,
    max_bytes: int,
) -> str | None:
    """Resolve one album's cover from linernotes cache, embedded audio tags, or folder art."""
    if paths is not None:
        lookups: list[tuple[str | None, str | None]] = [
            (s.catalog_id, s.catalog_provider)
            for s in samples
            if s.catalog_id is not None
        ] or [(None, None)]
        for cat_id, cat_provider in lookups:
            try:
                cached = ln_read.cover_for(
                    paths,
                    catalog_id=cat_id,
                    catalog_provider=cat_provider,
                    artist=artist,
                    album=album,
                )
            except (ln_overrides.OverrideError, sqlite3.Error):
                break
            if cached is not None:
                uri = encode_image_file(cached, max_bytes=max_bytes)
                if uri is not None:
                    return uri
    for sample in samples:
        embedded = _embedded_cover_for(sample, max_bytes=max_bytes)
        if embedded is not None:
            return embedded
        folder_cover = _folder_cover_for(sample)
        if folder_cover is not None:
            uri = encode_image_file(folder_cover, max_bytes=max_bytes)
            if uri is not None:
                return uri
    return None


def _artist_album_fallback(
    artist: str,
    listens: Sequence[Listen],
    album_covers: Mapping[tuple[str, str], str],
    by_pair: Mapping[tuple[str, str], list[Listen]],
    *,
    paths: ln_types.Paths | None,
    max_bytes: int,
) -> str | None:
    """Fall back to a cover from one of `artist`'s listened albums when no portrait exists."""
    for (cover_artist, _album), uri in album_covers.items():
        if cover_artist == artist:
            return uri
    seen: set[str] = set()
    for listen in listens:
        if listen.artist != artist or listen.album is None or listen.album in seen:
            continue
        seen.add(listen.album)
        samples = by_pair.get((artist, listen.album), ())
        found = _resolve_album_cover(
            artist, listen.album, samples, paths=paths, max_bytes=max_bytes
        )
        if found is not None:
            return found
    return None


def load_recap_art(
    report: RecapReport,
    listens: Sequence[Listen],
    *,
    paths: ln_types.Paths | None = None,
    max_bytes: int = DEFAULT_MAX_IMAGE_BYTES,
) -> RecapArt:
    """Resolve local artist photos and album covers for `report` without network I/O."""
    by_pair, by_album = _samples_by_album(listens)
    album_covers: dict[tuple[str, str], str] = {}
    for artist, album in _album_targets(report):
        samples: Sequence[Listen] = by_pair.get((artist, album), ())
        if not samples and artist == _COMPILATION_ARTIST:
            samples = by_album.get(album, ())
        cover_uri = _resolve_album_cover(
            artist, album, samples, paths=paths, max_bytes=max_bytes
        )
        if cover_uri is not None:
            album_covers[(artist, album)] = cover_uri

    artist_photos: dict[str, str] = {}
    for card in report.top_artists[:5]:
        photo_uri: str | None = None
        if paths is not None:
            try:
                info = ln_read.artist_info(paths, card.artist)
            except (ln_overrides.OverrideError, sqlite3.Error):
                info = None
            if info is not None and info.photo is not None:
                photo_uri = encode_image_file(info.photo, max_bytes=max_bytes)
        if photo_uri is None:
            photo_uri = _artist_album_fallback(
                card.artist,
                listens,
                album_covers,
                by_pair,
                paths=paths,
                max_bytes=max_bytes,
            )
        if photo_uri is not None:
            artist_photos[card.artist] = photo_uri

    return RecapArt(artist_photos=artist_photos, album_covers=album_covers)
