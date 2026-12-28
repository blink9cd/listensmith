"""The read API the relay calls: what is held for an artist and a cover, and fetch-now.

`artist_info` and `cover_for` read the cache through `ln_store_read`'s read-only opener,
waiting up to `READ_TIMEOUT_S` for a lock, with the listener's overrides applied, so a
summary or photo override shows without a fetch and removing it restores what was
fetched. Neither creates the cache: with nothing held they answer None. `album_info`
reads an album's notes the same way. `recent_albums`
reads the store's newest albums the same way, for the live page's cover wall, and answers
`()` with no store. `fetch_now` is the entry point for `playing_now`: it takes the run
lock as a watch pass does and, finding it held, answers "skipped" at once rather than
block the relay; a network failure comes back as a "failed" outcome, never an exception.

Every cache read raises `OverrideError` when the overrides file cannot be read or holds a bad
entry, because the listener's answers are the one thing linernotes will not guess past.

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import ln_album
import ln_album_cache
import ln_artist
import ln_cache
import ln_cover
import ln_libs  # noqa: F401 - puts run_lock on sys.path
import ln_names
import ln_overrides
import ln_paths
import ln_run
import ln_store_read
from ln_http import Fetcher
from ln_names import artist_key
from ln_store_read import RecentAlbum
from ln_types import (
    AlbumOverride,
    AlbumRequest,
    ArtistOverride,
    ArtistSeed,
    Context,
    Credit,
    Outcome,
    Paths,
)

import run_lock
import store_config

#: The detail of a fetch-now that found a bulk run or a watch pass holding the lock.
LOCK_HELD: Final = "a run holds the lock; try again in a minute"
#: How long a read waits for a writer's lock on the cache or the store.
READ_TIMEOUT_S: Final = 2.0
#: The state of an artist the listener has ruled on but no run has fetched yet.
PENDING: Final = "pending"


@dataclass(frozen=True)
class ArtistInfo:
    """What is held for one artist, overrides applied.

    `photo` is a file under `photos/` or, for an override, `overrides/`. `credit` is None
    for an override photo given no credit text; one given credit text has `license` ""
    and the listener's text as its `author`. A fetched credit's `image_url` is "": the
    cache keeps the file, not the URL it came from.
    """

    name: str
    state: str
    mbid: str | None
    summary: str | None
    page_url: str | None
    photo: Path | None
    credit: Credit | None


def open_context(paths: Paths, fetch: Fetcher, now: Callable[[], int]) -> Context:
    """A run's `Context`: the cache opened for writing and the overrides read fresh."""
    overrides = ln_overrides.load(paths)
    return Context(
        fetch=fetch,
        cache=ln_cache.open_cache(paths.cache_db),
        paths=paths,
        overrides=overrides,
        now=now,
    )


def _existing(path: Path) -> Path | None:
    """`path` when it is a file, else None."""
    return path if path.is_file() else None


def _fetched_photo(paths: Paths, row: sqlite3.Row) -> tuple[Path | None, Credit | None]:
    """The fetched photo and its credit, when the row has one still on disk."""
    photo = _existing(paths.photos / row["photo_file"]) if row["photo_file"] else None
    if photo is None:
        return None, None
    credit = Credit(
        license=row["photo_license"] or "",
        author=row["photo_author"] or "",
        source_url=row["photo_source"] or "",
        nonfree=bool(row["photo_nonfree"]),
        image_url="",
    )
    return photo, credit


def _override_photo(
    paths: Paths, override: ArtistOverride
) -> tuple[Path | None, Credit | None]:
    """The listener's photo and the credit text they gave, when the file is in place."""
    photo = _existing(paths.overrides_dir / (override.photo or ""))
    if photo is None or override.photo_credit is None:
        return photo, None
    credit = Credit(
        license="",
        author=override.photo_credit,
        source_url="",
        nonfree=False,
        image_url="",
    )
    return photo, credit


def _state(row: sqlite3.Row | None, override: ArtistOverride | None) -> str:
    """The artist's state: a no-match ruling wins, then the row's, else pending."""
    if override is not None and override.no_match:
        return "no_match"
    return PENDING if row is None else str(row["state"])


def _merge(
    paths: Paths, row: sqlite3.Row | None, override: ArtistOverride | None
) -> ArtistInfo:
    """The row with the override laid over it; at least one of the two is given."""
    state = _state(row, override)
    # Only a sure row carries fetched facts; a pending artist has no row at all.
    held = row if state == "sure" else None
    summary = held["summary"] if held is not None else None
    page = held["page_url"] if held is not None else None
    photo, credit = _fetched_photo(paths, held) if held is not None else (None, None)
    mbid = row["mbid"] if row is not None and state != "no_match" else None
    name = str(row["name"]) if row is not None else ""
    if override is not None:
        name = name or override.name
        mbid = override.mbid or mbid
        if override.summary is not None:
            summary, page = override.summary, None
        if override.photo is not None:
            photo, credit = _override_photo(paths, override)
    return ArtistInfo(name, state, mbid, summary, page, photo, credit)


