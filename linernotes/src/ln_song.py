"""Song notes: one song's credits and summary, fetched and cached.

A song is looked up under its artist's settled MusicBrainz identity, as an album is
(`ln_album.artist_mbid`): without one it is `skipped` with no row. The recordings it is
judged among come from its album's notes when the listen named an album: a `sure` album's
release tracks, each with its recording MBID. An album named but not yet settled (no row,
or a failed one) leaves the song `skipped` with no row, to be asked again once the album
is; an album in review or with no match, a sure album with no tracks on record, or no album
at all, sends the title and the artist's MBID to MusicBrainz's recording search instead. A
song already failed whose retry time has come, met in either skip, is re-armed with the
skip's reason as an album is (`ln_album.rearm_if_due`), so it stops counting as due.

Each candidate's title is judged against the song's by `ln_album.titles_match` (with
the qualifier veto included). Several distinct recordings are narrowed, only when it leaves
at least one, to those whose title keys exactly as the song's does (so the plain song beats
its live version); one recording left is `sure`, more is `review`, none is `no_match`.

A sure recording's lookup gives the names credited beside the main artist (`featuring`), its
producers, its work and its Wikidata link; the work's lookup gives its writers, composers
and lyricists (`writers`) and its own Wikidata link, which wins over the recording's for the
English Wikipedia summary. A `FetchFailed` records the song as failed on the retry clock; any
other exception propagates to the run layer's per-item guard. A held song is asked again
only when its artist's MBID changed, as an album is.

Entry point assumptions: imported only; the caller owns the `Context`.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from typing import Final

import ln_album
import ln_album_cache
import ln_cache
import ln_http
import ln_libs  # noqa: F401 - keeps the import order uniform across modules
import ln_song_cache
import ln_song_mb
from ln_names import album_cover_key, name_key, song_key
from ln_types import Context, Outcome, ReleaseTrack, SongOverride, SongRequest

#: The details of the outcomes that write no row, and of the one that finds no recording.
ALBUM_UNSETTLED: Final = "its album's notes are not settled yet"
HELD: Final = "already held or not yet due for a retry"
NO_RECORDING: Final = "no recording of the artist matches"


def song_label(artist: str, title: str) -> str:
    """A song as an outcome line names it."""
    return f"{artist} / {title}"


def song_request(artist: str, title: str, album: str | None) -> SongRequest:
    """The request for the song `title` by `artist`, on `album` when known."""
    return SongRequest(song_key(artist, title, album), artist, title, album)


def _album_row(ctx: Context, request: SongRequest) -> sqlite3.Row | None:
    """The song's album notes row, or None (also for a song with no album)."""
    if not request.album:
        return None
    key = album_cover_key(request.artist, request.album)
    return ln_album_cache.album_row(ctx.cache, key)


def _album_unsettled(ctx: Context, request: SongRequest) -> bool:
    """Whether the song names an album whose notes are absent or failed."""
    if not request.album:
        return False
    row = _album_row(ctx, request)
    return row is None or row["state"] == "failed"


def _on_release(ctx: Context, request: SongRequest) -> tuple[ReleaseTrack, ...]:
    """The tracks a sure album holds for the song's album; none otherwise."""
    row = _album_row(ctx, request)
    if row is None or row["state"] != "sure":
        return ()
    return ln_album_cache.recordings_of(row["recordings"])


def _candidates(
    ctx: Context, request: SongRequest, mbid: str
) -> Sequence[ReleaseTrack]:
    """The recordings to judge: the album's release's, else a search's."""
    tracks = _on_release(ctx, request)
    if tracks:
        return tracks
    return ln_song_mb.search_recordings(ctx.fetch, request.title, mbid)


def _distinct_tracks(tracks: Sequence[ReleaseTrack]) -> list[ReleaseTrack]:
    """One `ReleaseTrack` per distinct recording MBID, in order."""
    seen: set[str] = set()
    found: list[ReleaseTrack] = []
    for track in tracks:
        if track.recording and track.recording not in seen:
            seen.add(track.recording)
            found.append(track)
    return found


def _pick_tracks(
    artist: str, title: str, tracks: Sequence[ReleaseTrack]
) -> list[ReleaseTrack]:
    """The distinct recordings left standing for `title`; one is a sure match."""
    matched = [
        t
        for t in tracks
        if t.recording and ln_album.titles_match(artist, title, t.title)
    ]
    if len(_distinct_tracks(matched)) > 1:
        wanted = name_key(title)
        exact = [t for t in matched if name_key(t.title) == wanted]
        matched = exact or matched
    return _distinct_tracks(matched)


def _sure_detail(credits: int, summary: bool) -> str:
    """The outcome line's detail for a sure song."""
    count = f"{credits} credit" if credits == 1 else f"{credits} credits"
    return f"sure, {count} and {'a summary' if summary else 'no Wikipedia summary'}"


