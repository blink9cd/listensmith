"""The two ways linernotes fetches in bulk: over the albums folder, and as the store grows.

`bulk` walks the tags of the listener's albums folder and fetches every artist not yet held,
then every album's and every titled track's notes (`ln_notes_run`). It prints each line as
it finishes, so an interrupted run has shown what it did and a second run skips what is
held, then a line each of artist, album and song counts. `watch_pass` reads the store's new
listens past the cursor and fetches their artists, album covers (by catalog ID, or by
album name for a listen without one), album notes and song notes, then retries up to
`RETRIES_PER_PASS` failures whose retry time has come, rebuilt from the cache (an artist's
albums from the store's listens); `watch_loop` repeats it on a timer for the agent and
records each pass's outcome in the cache for `status`.

Both take the one run lock (`run_lock`), so a bulk run and a watch pass never fetch at once:
a watch pass that finds the lock held does nothing, and a bulk run waits for it, since a
pass is short. A bulk run holds it for the walk and the artists, then for one batch of
`NOTES_BATCH` notes at a time, leaving it free for `BATCH_GAP_S` between batches. The
lock is the kernel's, so a killed run frees it.

Every artist and cover is fetched behind a per-item guard (`_guarded_artist`,
`_guarded_cover`): an exception other than an interrupt, raised while fetching one item, records
that item as failed with the exception's type name and the normal retry clock, and the run goes
on. The watch log names a failed pass by its exception's type, and adds the message only for
the refusals whose messages are built value-free (`_VALUE_FREE_REFUSALS`).

Entry point assumptions: imported only; the caller builds the `Context` (and, for the loop, a
function that builds a fresh one so an override saved meanwhile is read).
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final, TextIO

import ln_album
import ln_artist
import ln_cache
import ln_cover
import ln_libs  # noqa: F401 - puts run_lock and the store on sys.path
import ln_notes_run
import ln_overrides
import ln_store_read
import ln_tags
from ln_names import artist_key
from ln_types import (
    AlbumRequest,
    ArtistSeed,
    Context,
    CoverRequest,
    Outcome,
    ReleaseGroup,
    SongRequest,
)

import run_lock
import stdio_utf8
import store_config
import store_db

#: Seconds between the watch loop's passes.
WATCH_INTERVAL_S: Final = 60.0
#: How long a bulk run waits for a watch pass to let go of the lock, polled once a second.
BULK_LOCK_WAIT_S: Final = 120.0
LOCK_POLL_S: Final = 1.0
#: How many album and song notes `bulk` fetches under one hold of the lock, and how long it
#: leaves the lock free before the next batch, so a watch pass or a relay `fetch_now` that
#: tries then gets in. A batch is about a minute of paced MusicBrainz requests.
NOTES_BATCH: Final = 25
BATCH_GAP_S: Final = 5.0
#: Printed when the lock wait runs out.
LOCK_HELD_MESSAGE: Final = "a watch pass holds the lock; try again in a minute"
#: Printed when another run takes the lock between batches and the wait runs out.
LOCK_LOST_MESSAGE: Final = (
    "the run lock was taken between batches; run bulk again to resume"
)
MISSING_ALBUMS_MESSAGE: Final = "the albums folder does not exist"
#: Printed, with the exception's type, when the walk cannot list a folder it meets.
UNLISTABLE_ALBUMS_MESSAGE: Final = "the albums folder cannot be listed"
#: The most due failures one watch pass retries, the longest-waiting first.
RETRIES_PER_PASS: Final = 20
#: The refusals whose messages name an entry or a version, never a path or a value, so the
#: watch log may print them; any other exception is logged by its type alone. The store's
#: `ConfigError` is not one: its message can hold the config file's absolute path, which
#: `status` shows with the home folder redacted.
_VALUE_FREE_REFUSALS: Final = (
    ln_overrides.OverrideError,
    ln_cache.CacheError,
    store_db.StoreError,
)
#: The states `summary_lines` counts, in order, with the words it prints for each.
_STATE_WORDS: Final = (
    ("sure", "sure"),
    ("review", "review"),
    ("no_match", "no match"),
    ("held", "held"),
    ("failed", "failed"),
    ("skipped", "skipped"),
)


def emit(line: str, stream: TextIO) -> None:
    """Print one line on `stream` with every character a terminal acts on spelled out.

    The one writer of linernotes' terminal lines (`ln_cli.say` and `complain` call it too):
    a line can quote an artist, an album or a file name from a tag or the store, and an
    escape sequence or a direction override in one could forge or hide a line the listener
    copies a command from (`review`). `printable` then spells a lone surrogate (a file name
    that is not UTF-8), which a strict stream would otherwise refuse with an exception.
    """
    print(stdio_utf8.printable(stdio_utf8.spell_unsafe(line)), file=stream)


def outcome_line(outcome: Outcome) -> str:
    """One outcome as `state  label  detail`."""
    return f"{outcome.state}  {outcome.label}  {outcome.detail}"


def count_line(outcomes: Sequence[Outcome]) -> str:
    """The count of every state, in `_STATE_WORDS` order."""
    return ", ".join(
        f"{sum(o.state == state for o in outcomes)} {word}"
        for state, word in _STATE_WORDS
    )


def summary_lines(outcomes: Sequence[Outcome]) -> list[str]:
    """One line per outcome that did something, then the counts of every state."""
    lines = [outcome_line(o) for o in outcomes if o.state != "skipped"]
    return [*lines, count_line(outcomes)]


def _take_lock(path: Path, sleep: Callable[[float], None]) -> run_lock.Lock | None:
    """The run lock, polled for up to `BULK_LOCK_WAIT_S`; None when it stayed held."""
    lock = run_lock.acquire(path, mode=store_config.FILE_MODE)
    for _ in range(int(BULK_LOCK_WAIT_S / LOCK_POLL_S)):
        if lock is not None:
            break
        sleep(LOCK_POLL_S)
        lock = run_lock.acquire(path, mode=store_config.FILE_MODE)
    return lock


# Broad on purpose, in both guards: a bulk run fails the one item and goes on,
# and in a watch pass one bad row must not hold the cursor, as a raised pass would every
# time. KeyboardInterrupt and SystemExit are not `Exception`s, so they still end the run.
def _guarded_artist(ctx: Context, seed: ArtistSeed, **options: bool) -> Outcome:
    """`fetch_artist`, with any exception recorded as this artist's failure by type name."""
    try:
        return ln_artist.fetch_artist(ctx, seed, **options)
    except Exception as error:  # noqa: BLE001 - recorded as the item's failure
        key, reason = artist_key(seed.name), type(error).__name__
        ln_cache.mark_artist_failed(
            ctx.cache, key=key, name=seed.name, reason=reason, now=ctx.now()
        )
        return Outcome(key, seed.name, "failed", reason)