def artist_info(paths: Paths, name: str) -> ArtistInfo | None:
    """What is held for the artist `name`, overrides applied; None when nothing is."""
    key = artist_key(name)
    if not key:
        return None
    override = ln_overrides.load(paths).artists.get(key)
    conn = ln_store_read.open_readonly(paths.cache_db, timeout=READ_TIMEOUT_S)
    row = None
    if conn is not None:
        try:
            row = ln_cache.artist_row(conn, key)
        finally:
            conn.close()
    if row is None and override is None:
        return None
    return _merge(paths, row, override)


@dataclass(frozen=True)
class AlbumInfo:
    """What is held for one album: its release group's year, tracks and Wikipedia summary.

    `page_url` is the summary's Wikipedia page, its credit. `tracks` is the release's
    titles in order, `()` when unknown. The contract of item 28's round two.
    """

    artist: str
    album: str
    state: str
    mbid: str | None
    year: int | None
    summary: str | None
    page_url: str | None
    tracks: tuple[str, ...]


def _album_state(row: sqlite3.Row | None, override: AlbumOverride | None) -> str:
    """The album's state: a no-match ruling wins, then the row's, else pending."""
    if override is not None and override.no_match:
        return "no_match"
    return PENDING if row is None else str(row["state"])


def _merge_album(
    row: sqlite3.Row | None,
    override: AlbumOverride | None,
    artist: str,
    album: str,
) -> AlbumInfo:
    """A cached album row with any override laid over it; at least one is given."""
    state = _album_state(row, override)
    held = row if state == "sure" else None
    mbid = held["mbid"] if held is not None else None
    year = held["year"] if held is not None else None
    summary = held["summary"] if held is not None else None
    page = held["page_url"] if held is not None else None
    tracks = ln_album_cache.tracks_of(held["tracks"]) if held is not None else ()
    shown_artist = str(row["artist"]) if row is not None else ""
    shown_album = str(row["album"]) if row is not None else ""
    if override is not None:
        shown_artist = shown_artist or override.artist or artist
        shown_album = shown_album or override.album or album
        if state != "no_match" and override.mbid is not None:
            mbid = override.mbid
        if override.summary is not None:
            summary, page = override.summary, None
    return AlbumInfo(
        artist=shown_artist,
        album=shown_album,
        state=state,
        mbid=mbid,
        year=year,
        summary=summary,
        page_url=page,
        tracks=tracks,
    )


def album_info(paths: Paths, artist: str, album: str) -> AlbumInfo | None:
    """What is held for `album` by `artist`, overrides applied; None when nothing is.

    It reads the cache read-only, waiting up to `READ_TIMEOUT_S`, and never creates it; a
    cache from before album notes (no albums table) holds nothing.
    """
    key = ln_names.album_cover_key(artist, album)
    override = ln_overrides.load(paths).albums.get(key)
    conn = ln_store_read.open_readonly(paths.cache_db, timeout=READ_TIMEOUT_S)
    row = None
    if conn is not None:
        try:
            row = ln_album_cache.album_row(conn, key)
        finally:
            conn.close()
    if row is None and override is None:
        return None
    return _merge_album(row, override, artist, album)


def _cover_keys(
    catalog_id: str | None,
    artist: str | None,
    album: str | None,
    catalog_provider: str | None = None,
) -> list[str]:
    """The keys a cover may be held under: the catalog one first, then the names'."""
    keys = []
    if catalog_id is not None:
        try:
            keys.append(ln_names.catalog_cover_key(catalog_id, catalog_provider))
        except ValueError:
            pass  # unusable catalog ID or provider; try the names
    if artist and album:
        keys.append(ln_names.album_cover_key(artist, album))
    return keys


def _held_file(
    paths: Paths,
    covers: dict[str, str],
    conn: sqlite3.Connection | None,
    names: tuple[str, str | None, str | None],
) -> Path | None:
    """The cover file held under `names` (key, artist, album): the override's, else a row's."""
    key = names[0]
    image = ln_overrides.cover_image(covers, *names)
    if image is not None:
        return _existing(paths.overrides_dir / image)
    row = ln_cache.cover_row(conn, key) if conn is not None else None
    if row is None or row["state"] != "held" or not row["file"]:
        return None
    return _existing(paths.covers / row["file"])


