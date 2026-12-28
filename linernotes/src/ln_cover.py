"""Covers for streamed songs: an Apple catalog ID to artist and album names, then a cover on disk.

A streamed listen has no file to read a cover from, only (sometimes) an Apple catalog ID.
`names_for` asks Apple's lookup endpoint for the artist and album behind the ID, then
`cover_art.artwork_url` (imported in place) finds the cover and `fetch_cover`
downloads it once to `covers/<key>.<ext>`, only from an allowed artwork host (`COVER_HOSTS`): a
cover URL elsewhere is a review. Only the catalog ID or the artist and album names
leave the Mac, never a listen or a path. A search that finds nothing is a review, not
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
import store_config

LOOKUP: Final = "https://itunes.apple.com/lookup"
COVER_WIDTH: Final = 1200
COVER_FORMAT: Final = "jpg"
BAD_CATALOG_ID: Final = "the catalog ID is not numeric"
NOTHING_TO_LOOK_UP: Final = "no catalog ID and no artist and album"
NO_ENTRY: Final = "Apple has no entry for this catalog ID"
NOT_AN_IMAGE: Final = "the cover URL answered something that is not an image"
#: The failure recorded when cover_art's album search was not heard (`MISS_LOOKUP_FAILED`).
SEARCH_FAILED: Final = "Apple's album search did not answer"
#: Allowed artwork CDNs: the hosts (with their subdomains) a cover may be downloaded from,
#: so a search answer or direct artwork URL naming any other host is never fetched.
COVER_HOSTS: Final = (
    "mzstatic.com",
    "i.scdn.co",
    "lh3.googleusercontent.com",
    "i.ytimg.com",
)
#: The review reason when a search names a cover off the allowlist; never quotes the URL.
FOREIGN_COVER_HOST: Final = "the cover URL is not on an allowed artwork host"
#: HTTP 4xx statuses that are transient (retried on the clock instead of falling through).
_TRANSIENT_CLIENT_STATUSES: Final = frozenset({408, 429})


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
    """Whether `url` is safe https (`ln_http.https_host`) on an allowed cover CDN host."""
    host = ln_http.https_host(url)
    if host is None:
        return False
    return any(
        host == allowed or host.endswith(f".{allowed}") for allowed in COVER_HOSTS
    )


def cover_request_for(
    *,
    artist: str | None,
    album: str | None,
    catalog_id: str | None = None,
    catalog_provider: str | None = None,
    artwork_url: str | None = None,
) -> CoverRequest | None:
    """Build a `CoverRequest` using a provider-aware catalog key or `(artist, album)` fallback."""
    usable_art = (
        artwork_url if artwork_url is not None and on_cover_host(artwork_url) else None
    )
    is_apple = catalog_provider in (None, "apple_music")
    if catalog_id is not None and (is_apple or usable_art is not None):
        try:
            key = ln_names.catalog_cover_key(catalog_id, catalog_provider)
        except ValueError:
            pass
        else:
            return CoverRequest(
                key, artist, album, catalog_id, catalog_provider, usable_art
            )
    if artist and album:
        return CoverRequest(
            ln_names.album_cover_key(artist, album),
            artist,
            album,
            None,
            catalog_provider,
            usable_art,
        )
    return None


def _label(request: CoverRequest) -> str:
    return f"{request.artist or '?'} / {request.album or '?'}"


def _review(ctx: Context, request: CoverRequest, reason: str) -> Outcome:
    ln_cache.put_cover(
        ctx.cache, key=request.key, state="review", now=ctx.now(), reason=reason,
        artist=request.artist, album=request.album, catalog_id=request.catalog_id,
        catalog_provider=request.catalog_provider, artwork_url=request.artwork_url,
    )  # fmt: skip
    return Outcome(request.key, _label(request), "review", reason)


def _failed(ctx: Context, request: CoverRequest, reason: str) -> Outcome:
    ln_cache.mark_cover_failed(
        ctx.cache, key=request.key, reason=reason, now=ctx.now(),
        artist=request.artist, album=request.album, catalog_id=request.catalog_id,
        catalog_provider=request.catalog_provider, artwork_url=request.artwork_url,
    )  # fmt: skip
    return Outcome(request.key, _label(request), "failed", reason)


def _held(ctx: Context, request: CoverRequest, file: str, source_url: str) -> Outcome:
    ln_cache.put_cover(
        ctx.cache, key=request.key, state="held", now=ctx.now(), file=file,
        source_url=source_url, artist=request.artist, album=request.album,
        catalog_id=request.catalog_id, catalog_provider=request.catalog_provider,
        artwork_url=request.artwork_url,
    )  # fmt: skip
    return Outcome(request.key, _label(request), "held", file)


def _write_cover(ctx: Context, request: CoverRequest, data: bytes, ext: str) -> str:
    """Write the cover privately under `covers/`; returns its file name."""
    name = f"{request.key}.{ext}"
    store_config.make_private_folder(ctx.paths.covers)
    atomic_write.replace_bytes(
        ctx.paths.covers / name, data, mode=store_config.FILE_MODE
    )
    return name


def _is_permanent_artwork_failure(error: FetchFailed) -> bool:
    """Whether a direct `artwork_url` failure is permanent (4xx except 408/429, or disallowed redirect)."""
    return error.rule_refused or (
        error.status is not None
        and 400 <= error.status < 500
        and error.status not in _TRANSIENT_CLIENT_STATUSES
    )


def _try_artwork_url(ctx: Context, request: CoverRequest) -> Outcome | None:
    """Try downloading `request.artwork_url` directly; None means fall through."""
    if request.artwork_url is None or not on_cover_host(request.artwork_url):
        return None
    try:
        data = ln_http.get_bytes(ctx.fetch, request.artwork_url)
    except FetchFailed as error:
        if _is_permanent_artwork_failure(error):
            return None
        return _failed(ctx, request, error.reason)
    ext = ln_http.image_extension(data)
    if ext is None:
        return None
    return _held(
        ctx, request, _write_cover(ctx, request, data, ext), request.artwork_url
    )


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
    try:
        data = ln_http.get_bytes(ctx.fetch, match.url)
    except FetchFailed as error:
        return _failed(ctx, request, error.reason)
    ext = ln_http.image_extension(data)
    if ext is None:
        return _failed(ctx, request, NOT_AN_IMAGE)
    return _held(ctx, request, _write_cover(ctx, request, data, ext), match.url)


def _fallback_album(
    ctx: Context, request: CoverRequest, *, retry_failed: bool
) -> Outcome:
    """Fallback iTunes Search by `(artist, album)` stored under `album_cover_key`."""
    if not (request.artist and request.album):
        return _review(ctx, request, NOTHING_TO_LOOK_UP)
    album_key = ln_names.album_cover_key(request.artist, request.album)
    target = (
        request
        if album_key == request.key
        else CoverRequest(album_key, request.artist, request.album, None)
    )
    if target.key != request.key:
        # Clear any stale failed row on the original catalog key so a retried artwork URL
        # that later fails permanently never loops in `due_failures`.
        ln_cache.clear_cover(ctx.cache, request.key)
        override = ln_overrides.cover_image(
            ctx.overrides.covers, target.key, target.artist, target.album
        )
        if override is not None:
            return Outcome(target.key, _label(target), "held", override)
        if not ln_cache.cover_due(
            ctx.cache, target.key, ctx.now(), retry_failed=retry_failed
        ):
            return Outcome(target.key, _label(target), "skipped", "already settled")
    return _download(ctx, target, request.artist, request.album)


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
    direct = _try_artwork_url(ctx, request)
    if direct is not None:
        return direct
    if (
        request.catalog_provider in (None, "apple_music")
        and request.catalog_id is not None
    ):
        try:
            ln_names.catalog_cover_key(request.catalog_id)
        except ValueError:
            return _review(ctx, request, BAD_CATALOG_ID)
        try:
            names = names_for(ctx.fetch, request.catalog_id)
        except FetchFailed as error:
            return _failed(ctx, request, error.reason)
        if names is None:
            return _review(ctx, request, NO_ENTRY)
        return _download(ctx, request, *names)
    return _fallback_album(ctx, request, retry_failed=retry_failed)