def _guarded_cover(ctx: Context, request: CoverRequest) -> Outcome:
    """`fetch_cover`, with any exception recorded as this cover's failure by type name."""
    try:
        return ln_cover.fetch_cover(ctx, request)
    except Exception as error:  # noqa: BLE001 - recorded as the item's failure
        reason = type(error).__name__
        ln_cache.mark_cover_failed(
            ctx.cache, key=request.key, reason=reason, now=ctx.now(),
            artist=request.artist, album=request.album, catalog_id=request.catalog_id,
            catalog_provider=request.catalog_provider, artwork_url=request.artwork_url,
        )  # fmt: skip
        label = f"{request.artist or '?'} / {request.album or '?'}"
        return Outcome(request.key, label, "failed", reason)


def _walk(albums: Path) -> tuple[list[ArtistSeed], list[SongRequest], list[str]]:
    """The artists and songs found under `albums`, and the files it could not read.

    One walk reads each file's tags once and gives both. The names are collected rather
    than printed as they are met, so an `OSError` from here is always the walk's, never
    one from writing the output.
    """
    unreadable: list[str] = []
    songs = ln_tags.SongSet()
    seeds = ln_tags.seeds_from_folder(
        albums, on_skip=unreadable.append, on_song=songs.add
    )
    return seeds, songs.sorted(), unreadable