def cover_for(
    paths: Paths,
    *,
    catalog_id: str | None = None,
    catalog_provider: str | None = None,
    artist: str | None = None,
    album: str | None = None,
) -> Path | None:
    """The held cover for a listen, by catalog ID and then by names; None when none is."""
    keys = _cover_keys(catalog_id, artist, album, catalog_provider)
    if not keys:
        return None
    covers = dict(ln_overrides.load(paths).covers)
    conn = ln_store_read.open_readonly(paths.cache_db, timeout=READ_TIMEOUT_S)
    try:
        for key in keys:
            found = _held_file(paths, covers, conn, (key, artist, album))
            if found is not None:
                return found
        return None
    finally:
        if conn is not None:
            conn.close()


def recent_albums(paths: Paths, *, limit: int) -> tuple[RecentAlbum, ...]:
    """The store's `limit` most recently heard albums, newest first, read-only.

    The cover wall's list: corrections applied, waiting up to `READ_TIMEOUT_S` for the
    store's lock; no store yet gives `()`.
    """
    return ln_store_read.recent_albums(
        paths.store_db, limit=limit, timeout_s=READ_TIMEOUT_S
    )


def fetch_now(
    home: Path,
    seed: ArtistSeed,
    *,
    fetch: Fetcher | None = None,
    now: Callable[[], int] = ln_run.epoch_now,
    retry_failed: bool = False,
) -> Outcome:
    """Fetch `seed` now under the run lock; "skipped" at once when a run holds it.

    The lock is tried first, so a held lock costs no wait on the cache. A held artist is
    skipped as in any run, and a failed one waits for its retry time unless `retry_failed`.

    `fetch` defaults to the paced real fetcher (`ln_host.real_fetch`). Its MusicBrainz
    pacing is kept in a file beside the run lock and read under it, so the one request a
    second holds across calls and across every process that fetches under the lock.
    """
    if fetch is None:  # pragma: no cover - real network seam
        import ln_host

        fetch = ln_host.real_fetch(home)
    paths = ln_paths.paths_for(home)
    store_config.make_private_folder(paths.root)
    lock = run_lock.acquire(paths.lock, mode=store_config.FILE_MODE)
    if lock is None:
        return Outcome(artist_key(seed.name), seed.name, "skipped", LOCK_HELD)
    with lock:
        ctx = open_context(paths, fetch, now)
        try:
            return ln_artist.fetch_artist(ctx, seed, retry_failed=retry_failed)
        finally:
            ctx.cache.close()


def fetch_album_now(
    home: Path,
    artist: str,
    album: str,
    *,
    fetch: Fetcher | None = None,
    now: Callable[[], int] = ln_run.epoch_now,
    retry_failed: bool = False,
) -> Outcome:
    """Fetch album notes for `(artist, album)` under the run lock; "skipped" if held."""
    if fetch is None:  # pragma: no cover - real network seam
        import ln_host

        fetch = ln_host.real_fetch(home)
    paths = ln_paths.paths_for(home)
    store_config.make_private_folder(paths.root)
    key = ln_names.album_cover_key(artist, album)
    lock = run_lock.acquire(paths.lock, mode=store_config.FILE_MODE)
    if lock is None:
        return Outcome(key, f"{artist} — {album}", "skipped", LOCK_HELD)
    with lock:
        ctx = open_context(paths, fetch, now)
        try:
            request = AlbumRequest(key=key, artist=artist, album=album)
            return ln_album.fetch_album(
                ctx, request, groups={}, retry_failed=retry_failed
            )
        finally:
            ctx.cache.close()


def fetch_cover_now(
    home: Path,
    *,
    catalog_provider: str | None = None,
    catalog_id: str | None = None,
    artist: str | None = None,
    album: str | None = None,
    artwork_url: str | None = None,
    fetch: Fetcher | None = None,
    now: Callable[[], int] = ln_run.epoch_now,
    retry_failed: bool = False,
) -> Outcome:
    """Fetch a cover now under the run lock; "skipped" when held, settled, or unaskable."""
    request = ln_cover.cover_request_for(
        catalog_provider=catalog_provider,
        catalog_id=catalog_id,
        artist=artist,
        album=album,
        artwork_url=artwork_url,
    )
    if request is None:
        return Outcome(
            "",
            f"{artist or '?'} / {album or '?'}",
            "skipped",
            ln_cover.NOTHING_TO_LOOK_UP,
        )
    if fetch is None:  # pragma: no cover - real network seam
        import ln_host

        fetch = ln_host.real_fetch(home)
    paths = ln_paths.paths_for(home)
    store_config.make_private_folder(paths.root)
    lock = run_lock.acquire(paths.lock, mode=store_config.FILE_MODE)
    if lock is None:
        return Outcome(
            request.key,
            f"{request.artist or '?'} / {request.album or '?'}",
            "skipped",
            LOCK_HELD,
        )
    with lock:
        ctx = open_context(paths, fetch, now)
        try:
            return ln_cover.fetch_cover(ctx, request, retry_failed=retry_failed)
        finally:
            ctx.cache.close()
