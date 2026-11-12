"""Covers for streamed songs: an Apple catalog ID to artist and album names, then a cover on disk.

A streamed listen has no file to read a cover from, only (sometimes) an Apple catalog ID.
`names_for` asks Apple's lookup endpoint for the artist and album behind the ID, then
`cover_art.artwork_url` (imported in place, ruling L2) finds the cover and `fetch_cover`
downloads it once to `covers/<key>.jpg`, only from Apple's artwork host (`COVER_HOST`): a
cover URL elsewhere is a review. Only the catalog ID or the artist and album names
leave the Mac, never a listen or a path (P7). A search that finds nothing is a review, not
a failure: fetching again would not change the answer, so the listener rules on it instead. A
search Apple did not answer is a failure, retried on the clock. The listener's cover image is
answered at once and never written to the cache, because every read applies it anyway.

Entry point assumptions: imported only; `ln_libs` is imported first by the caller so
`cover_art` and `atomic_write` are on `sys.path`.
"""

from __future__ import annotations

import urllib.parse
from datetime import date
from typing import Final

import ln_cache
import ln_http
import ln_libs  # noqa: F401 - puts cover_art and atomic_write on sys.path
import ln_names
import ln_overrides
from ln_http import FetchFailed, Fetcher
from ln_types import Context, CoverRequest, Outcome

import atomic_write
import cover_art

LOOKUP: Final = "https://itunes.apple.com/lookup"
COVER_WIDTH: Final = 1200
COVER_FORMAT: Final = "jpg"
FOLDER_MODE: Final = 0o700
FILE_MODE: Final = 0o600
BAD_CATALOG_ID: Final = "the catalog ID is not numeric"
NOTHING_TO_LOOK_UP: Final = "no catalog ID and no artist and album"
NO_ENTRY: Final = "Apple has no entry for this catalog ID"
NOT_AN_IMAGE: Final = "the cover URL answered something that is not an image"
#: The failure recorded when cover_art's album search was not heard (`MISS_LOOKUP_FAILED`).
SEARCH_FAILED: Final = "Apple's album search did not answer"
#: Apple's artwork CDN: the one host (with its subdomains) a cover is downloaded from, so
#: a search answer naming any other https host never makes linernotes fetch from it.
COVER_HOST: Final = "mzstatic.com"
#: The review reason when the search names a cover elsewhere; it never quotes the URL.
FOREIGN_COVER_HOST: Final = "the cover URL is not on Apple's artwork host"


def parse_lookup(doc: object) -> tuple[str, str] | None:
    """`(artist, album)` of the first lookup result carrying both names as strings."""
    if not isinstance(doc, dict):
        return None
    found = doc.get("results")
    if not isinstance(found, list):
        return None
    for record in found:
        if not isinstance(record, dict):
            continue
        artist = record.get("artistName")
        album = record.get("collectionName")
        if isinstance(artist, str) and isinstance(album, str):
            return artist, album
    return None


def names_for(fetch: Fetcher, catalog_id: str) -> tuple[str, str] | None:
    """The artist and album Apple lists for `catalog_id`, or None; digits only (ValueError).

    Raises `FetchFailed` when the lookup cannot be read.
    """
    ln_names.catalog_cover_key(catalog_id)  # refuses anything but digits
    url = f"{LOOKUP}?{urllib.parse.urlencode({'id': catalog_id})}"
    return parse_lookup(ln_http.get_json(fetch, url))


def on_cover_host(url: str) -> bool:
    """Whether `url` is safe https (`ln_http.https_host`) on `COVER_HOST` or below it."""
    host = ln_http.https_host(url)
    if host is None:
        return False
    return host == COVER_HOST or host.endswith(f".{COVER_HOST}")


def _label(request: CoverRequest) -> str:
    return f"{request.artist or '?'} / {request.album or '?'}"


def _review(ctx: Context, request: CoverRequest, reason: str) -> Outcome:
    ln_cache.put_cover(
        ctx.cache, key=request.key, state="review", now=ctx.now(), reason=reason,
        artist=request.artist, album=request.album, catalog_id=request.catalog_id,
    )  # fmt: skip
    return Outcome(request.key, _label(request), "review", reason)