def _printer(out: TextIO) -> Callable[[Outcome], None]:
    """Print an outcome's line on `out`, unless it was skipped."""

    def show(outcome: Outcome) -> None:
        if outcome.state != "skipped":
            emit(outcome_line(outcome), out)

    return show


def _fetch_seeds(
    ctx: Context, seeds: Sequence[ArtistSeed], *, retry_failed: bool, out: TextIO
) -> list[Outcome]:
    """Fetch each artist in `seeds`, printing a line as each finishes."""
    show = _printer(out)
    outcomes: list[Outcome] = []
    for seed in seeds:
        outcome = _guarded_artist(ctx, seed, retry_failed=retry_failed)
        show(outcome)
        outcomes.append(outcome)
    return outcomes


def _fetch_notes_in_batches(
    ctx: Context,
    requests: Sequence[ln_notes_run.NoteRequest],
    *,
    retry_failed: bool,
    out: TextIO,
    sleep: Callable[[float], None],
) -> list[Outcome] | None:
    """Each album's and song's notes, `NOTES_BATCH` at a time, each batch under the lock.

    Between batches the lock is left free for `BATCH_GAP_S`, so a first bulk over a large
    folder (hours of paced requests) holds it at most one batch at a time, and a watch
    pass or a relay `fetch_now` that tries in a gap gets in. None when the lock stays held
    past `BULK_LOCK_WAIT_S`.
    """
    groups: ln_album.GroupMemo = {}
    show = _printer(out)
    outcomes: list[Outcome] = []
    for start in range(0, len(requests), NOTES_BATCH):
        if start:
            sleep(BATCH_GAP_S)
        lock = _take_lock(ctx.paths.lock, sleep)
        if lock is None:
            return None
        with lock:
            for request in requests[start : start + NOTES_BATCH]:
                outcome = ln_notes_run.guarded_note(
                    ctx, request, groups, retry_failed=retry_failed
                )
                show(outcome)
                outcomes.append(outcome)
    return outcomes


def _walk_and_fetch_artists(
    ctx: Context, albums: Path, *, retry_failed: bool, out: TextIO, err: TextIO
) -> tuple[list[ArtistSeed], list[SongRequest], list[Outcome]] | None:
    """Walk `albums` and fetch its artists, under the lock the caller holds; None refused."""
    try:
        seeds, songs, unreadable = _walk(albums)
    except OSError as error:
        emit(f"ERROR: {UNLISTABLE_ALBUMS_MESSAGE} ({type(error).__name__})", err)
        return None
    for name in unreadable:
        # "unreadable", not "skipped": that word is an outcome state in the counts line.
        emit(f"unreadable {name}", out)
    return seeds, songs, _fetch_seeds(ctx, seeds, retry_failed=retry_failed, out=out)


