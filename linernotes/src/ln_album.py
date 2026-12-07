"""Album notes: one album's year, track list and summary, fetched and cached.

An album is looked up under its artist's MusicBrainz identity, which must already be
settled: the listener's MBID ruling, else a `sure` artist row's MBID. An artist without one
(not yet fetched, in review, ruled no match, or failed) leaves the album `skipped` with no
row, so the next play of it, or the next `bulk`, asks again once the artist is known. An
album already failed whose retry time has come is re-armed instead: its retry clock moves
on with `NOT_IDENTIFIED` as the reason, so it stops counting as due.

The artist's release groups (fetched once per run per artist, through the `groups` memo the
caller passes) are judged against the album title one at a time by `cover_art`'s
`pick_album`, qualifier veto included. Several matches are narrowed, each
step only when it leaves at least one: to the groups whose primary type is `Album` (so an
album beats a single of its name), then to those whose title keys exactly as the album's
does (so the plain album beats its deluxe edition). Exactly one left is `sure`; more is
`review`; none is `no_match`. Nothing is guessed.

A sure group's lookup gives its year (first release date), its Wikidata link and its
releases, of which the earliest official one's track titles are read; the Wikidata link
then gives the English Wikipedia summary exactly as an artist's does (a disambiguation page
is no summary). A `FetchFailed` anywhere records the album as failed with a retry time;
any other exception is a bug and propagates to the run layer's per-item guard.

A held album is not asked again, unless the artist MBID it was looked up under is no
longer the artist's (a ruling changed it); a failed one keeps its retry clock.

Entry point assumptions: imported only; the caller owns the `Context` and the memo.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Sequence
from typing import Final

import ln_album_cache
import ln_cache
import ln_http
import ln_libs  # noqa: F401 - puts cover_art on sys.path
import ln_musicbrainz
import ln_wiki
import cover_art  # noqa: F401 - its import puts artwork_match on sys.path
from artwork_match import pick_album
from ln_names import album_cover_key, artist_key, name_key
from ln_types import AlbumOverride, AlbumRequest, Context, Outcome, ReleaseGroup

#: Each artist MBID's release groups, fetched at most once in a run.
GroupMemo = dict[str, list[ReleaseGroup]]

#: The primary type a tie is narrowed to.
ALBUM_TYPE: Final = "Album"
#: The details of the outcomes that write no row, and of the one that finds no group.
NOT_IDENTIFIED: Final = "the artist has no sure MusicBrainz identity yet"
HELD: Final = "already held or not yet due for a retry"
NO_GROUP: Final = "no release group of the artist matches"
OVERRIDE_NO_MATCH: Final = "an override says no match"


def album_label(artist: str, album: str) -> str:
    """An album as an outcome line names it, as a cover's is named."""
    return f"{artist} / {album}"


def album_request(artist: str, album: str) -> AlbumRequest:
    """The request for `album` by `artist`, keyed as its cover is."""
    return AlbumRequest(album_cover_key(artist, album), artist, album)


def artist_mbid(ctx: Context, artist: str) -> str | None:
    """The artist's settled MusicBrainz ID: the ruling's, else a sure row's; else None."""
    key = artist_key(artist)
    override = ctx.overrides.artists.get(key)
    if override is not None and override.no_match:
        return None
    mbid = override.mbid if override is not None else None
    if mbid is None:
        row = ln_cache.artist_row(ctx.cache, key)
        sure = row is not None and row["state"] == "sure"
        mbid = str(row["mbid"]) if sure and row is not None and row["mbid"] else None
    return mbid if mbid is not None and ln_musicbrainz.valid_mbid(mbid) else None


def titles_match(artist: str, wanted: str, title: str) -> bool:
    """Whether `pick_album`, judging `title` alone, takes it as `wanted` (L6's rule).

    The rule is the album matcher's, qualifier veto included, and song notes judge a
    recording's title by it too, so one rule decides every title.
    """
    pool = [{"collectionName": title, "artistName": artist}]
    found = pick_album(pool, artist=artist, album=wanted, year=None, tracks=None)
    return found is not None


