"""P1: fetch one artist end to end and write the result to the cache.

The identity comes from the listener's override, else a tagged MusicBrainz ID, else ruling
L6's search (`ln_match.decide`). A sure identity then fetches the Wikidata link, the English
Wikipedia summary and the credited lead photo (L5). An artist with no Wikidata link or no
article is held as sure with nothing more: that is an answer, not a failure. A photo whose
credit or download fails once the page is found costs only the photo: the artist is held as
sure with its summary, and the photo is not fetched again unless the row is. A
`FetchFailed` anywhere is recorded with its reason and a retry time; any other exception is
a bug and propagates to the run layer, whose per-item guard records it. A `summary` or
`photo` override is applied at read time, never written here, so removing it restores what
was fetched.

Entry point assumptions: imported only; the caller owns the `Context`.
"""

from __future__ import annotations

import hashlib
import urllib.parse
from pathlib import PurePosixPath
from typing import Final

import atomic_write
import ln_cache
import ln_http
import ln_match
import ln_musicbrainz
import ln_wiki
from ln_names import artist_key
from ln_types import ArtistSeed, Context, Outcome, PageInfo

_HASH_DIGITS: Final = 16
_FOLDER_MODE: Final = 0o700
_FILE_MODE: Final = 0o600
_DEFAULT_EXT: Final = "jpg"
_EXTENSIONS: Final = {"jpg": "jpg", "jpeg": "jpg", "png": "png", "webp": "webp"}


def photo_name(key: str, image_url: str) -> str:
    """`<sha256(key)[:16]>.<ext>`, the extension from the URL's path suffix, else jpg."""
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:_HASH_DIGITS]
    suffix = PurePosixPath(urllib.parse.urlsplit(image_url).path).suffix
    return f"{digest}.{_EXTENSIONS.get(suffix.lstrip('.').lower(), _DEFAULT_EXT)}"


def _write_photo(ctx: Context, name: str, data: bytes) -> None:
    """Write `data` as photos/`name`, the folder owner-only and the file private."""
    folder = ctx.paths.photos
    folder.mkdir(mode=_FOLDER_MODE, parents=True, exist_ok=True)
    folder.chmod(_FOLDER_MODE)
    atomic_write.replace_bytes(folder / name, data, mode=_FILE_MODE)


def _photo_fields(ctx: Context, key: str, page: PageInfo) -> dict[str, object]:
    """Download and credit the lead image; empty when there is none or it cannot be had.

    A credit or download that fails, or a body that is not an image, gives no photo: the
    summary is kept, because a missing photo is not a failed artist.
    """
    if not page.image_file:
        return {}
    try:
        credit = ln_wiki.image_credit(ctx.fetch, page.image_file)
        if credit is None:
            return {}
        data = ln_http.get_bytes(ctx.fetch, credit.image_url)
    except ln_http.FetchFailed:
        return {}
    if not ln_http.is_image(data):
        return {}
    name = photo_name(key, credit.image_url)
    _write_photo(ctx, name, data)
    return {
        "photo_file": name,
        "photo_license": credit.license,
        "photo_author": credit.author,
        "photo_source": credit.source_url,
        "photo_nonfree": int(credit.nonfree),
    }


def _store_sure(ctx: Context, key: str, name: str, mbid: str) -> str:
    """Fetch the Wikidata and Wikipedia parts for `mbid`, store the row, describe it."""
    qid = ln_musicbrainz.wikidata_id(ctx.fetch, mbid)
    title = ln_wiki.enwiki_title(ctx.fetch, qid) if qid else None
    page = ln_wiki.page_info(ctx.fetch, title) if title else None
    if page is None or page.disambiguation:
        ln_cache.put_artist(
            ctx.cache, key=key, name=name, state="sure", now=ctx.now(),
            mbid=mbid, wikidata=qid,
        )  # fmt: skip
        return "sure, no Wikipedia summary"
    photo = _photo_fields(ctx, key, page)
    ln_cache.put_artist(
        ctx.cache, key=key, name=name, state="sure", now=ctx.now(),
        mbid=mbid, wikidata=qid, summary=page.extract, page_url=page.page_url, **photo,
    )  # fmt: skip
    return "sure, summary and photo" if photo else "sure, summary without a photo"


