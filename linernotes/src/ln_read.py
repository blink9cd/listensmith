"""The read API the relay calls: what is held for an artist and a cover, and fetch-now.

`artist_info` and `cover_for` read the cache through a read-only connection with the
listener's overrides applied, so a summary or photo override shows without a fetch and
removing it restores what was fetched. Neither creates the cache: with nothing held they
answer None. `fetch_now` is L1's entry point for `playing_now`: it takes the run lock as a
watch pass does and, finding it held, answers "skipped" at once rather than block the
relay; a network failure comes back as a "failed" outcome, never an exception.

Every read raises `OverrideError` when the overrides file cannot be read or holds a bad
entry, because the listener's answers are the one thing linernotes will not guess past.

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import ln_artist
import ln_cache
import ln_libs  # noqa: F401 - puts run_lock on sys.path
import ln_names
import ln_overrides
import ln_paths
import ln_run
from ln_http import Fetcher
from ln_names import artist_key
from ln_types import ArtistOverride, ArtistSeed, Context, Credit, Outcome, Paths

import run_lock
import store_config

#: The detail of a fetch-now that found a bulk run or a watch pass holding the lock.
LOCK_HELD: Final = "a run holds the lock; try again in a minute"
#: How long a read waits for a writer's lock on the cache.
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


def open_readonly(
    path: Path, *, timeout: float = READ_TIMEOUT_S
) -> sqlite3.Connection | None:
    """The cache at `path`, read-only, waiting up to `timeout` for a lock; None if absent."""
    if not path.is_file():
        return None
    conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=timeout)
    conn.row_factory = sqlite3.Row
    return conn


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
    conn = open_readonly(paths.cache_db)
    row = None
    if conn is not None:
        try:
            row = ln_cache.artist_row(conn, key)
        finally:
            conn.close()
    if row is None and override is None:
        return None
    return _merge(paths, row, override)


def _cover_keys(
    catalog_id: str | None, artist: str | None, album: str | None
) -> list[str]:
    """The keys a cover may be held under: the catalog one first, then the names'."""
    keys = []
    if catalog_id is not None:
        try:
            keys.append(ln_names.catalog_cover_key(catalog_id))
        except ValueError:
            pass  # not digits: no catalog cover can be held under it; try the names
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
    artist: str | None = None,
    album: str | None = None,
) -> Path | None:
    """The held cover for a listen, by catalog ID and then by names; None when none is."""
    keys = _cover_keys(catalog_id, artist, album)
    if not keys:
        return None
    covers = dict(ln_overrides.load(paths).covers)
    conn = open_readonly(paths.cache_db)
    try:
        for key in keys:
            found = _held_file(paths, covers, conn, (key, artist, album))
            if found is not None:
                return found
        return None
    finally:
        if conn is not None:
            conn.close()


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

    `fetch` defaults to a new paced real fetcher on each call, so MusicBrainz's one request
    a second holds only within a call: a caller that fetches again and again (the relay)
    should build one fetcher (`ln_host.real_fetch()`) and pass it every time.
    """
    if fetch is None:  # pragma: no cover - real network seam
        import ln_host

        fetch = ln_host.real_fetch()
    paths = ln_paths.paths_for(home)
    store_config.make_private_folder(paths.root)
    lock = run_lock.acquire(paths.lock, mode=ln_run.LOCK_FILE_MODE)
    if lock is None:
        return Outcome(artist_key(seed.name), seed.name, "skipped", LOCK_HELD)
    with lock:
        ctx = open_context(paths, fetch, now)
        try:
            return ln_artist.fetch_artist(ctx, seed, retry_failed=retry_failed)
        finally:
            ctx.cache.close()