def bulk(
    ctx: Context,
    albums: Path,
    *,
    retry_failed: bool,
    out: TextIO,
    err: TextIO,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Fetch every artist under `albums`, then album and song notes; 0, 1 a failure, 2.

    The artists come first, so an album meets its artist's identity already settled, and
    the albums before the songs, so a song meets its album's tracks. The walk and the
    artists hold the lock once; the notes take it a batch at a time
    (`_fetch_notes_in_batches`). A line of artist counts, one of album counts and one of
    song counts end the run.

    A refusal is one `ERROR:` line on `err`, as every other command's is.
    """
    if not albums.is_dir():
        emit(f"ERROR: {MISSING_ALBUMS_MESSAGE}", err)
        return 2
    lock = _take_lock(ctx.paths.lock, sleep)
    if lock is None:
        emit(f"ERROR: {LOCK_HELD_MESSAGE}", err)
        return 2
    with lock:
        found = _walk_and_fetch_artists(
            ctx, albums, retry_failed=retry_failed, out=out, err=err
        )
    if found is None:
        return 2
    seeds, songs, outcomes = found
    requests = ln_notes_run.bulk_requests(seeds, songs)
    notes = _fetch_notes_in_batches(
        ctx, requests, retry_failed=retry_failed, out=out, sleep=sleep
    )
    if notes is None:
        emit(f"ERROR: {LOCK_LOST_MESSAGE}", err)
        return 2
    # The albums come first in `requests`, so their outcomes lead `notes`.
    album_count = sum(isinstance(r, AlbumRequest) for r in requests)
    albums_done, songs_done = notes[:album_count], notes[album_count:]
    emit(count_line(outcomes), out)
    emit(ln_notes_run.notes_count_line("albums", albums_done), out)
    emit(ln_notes_run.notes_count_line("songs", songs_done), out)
    every = [*outcomes, *notes]
    return 1 if any(o.state == "failed" for o in every) else 0


def _fetch_new(ctx: Context) -> list[Outcome]:
    """Fetch what the store gained past the cursor, a batch at a time, moving the cursor on."""
    outcomes: list[Outcome] = []
    groups: dict[str, list[ReleaseGroup]] = {}
    cursor = ln_cache.get_cursor(ctx.cache)
    while True:
        rows = ln_store_read.read_new(ctx.paths.store_db, cursor)
        outcomes += [_guarded_artist(ctx, seed) for seed in rows.seeds]
        outcomes += [_guarded_cover(ctx, request) for request in rows.covers]
        # After the artists, so an album meets its artist's identity already settled, and
        # songs after albums, so a song meets its album's tracks.
        outcomes += ln_notes_run.fetch_notes(ctx, rows.albums, rows.songs, groups)
        # Whatever the outcomes: a failure carries its own retry time (see ln_cache).
        ln_cache.set_cursor(ctx.cache, rows.last_id)
        cursor = rows.last_id
        if rows.count < ln_store_read.BATCH:
            return outcomes


def _retry_due(ctx: Context) -> list[Outcome]:
    """Retry up to `RETRIES_PER_PASS` failures whose retry time has come.

    A cover is rebuilt from its row. An artist's albums come from the store's listens; an
    artist with none there (known only from the albums folder) is left to `bulk`, whose seed
    carries the folder's albums and tags, so a retry here cannot turn it into a review.
    Album and song notes are rebuilt from their rows too, after the artists and covers, in
    what is left of the bound.
    """
    due = ln_cache.due_failures(ctx.cache, ctx.now())
    artist_keys = {d.key for d in due if d.kind == "artist"}
    albums = ln_store_read.albums_for(ctx.paths.store_db, artist_keys)
    outcomes: list[Outcome] = []
    for failure in due:
        if len(outcomes) == RETRIES_PER_PASS:
            break
        if failure.kind == "cover":
            request = CoverRequest(
                failure.key,
                failure.name,
                failure.album,
                failure.catalog_id,
                failure.catalog_provider,
                failure.artwork_url,
            )
            outcomes.append(_guarded_cover(ctx, request))
        elif failure.key in albums and failure.name:
            seed = ArtistSeed(failure.name, albums[failure.key])
            outcomes.append(_guarded_artist(ctx, seed))
    room = max(RETRIES_PER_PASS - len(outcomes), 0)
    return outcomes + ln_notes_run.retry_notes(ctx, room)


def watch_pass(ctx: Context, *, out: TextIO) -> list[Outcome]:
    """One pass over the store's new listens, then due retries; silent when the lock is held."""
    lock = run_lock.acquire(ctx.paths.lock, mode=store_config.FILE_MODE)
    if lock is None:
        return []
    with lock:
        outcomes = _fetch_new(ctx)
        outcomes += _retry_due(ctx)
    if any(o.state != "skipped" for o in outcomes):
        for line in summary_lines(outcomes):
            emit(line, out)
    return outcomes


def never_stop() -> bool:
    """The watch loop's default `stop`: the agent runs until it is killed."""
    return False


def _one_line(error: Exception) -> str:
    """`error` as a single line for the log: its type, and a value-free refusal's message.

    An `OSError` or `sqlite3.Error` message can hold a path, and any other exception's
    message is unknown, so only the type name is written for them.
    """
    if isinstance(error, _VALUE_FREE_REFUSALS):
        return (
            f"watch pass failed: {type(error).__name__}: {' '.join(str(error).split())}"
        )
    return f"watch pass failed: {type(error).__name__}"


def epoch_now() -> int:
    """This moment in epoch seconds, as the cache stores times."""
    return int(time.time())


def _record_pass(conn: sqlite3.Connection, now: int, error: Exception | None) -> None:
    """Note in the cache's `meta` how the pass went, for `status` to read.

    A failure keeps only the exception's type name: its message may hold a path. A good
    pass clears the failure, so a failure on record is always newer than the last good pass.
    """
    with ln_cache.transaction(conn):
        if error is None:
            ln_cache.set_meta(conn, ln_cache.PASS_OK_AT, str(now))
            ln_cache.delete_meta(conn, ln_cache.PASS_FAILED_AT)
            ln_cache.delete_meta(conn, ln_cache.PASS_FAILED_REASON)
        else:
            ln_cache.set_meta(conn, ln_cache.PASS_FAILED_AT, str(now))
            ln_cache.set_meta(conn, ln_cache.PASS_FAILED_REASON, type(error).__name__)


def _recorded_pass(ctx: Context, out: TextIO) -> None:
    """One watch pass, its result noted in the cache; a failed pass re-raises."""
    try:
        watch_pass(ctx, out=out)
    except Exception as error:
        _record_pass(ctx.cache, ctx.now(), error)
        raise
    _record_pass(ctx.cache, ctx.now(), None)


def _record_unbuilt(
    cache_path: Path | None, now: Callable[[], int], error: Exception, out: TextIO
) -> None:
    """Record a pass whose context could not be built, on the cache opened alone.

    A refused overrides file is the usual cause, and it fails every pass until fixed, so it
    must reach `status`. When the cache itself cannot be opened, the log line is all.
    """
    if cache_path is None:
        return
    try:
        conn = ln_cache.open_cache(cache_path)
        try:
            _record_pass(conn, now(), error)
        finally:
            conn.close()
    # The same rule as the loop's: log it and go on; the cache is what failed here.
    except Exception as second:
        emit(f"watch pass not recorded: {type(second).__name__}", out)


def _one_pass(
    make_ctx: Callable[[], Context],
    out: TextIO,
    cache_path: Path | None,
    now: Callable[[], int],
) -> None:
    """Build a context and run one recorded pass; raises what the pass raised."""
    try:
        ctx = make_ctx()
    except Exception as error:
        _record_unbuilt(cache_path, now, error, out)
        raise
    try:
        _recorded_pass(ctx, out)
    finally:
        ctx.cache.close()


def watch_loop(
    make_ctx: Callable[[], Context],
    *,
    out: TextIO,
    sleep: Callable[[float], None] = time.sleep,
    stop: Callable[[], bool] = never_stop,
    cache_path: Path | None = None,
    now: Callable[[], int] = epoch_now,
) -> int:
    """Run a pass every `WATCH_INTERVAL_S` until `stop()`; one bad pass never ends the loop.

    Each pass's outcome is noted in the cache (`_record_pass`), so a pass that fails every
    time (a refused overrides file, a locked store) shows in `status`. A pass whose context
    cannot be built is recorded on `cache_path`, at `now()`, when given.
    """
    while not stop():
        try:
            _one_pass(make_ctx, out, cache_path, now)
        # The agent must outlive one bad pass (a locked store, a full disk): log it, go on.
        except Exception as error:
            emit(_one_line(error), out)
        sleep(WATCH_INTERVAL_S)
    return 0