def _failed(ctx: Context, request: CoverRequest, reason: str) -> Outcome:
    ln_cache.mark_cover_failed(
        ctx.cache, key=request.key, reason=reason, now=ctx.now(),
        artist=request.artist, album=request.album, catalog_id=request.catalog_id,
    )  # fmt: skip
    return Outcome(request.key, _label(request), "failed", reason)


def _held(ctx: Context, request: CoverRequest, file: str, source_url: str) -> Outcome:
    ln_cache.put_cover(
        ctx.cache, key=request.key, state="held", now=ctx.now(), file=file,
        source_url=source_url, artist=request.artist, album=request.album,
        catalog_id=request.catalog_id,
    )  # fmt: skip
    return Outcome(request.key, _label(request), "held", file)


def _write_cover(ctx: Context, request: CoverRequest, data: bytes) -> str:
    """Write the cover privately under `covers/`; returns its file name."""
    name = f"{request.key}.{COVER_FORMAT}"
    ctx.paths.covers.mkdir(mode=FOLDER_MODE, parents=True, exist_ok=True)
    # mkdir's mode is ignored for a folder that already exists, so set it again.
    ctx.paths.covers.chmod(FOLDER_MODE)
    atomic_write.replace_bytes(ctx.paths.covers / name, data, mode=FILE_MODE)
    return name


def _download(ctx: Context, request: CoverRequest, artist: str, album: str) -> Outcome:
    """Find the cover for the named album and keep it; a miss is a review, an unheard search a failure."""
    match = cover_art.artwork_url(
        cover_art.AlbumRef(artist, album, date.today()),
        fetch=ctx.fetch, width=COVER_WIDTH, image_format=COVER_FORMAT,
    )  # fmt: skip
    if match.url is None and match.reason == cover_art.MISS_LOOKUP_FAILED:
        return _failed(ctx, request, SEARCH_FAILED)
    if match.url is None:
        return _review(ctx, request, match.reason or cover_art.MISS_NO_MATCH)
    if not on_cover_host(match.url):
        return _review(ctx, request, FOREIGN_COVER_HOST)
    data = ln_http.get_bytes(ctx.fetch, match.url)
    if not ln_http.is_image(data):
        return _failed(ctx, request, NOT_AN_IMAGE)
    return _held(ctx, request, _write_cover(ctx, request, data), match.url)


def _request_problem(request: CoverRequest) -> str | None:
    """Why `request` cannot be looked up at all, else None; never echoes the bad value."""
    if request.catalog_id is not None:
        try:
            ln_names.catalog_cover_key(request.catalog_id)
        except ValueError:
            return BAD_CATALOG_ID
        return None
    if not (request.artist and request.album):
        return NOTHING_TO_LOOK_UP
    return None


def fetch_cover(
    ctx: Context, request: CoverRequest, *, retry_failed: bool = False
) -> Outcome:
    """Find and keep the cover of `request`; an override wins, a held cover is skipped.

    An override is answered as held without a cache row: the reads apply it themselves.
    """
    override = ln_overrides.cover_image(
        ctx.overrides.covers, request.key, request.artist, request.album
    )
    if override is not None:
        return Outcome(request.key, _label(request), "held", override)
    if not ln_cache.cover_due(
        ctx.cache, request.key, ctx.now(), retry_failed=retry_failed
    ):
        return Outcome(request.key, _label(request), "skipped", "already settled")
    problem = _request_problem(request)
    if problem is not None:
        return _review(ctx, request, problem)
    try:
        names = (
            names_for(ctx.fetch, request.catalog_id)
            if request.catalog_id is not None
            else (request.artist or "", request.album or "")
        )
        if names is None:
            return _review(ctx, request, NO_ENTRY)
        return _download(ctx, request, *names)
    except FetchFailed as error:
        return _failed(ctx, request, error.reason)