def _store_search_outcome(ctx: Context, key: str, seed: ArtistSeed) -> Outcome:
    """Match by search; a review result keeps its candidates, a sure one fetches the rest."""
    result = ln_match.decide(seed, ctx.fetch)
    if result.mbid is not None:
        return _outcome(
            key, seed, "sure", _store_sure(ctx, key, seed.name, result.mbid)
        )
    matched = sum(1 for v in result.verdicts if v.matched_albums)
    reason = f"{len(result.verdicts)} candidates, {matched} matched an album"
    with ln_cache.transaction(ctx.cache):
        ln_cache.put_artist(
            ctx.cache, key=key, name=seed.name, state="review", now=ctx.now(),
            reason=reason,
        )  # fmt: skip
        ln_cache.put_candidates(ctx.cache, key, result.verdicts)
    return _outcome(key, seed, "review", reason)


def _outcome(key: str, seed: ArtistSeed, state: str, detail: str) -> Outcome:
    return Outcome(key=key, label=seed.name, state=state, detail=detail)


def _failed(ctx: Context, key: str, seed: ArtistSeed, reason: str) -> Outcome:
    """Record the failure with its retry time and report it."""
    ln_cache.mark_artist_failed(
        ctx.cache, key=key, name=seed.name, reason=reason, now=ctx.now()
    )
    return _outcome(key, seed, "failed", reason)


def _identity(ctx: Context, key: str, seed: ArtistSeed) -> tuple[str | None, str]:
    """The pre-set MBID and where it came from; (None, "") when a search is needed."""
    override = ctx.overrides.artists.get(key)
    if override is not None and override.mbid:
        return override.mbid, "the override's"
    if seed.mbid:
        return seed.mbid, "the tagged"
    return None, ""


def _override_unmet(ctx: Context, key: str) -> bool:
    """Whether a held row disagrees with the listener's MBID ruling, so it is due again.

    `override` clears the row it answers, but a hand-edited overrides file, or a run that
    rewrote the row after the clear, leaves one fetched without the ruling. A failed row
    keeps its retry clock: it is the ruling's own fetch that failed.
    """
    override = ctx.overrides.artists.get(key)
    row = ln_cache.artist_row(ctx.cache, key)
    if override is None or not override.mbid or row is None:
        return False
    return row["state"] != "failed" and row["mbid"] != override.mbid


def _rule_no_match(ctx: Context, key: str, seed: ArtistSeed) -> Outcome:
    """Settle the artist as the listener's no-match; skipped when the row already says so."""
    row = ln_cache.artist_row(ctx.cache, key)
    if row is not None and row["state"] == "no_match":
        return _outcome(key, seed, "skipped", "already held or not yet due for a retry")
    ln_cache.put_artist(
        ctx.cache, key=key, name=seed.name, state="no_match", now=ctx.now(),
        reason="an override says no match",
    )  # fmt: skip
    return _outcome(key, seed, "no_match", "an override says no match")


def fetch_artist(
    ctx: Context, seed: ArtistSeed, *, retry_failed: bool = False
) -> Outcome:
    """Look up `seed` end to end and cache the result; see the module docstring."""
    key = artist_key(seed.name)
    override = ctx.overrides.artists.get(key)
    if override is not None and override.no_match:
        return _rule_no_match(ctx, key, seed)
    due = ln_cache.artist_due(ctx.cache, key, ctx.now(), retry_failed=retry_failed)
    if not due and not _override_unmet(ctx, key):
        return _outcome(key, seed, "skipped", "already held or not yet due for a retry")
    mbid, source = _identity(ctx, key, seed)
    if mbid is not None and not ln_musicbrainz.valid_mbid(mbid):
        return _failed(ctx, key, seed, f"{source} MusicBrainz ID is not valid")
    try:
        if mbid is None:
            return _store_search_outcome(ctx, key, seed)
        return _outcome(key, seed, "sure", _store_sure(ctx, key, seed.name, mbid))
    except ln_http.FetchFailed as error:
        return _failed(ctx, key, seed, error.reason)