def _sure(
    ctx: Context, recording: str, artist_mbid: str
) -> tuple[str, dict[str, object], str]:
    """Fetch a matched recording's credits, work and summary; the row's state and fields."""
    detail = ln_song_mb.recording_detail(ctx.fetch, recording, artist_mbid)
    work = ln_song_mb.work_detail(ctx.fetch, detail.work) if detail.work else None
    writers = work.writers if work is not None else ()
    qid = (work.wikidata if work is not None else None) or detail.wikidata
    summary, page = ln_album.wiki_summary(ctx, qid)
    text = ln_song_cache.names_text
    fields: dict[str, object] = {
        "mbid": recording,
        "work": detail.work,
        "wikidata": qid,
        "writers": text(writers),
        "producers": text(detail.producers),
        "featuring": text(detail.featuring),
        "summary": summary,
        "page_url": page,
    }
    credits = len(writers) + len(detail.producers) + len(detail.featuring)
    return "sure", fields, _sure_detail(credits, summary is not None)


def _look_up(
    ctx: Context,
    request: SongRequest,
    mbid: str,
    override: SongOverride | None,
) -> tuple[str, dict[str, object], str]:
    """Judge the song among its candidates, or use the pinned MBID ruling."""
    if override is not None and override.mbid is not None:
        return _sure(ctx, override.mbid, mbid)
    candidates = _candidates(ctx, request, mbid)
    matched = _pick_tracks(request.artist, request.title, candidates)
    if len(matched) == 1 and matched[0].recording is not None:
        return _sure(ctx, matched[0].recording, mbid)
    if not matched:
        return "no_match", {"reason": NO_RECORDING}, NO_RECORDING
    reason = f"{len(matched)} recordings match"
    stored = ln_album_cache.candidates_text(
        [(t.recording or "", t.title) for t in matched]
    )
    return "review", {"reason": reason, "candidates": stored}, reason


def _due(
    ctx: Context,
    key: str,
    mbid: str,
    override: SongOverride | None,
    *,
    retry_failed: bool,
) -> bool:
    """Whether the song is due, or held under an MBID that disagrees with the current one."""
    row = ln_song_cache.song_row(ctx.cache, key)
    if ln_cache.row_due(row, ctx.now(), retry_failed=retry_failed):
        return True
    if row is None or row["state"] == "failed":
        return False
    if override is not None and override.mbid is not None:
        return row["mbid"] != override.mbid
    return row["artist_mbid"] != mbid


def _unaskable(
    ctx: Context, request: SongRequest, reason: str, *, retry_failed: bool
) -> Outcome:
    """The song's skip for `reason`, re-arming a due failed row as `ln_album` does."""
    row = ln_song_cache.song_row(ctx.cache, request.key)
    if ln_album.rearm_if_due(ctx, row, retry_failed=retry_failed):
        ln_song_cache.mark_song_failed(
            ctx.cache, key=request.key, artist=request.artist, title=request.title,
            album=request.album, reason=reason, now=ctx.now(),
        )  # fmt: skip
    return _outcome(request, "skipped", reason)


def _outcome(request: SongRequest, state: str, detail: str) -> Outcome:
    label = song_label(request.artist, request.title)
    return Outcome(key=request.key, label=label, state=state, detail=detail)


def _rule_no_match(ctx: Context, request: SongRequest) -> Outcome:
    """Settle the song as the listener's no-match; skipped when already held as such."""
    row = ln_song_cache.song_row(ctx.cache, request.key)
    if row is not None and row["state"] == "no_match":
        return _outcome(request, "skipped", HELD)
    ln_song_cache.put_song(
        ctx.cache, key=request.key, artist=request.artist, title=request.title,
        album=request.album, state="no_match", now=ctx.now(),
        reason=ln_album.OVERRIDE_NO_MATCH,
    )  # fmt: skip
    return _outcome(request, "no_match", ln_album.OVERRIDE_NO_MATCH)


def fetch_song(
    ctx: Context, request: SongRequest, *, retry_failed: bool = False
) -> Outcome:
    """Look up `request`'s song notes and cache them; see the module docstring."""
    override = ctx.overrides.songs.get(request.key)
    if override is not None and override.no_match:
        return _rule_no_match(ctx, request)
    mbid = ln_album.artist_mbid(ctx, request.artist)
    if mbid is None:
        reason = ln_album.NOT_IDENTIFIED
        return _unaskable(ctx, request, reason, retry_failed=retry_failed)
    if (override is None or override.mbid is None) and _album_unsettled(ctx, request):
        return _unaskable(ctx, request, ALBUM_UNSETTLED, retry_failed=retry_failed)
    if not _due(ctx, request.key, mbid, override, retry_failed=retry_failed):
        return _outcome(request, "skipped", HELD)
    names = (request.key, request.artist, request.title, request.album)
    try:
        state, fields, detail = _look_up(ctx, request, mbid, override)
    except ln_http.FetchFailed as error:
        ln_song_cache.mark_song_failed(
            ctx.cache, key=names[0], artist=names[1], title=names[2], album=names[3],
            reason=error.reason, now=ctx.now(),
        )  # fmt: skip
        return _outcome(request, "failed", error.reason)
    ln_song_cache.put_song(
        ctx.cache, key=names[0], artist=names[1], title=names[2], album=names[3],
        state=state, now=ctx.now(), artist_mbid=mbid, **fields,
    )  # fmt: skip
    return _outcome(request, state, detail)