def _narrowed(
    groups: list[ReleaseGroup], keep: Callable[[ReleaseGroup], bool]
) -> list[ReleaseGroup]:
    """The groups `keep` accepts, or all of them when it accepts none."""
    kept = [group for group in groups if keep(group)]
    return kept or groups


def pick_groups(
    artist: str, album: str, groups: Sequence[ReleaseGroup]
) -> list[ReleaseGroup]:
    """The release groups left standing for `album`; exactly one is a sure match."""
    matched = [g for g in groups if g.mbid and titles_match(artist, album, g.title)]
    if len(matched) > 1:
        matched = _narrowed(matched, lambda g: g.primary_type == ALBUM_TYPE)
    if len(matched) > 1:
        wanted = name_key(album)
        matched = _narrowed(matched, lambda g: name_key(g.title) == wanted)
    return matched


def wiki_summary(ctx: Context, qid: str | None) -> tuple[str | None, str | None]:
    """The English summary and its page for the Wikidata item `qid`, or (None, None)."""
    title = ln_wiki.enwiki_title(ctx.fetch, qid) if qid else None
    page = ln_wiki.page_info(ctx.fetch, title) if title else None
    if page is None or page.disambiguation:
        return None, None
    return page.extract, page.page_url


def _sure_detail(tracks: int, summary: bool) -> str:
    """The outcome line's detail for a sure album."""
    count = f"{tracks} track" if tracks == 1 else f"{tracks} tracks"
    return f"sure, {count} and {'a summary' if summary else 'no Wikipedia summary'}"


def _sure(ctx: Context, group: ReleaseGroup) -> tuple[str, dict[str, object], str]:
    """Fetch a matched group's details, tracks and summary; the row's state and fields."""
    # `pick_groups` keeps only groups with an MBID; `group_detail` checks it again.
    detail = ln_musicbrainz.group_detail(ctx.fetch, group.mbid or "")
    tracks = (
        ln_musicbrainz.release_recordings(ctx.fetch, detail.release)
        if detail.release
        else ()
    )
    summary, page = wiki_summary(ctx, detail.wikidata)
    fields: dict[str, object] = {
        "mbid": group.mbid,
        "wikidata": detail.wikidata,
        "year": detail.year if detail.year is not None else group.year,
        "summary": summary,
        "page_url": page,
        "tracks": ln_album_cache.tracks_text([track.title for track in tracks]),
        "recordings": ln_album_cache.recordings_text(tracks),
    }
    return "sure", fields, _sure_detail(len(tracks), summary is not None)


def _groups_of(ctx: Context, mbid: str, groups: GroupMemo) -> list[ReleaseGroup]:
    """The artist's release groups, from the memo or fetched into it."""
    if mbid not in groups:
        groups[mbid] = ln_musicbrainz.release_groups(ctx.fetch, mbid)
    return groups[mbid]


def _group_label(group: ReleaseGroup) -> str:
    """Human-readable label for a tied release group candidate."""
    parts = [
        p for p in (group.primary_type, str(group.year) if group.year else None) if p
    ]
    return f"{group.title} ({', '.join(parts)})" if parts else group.title


def _look_up(
    ctx: Context,
    request: AlbumRequest,
    mbid: str | None,
    override: AlbumOverride | None,
    groups: GroupMemo,
) -> tuple[str, dict[str, object], str]:
    """Judge the album among the artist's groups, or use the pinned MBID ruling."""
    if override is not None and override.mbid is not None:
        return _sure(ctx, ReleaseGroup(request.album, None, override.mbid))
    assert mbid is not None  # fetch_album checked artist_mbid when no MBID override
    matched = pick_groups(request.artist, request.album, _groups_of(ctx, mbid, groups))
    if len(matched) == 1:
        return _sure(ctx, matched[0])
    if not matched:
        return "no_match", {"reason": NO_GROUP}, NO_GROUP
    reason = f"{len(matched)} release groups match"
    candidates = ln_album_cache.candidates_text(
        [(g.mbid or "", _group_label(g)) for g in matched]
    )
    return "review", {"reason": reason, "candidates": candidates}, reason


