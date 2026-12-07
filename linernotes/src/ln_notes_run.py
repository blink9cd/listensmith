"""The run layer's notes half: album and song notes, guarded, for watch, bulk and retries.

`ln_run` drives every run; this module holds what album notes and song notes
add to it. Each album and song is fetched behind a per-item guard, as artists and covers
are: an exception other than an interrupt records that item as failed with the exception's
type name on the normal retry clock, and the run goes on. Albums come before songs in every
run, because a song is matched among its album's release tracks once the album is settled.
One `GroupMemo` is shared by a whole run, so an artist's release groups are fetched once
however many of its albums are asked for.

Entry point assumptions: imported only, by `ln_run`.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Final

import ln_album
import ln_album_cache
import ln_libs  # noqa: F401 - keeps the import order uniform across modules
import ln_song
import ln_song_cache
from ln_types import AlbumRequest, ArtistSeed, Context, Outcome, SongRequest

#: The states the notes count lines count, in order, with the words they print.
_NOTE_STATE_WORDS: Final = (
    ("sure", "sure"),
    ("review", "review"),
    ("no_match", "no match"),
    ("failed", "failed"),
    ("skipped", "skipped"),
)


def notes_count_line(noun: str, outcomes: Sequence[Outcome]) -> str:
    """`<noun>: ` and the count of every notes state, as `albums: 2 sure, ...`."""
    counts = ", ".join(
        f"{sum(o.state == state for o in outcomes)} {word}"
        for state, word in _NOTE_STATE_WORDS
    )
    return f"{noun}: {counts}"


# Broad on purpose, as `ln_run`'s guards are: one bad item must neither stop a bulk run nor
# hold the watch cursor. KeyboardInterrupt and SystemExit still end the run.
def guarded_album(
    ctx: Context,
    request: AlbumRequest,
    groups: ln_album.GroupMemo,
    **options: bool,
) -> Outcome:
    """`fetch_album`, with any exception recorded as this album's failure by type name."""
    try:
        return ln_album.fetch_album(ctx, request, groups=groups, **options)
    except Exception as error:  # noqa: BLE001 - recorded as the item's failure
        reason = type(error).__name__
        ln_album_cache.mark_album_failed(
            ctx.cache, key=request.key, artist=request.artist, album=request.album,
            reason=reason, now=ctx.now(),
        )  # fmt: skip
        label = ln_album.album_label(request.artist, request.album)
        return Outcome(request.key, label, "failed", reason)


def guarded_song(ctx: Context, request: SongRequest, **options: bool) -> Outcome:
    """`fetch_song`, with any exception recorded as this song's failure by type name."""
    try:
        return ln_song.fetch_song(ctx, request, **options)
    except Exception as error:  # noqa: BLE001 - recorded as the item's failure
        reason = type(error).__name__
        ln_song_cache.mark_song_failed(
            ctx.cache, key=request.key, artist=request.artist, title=request.title,
            album=request.album, reason=reason, now=ctx.now(),
        )  # fmt: skip
        label = ln_song.song_label(request.artist, request.title)
        return Outcome(request.key, label, "failed", reason)


def fetch_notes(
    ctx: Context,
    albums: Iterable[AlbumRequest],
    songs: Iterable[SongRequest],
    groups: ln_album.GroupMemo,
) -> list[Outcome]:
    """Each album's notes, then each song's, in order, through the guards."""
    outcomes = [guarded_album(ctx, request, groups) for request in albums]
    return outcomes + [guarded_song(ctx, request) for request in songs]


def folder_requests(seeds: Sequence[ArtistSeed]) -> list[AlbumRequest]:
    """Every (artist, album) of the albums folder's seeds, each artist's albums sorted."""
    return [
        ln_album.album_request(seed.name, album)
        for seed in seeds
        for album in sorted(seed.albums)
    ]


#: One `bulk` notes fetch: an album or a song.
NoteRequest = AlbumRequest | SongRequest


def bulk_requests(
    seeds: Sequence[ArtistSeed], songs: Sequence[SongRequest]
) -> list[NoteRequest]:
    """Every album in `seeds`, then every song, in the order `bulk` fetches them."""
    return [*folder_requests(seeds), *songs]


def guarded_note(
    ctx: Context,
    request: NoteRequest,
    groups: ln_album.GroupMemo,
    *,
    retry_failed: bool,
) -> Outcome:
    """One album's or song's notes through its guard."""
    if isinstance(request, AlbumRequest):
        return guarded_album(ctx, request, groups, retry_failed=retry_failed)
    return guarded_song(ctx, request, retry_failed=retry_failed)


def retry_notes(ctx: Context, room: int) -> list[Outcome]:
    """Up to `room` failed albums, then songs, whose retry time has come, from their rows."""
    now = ctx.now()
    albums = [
        AlbumRequest(failure.key, failure.name or "", failure.album or "")
        for failure in ln_album_cache.due_failures(ctx.cache, now)
    ][:room]
    songs = [
        SongRequest(failure.key, failure.name or "", failure.title or "", failure.album)
        for failure in ln_song_cache.due_failures(ctx.cache, now)
    ][: max(room - len(albums), 0)]
    return fetch_notes(ctx, albums, songs, {})