def _due(
    ctx: Context,
    key: str,
    mbid: str | None,
    override: AlbumOverride | None,
    *,
    retry_failed: bool,
) -> bool:
    """Whether the album is due, or held under an MBID that disagrees with the current one."""
    row = ln_album_cache.album_row(ctx.cache, key)
    if ln_cache.row_due(row, ctx.now(), retry_failed=retry_failed):
        return True
    if row is None or row["state"] == "failed":
        return False
    if override is not None and override.mbid is not None:
        return row["mbid"] != override.mbid
    return row["artist_mbid"] != mbid


def rearm_if_due(ctx: Context, row: sqlite3.Row | None, *, retry_failed: bool) -> bool:
    """Whether `row` is a failure due now, which a lookup that cannot be asked re-arms."""
    due = row is not None and row["state"] == "failed"
    return due and ln_cache.row_due(row, ctx.now(), retry_failed=retry_failed)


def _unaskable(ctx: Context, request: AlbumRequest, *, retry_failed: bool) -> Outcome:
    """The album's skip for want of an artist identity, re-arming a due failed row.

    Left as it was, a due failure would stay first among the due failures, take a retry
    slot every watch pass and keep `status` red, though nothing could be asked for it.
    """
    row = ln_album_cache.album_row(ctx.cache, request.key)
    if rearm_if_due(ctx, row, retry_failed=retry_failed):
        ln_album_cache.mark_album_failed(
            ctx.cache, key=request.key, artist=request.artist, album=request.album,
            reason=NOT_IDENTIFIED, now=ctx.now(),
        )  # fmt: skip
    return _outcome(request, "skipped", NOT_IDENTIFIED)


def _outcome(request: AlbumRequest, state: str, detail: str) -> Outcome:
    label = album_label(request.artist, request.album)
    return Outcome(key=request.key, label=label, state=state, detail=detail)


def _rule_no_match(ctx: Context, request: AlbumRequest) -> Outcome:
    """Settle the album as the listener's no-match; skipped when already held as such."""
    row = ln_album_cache.album_row(ctx.cache, request.key)
    if row is not None and row["state"] == "no_match":
        return _outcome(request, "skipped", HELD)
    ln_album_cache.put_album(
        ctx.cache, key=request.key, artist=request.artist, album=request.album,
        state="no_match", now=ctx.now(), reason=OVERRIDE_NO_MATCH,
    )  # fmt: skip
    return _outcome(request, "no_match", OVERRIDE_NO_MATCH)


def fetch_album(
    ctx: Context,
    request: AlbumRequest,
    *,
    groups: GroupMemo,
    retry_failed: bool = False,
) -> Outcome:
    """Look up `request`'s album notes and cache them; see the module docstring."""
    override = ctx.overrides.albums.get(request.key)
    if override is not None and override.no_match:
        return _rule_no_match(ctx, request)
    mbid = artist_mbid(ctx, request.artist)
    if mbid is None and (override is None or override.mbid is None):
        return _unaskable(ctx, request, retry_failed=retry_failed)
    if not _due(ctx, request.key, mbid, override, retry_failed=retry_failed):
        return _outcome(request, "skipped", HELD)
    try:
        state, fields, detail = _look_up(ctx, request, mbid, override, groups)
    except ln_http.FetchFailed as error:
        ln_album_cache.mark_album_failed(
            ctx.cache, key=request.key, artist=request.artist, album=request.album,
            reason=error.reason, now=ctx.now(),
        )  # fmt: skip
        return _outcome(request, "failed", error.reason)
    ln_album_cache.put_album(
        ctx.cache, key=request.key, artist=request.artist, album=request.album,
        state=state, now=ctx.now(), artist_mbid=mbid, **fields,
    )  # fmt: skip
    return _outcome(request, state, detail)
