"""The relay's orchestrator: records in, one view out, pushed to every page when it changes.

`Relay` ties the feed state (`rl_feed`), the track table (`rl_tracks`), the hub
(`rl_events`) and the artist fetch (`rl_fetch`) together. Each entry point settles the feed
at the relay's time first (`Feed.advance`, the only call that hands the display over), then
resolves the followed record's track when it is not the one already shown, then builds the
`View`:

- `submit` takes a record a server thread has validated, and pushes when the view changed.
- `tick`, called once a second, pushes when the view changed: playing went stale, a player
  stopped and another took over, a silence ran out into idle, the track ended.
- `next_wait` answers how long the tick thread may wait before its next `tick`: the tick
  interval, or less when the shown track ends sooner, so its push lands on that moment.
- `current_view` answers the view a new `/events` client receives first, and pushes nothing.
- `on_artist_held`, called by the fetch worker after a fetch, re-reads that artist's
  held tracks, lyrics or not, and pushes when the followed track is one of them, so the
  artist panel, or a tile's artist record, appears while the song plays.

- `nudge_lyrics`, called by the server for `POST /1/lyrics-offset`, steps a held file
  track's saved lyrics nudge (`rl_offsets`), holds the track with it, and pushes when it
  is the followed track, so every page refetches its lyrics at the new timing.

It also holds the cover wall's recent table (`rl_recent`), which the server's `/recent`
and `/cover/<key>` answer from; it shares nothing with the view and takes no lock here.

"Changed" compares the shown state, the followed record, its track info and `ended`,
never the position: a heartbeat of the followed player replaces its record and so pushes a fresh
position (the clock rebase), while a heartbeat of another player changes nothing shown.

**The clock rebase.** A view's `position_s` is the followed record's position advanced by
the time since that record ARRIVED, on the relay's own clock, so the Mac's clock and the
relay's never mix; `measured_at` is used only as the record's own origin. The arrival is
the feed's (`Feed.arrival_of`), its one source.

**The end.** A view's `ended` is `rl_feed.is_ended` at that rebased position, with the
contract's `end_tolerance_seconds`, so it comes from the player alone, never from lyrics.
Each view built also notes when, on the relay's clock, a running track not yet ended will
end (`rl_feed.seconds_to_end`), which `next_wait` shortens the tick's wait to.

**The fetch.** On each new play of the followed player (a new `ls_play_id`, or a new
track) whose track has no lyrics, a music track whose artist linernotes holds nothing for
(or holds as `failed`) is handed to the worker. A later record of the same play never
hands it again, so a failed artist is retried on its next new play, no sooner.

One lock serializes every entry point, because the feed is a plain state machine and the
server's threads, the tick thread and the fetch worker's thread all call in. `submit`
reads a new track's files before taking it. Frames are published while it is held,
so pages receive them in the order the feed settled; `Hub.publish` takes only its own
lock and does no I/O, and nothing holding the hub's lock calls into the relay, so the
order is always the relay's lock, then the hub's. A track first followed by a hand-over
is still read under it, once.

Entry point assumptions: imported only, with `src/` on `sys.path` through `rl_libs`.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import rl_libs  # noqa: F401 - puts linernotes' src/ on sys.path before ln_types
import rl_bg_fetch
import rl_events
import rl_feed
import rl_fetch
import rl_lookup_prefs
import rl_lyrics_cache
import rl_offsets
import rl_supplement
import rl_tracks
from ln_http import Fetcher
from ln_types import ArtistSeed
from rl_feed import Feed
from rl_recent import RecentTable, store_reader
from rl_fetch import FetchWorker
from rl_events import Hub
from rl_tracks import Resolved, Tracks
from rl_types import NowRecord, PlayerKey, TimedLyrics, TrackInfo, View, view_json

#: The SSE event name every view is pushed as; the page listens for it.
NOW_EVENT = "now"
#: The media type whose artists are fetched; a podcast's or a radio show's are not.
FETCHED_MEDIA = "music"
#: The record state that shows no track, so `submit` reads none for it.
STOPPED = "stopped"
#: The artist state linernotes keeps for a fetch that failed, which a new play retries.
FAILED_STATE = "failed"

#: Why `nudge_lyrics` refused: no track held under the key; a track that is not a file
#: or has no timed lyrics; a table that cannot take another track; a save that failed.
UNKNOWN_KEY = "unknown_key"
NOT_NUDGEABLE = "not_nudgeable"
TABLE_FULL = "table_full"
NOT_SAVED = "not_saved"

#: What decides whether a view changed: the state, the followed record, the track info,
#: and whether the track ended.
_Signature = tuple[str, NowRecord | None, TrackInfo | None, bool]
#: A play of the followed player: the player, its play ID, and the track's identity.
_Play = tuple[PlayerKey, str | None, tuple[str, ...]]


def wants_fetch(
    record: NowRecord, resolved: Resolved, *, online_lookup_notes: bool = False
) -> bool:
    """Whether `record`'s artist goes to the fetch worker.

    By default only for a lyricless music track; when `online_lookup_notes` is enabled,
    also for tracks with lyrics so the Artist tile fills in on play (item 51).
    """
    if record.media_type != FETCHED_MEDIA:
        return False
    if resolved.lyrics is not None and not online_lookup_notes:
        return False
    return resolved.artist is None or resolved.artist.state == FAILED_STATE


def seed_of(record: NowRecord) -> ArtistSeed:
    """The artist seed for `record`: its name, and its album title when it has one."""
    albums = frozenset() if record.album is None else frozenset({record.album})
    return ArtistSeed(record.artist, albums)


class Relay:
    """The one view every page shows, kept and pushed."""

    def __init__(
        self,
        *,
        feed: Feed,
        tracks: Tracks,
        hub: Hub,
        worker: FetchWorker | None,
        clock: Callable[[], float],
        end_tolerance_s: float,
        recent: RecentTable | None = None,
        lookup_prefs: rl_lookup_prefs.LookupPrefsStore | None = None,
        lyricsmith_cmd: tuple[str, ...] | None = None,
    ) -> None:
        """A relay showing nothing yet; `clock` is the relay's own wall clock.

        `end_tolerance_s` is the contract's `end_tolerance_seconds` (`rl_feed.is_ended`).

        With no `recent` table, one reads the store linernotes' paths in `tracks` name,
        confining files to the same roots and naming problems the same way.
        """
        self._feed = feed
        if recent is None:
            recent = RecentTable(
                read=store_reader(tracks.ln_paths),
                roots=tracks.roots,
                ln_paths=tracks.ln_paths,
                clock=clock,
                on_problem=tracks.on_problem,
            )
        self._recent = recent
        self._tracks = tracks
        self._hub = hub
        self._worker = worker
        self._clock = clock
        self._end_tolerance_s = end_tolerance_s
        self.lookup_prefs = (
            rl_lookup_prefs.LookupPrefsStore(
                tracks.ln_paths.root.parent / rl_lookup_prefs.PREFS_FILE_NAME
            )
            if lookup_prefs is None
            else lookup_prefs
        )
        self.lyricsmith_cmd = (
            rl_lookup_prefs.discover_lyricsmith()
            if lyricsmith_cmd is None
            else lyricsmith_cmd
        )
        self._lock = threading.Lock()
        self._play: _Play | None = None
        self._resolved: Resolved | None = None
        self._sent: _Signature = ("idle", None, None, False)
        self._end_due: float | None = None
        self._control_guard: tuple[PlayerKey, str | None, float, float] | None = None
        self._supplements = rl_supplement.SupplementSlot()

    @property
    def tracks(self) -> Tracks:
        """The track table, which the server's read routes look keys up in."""
        return self._tracks

    @property
    def recent(self) -> RecentTable:
        """The cover wall's albums, which `/recent` and `/cover/<key>` answer from."""
        return self._recent

    @property
    def hub(self) -> Hub:
        """The hub every `/events` client subscribes to."""
        return self._hub

    def close(self) -> None:
        """End every page's stream, and stop the fetch worker when there is one."""
        self._hub.close()
        if self._worker is not None:
            self._worker.stop()

    def clock_now(self) -> float:
        """Current relay clock reading (seconds)."""
        return self._clock()

    def submit(self, record: NowRecord) -> None:
        """Take a validated `playing_now` record; push when the view changed."""
        import rl_control

        if record.state != STOPPED:
            self._tracks.resolve(record)
        with self._lock:
            now = self._clock()
            if rl_control.is_stale_after_control(self._control_guard, record, now):
                return
            self._feed.accept(record, now)
            self._publish(self._frame_if_changed(self._settle(now)))

    def apply_control(self, action: str, position_seconds: float | None = None) -> None:
        """Apply a confirmed `seek`/`playpause` to the followed record and push `now`."""
        import rl_control

        rl_control.apply_to_relay(self, action, position_seconds)

    def accept_supplement(self, supplement: rl_supplement.Supplement) -> None:
        """Store `supplement`; merge and push `now` immediately if it matches the active play."""
        with self._lock:
            now = self._clock()
            self._feed.advance(now)
            state = self._feed.shown(now)
            record = self._feed.followed()
            if (
                state != "idle"
                and record is not None
                and record.play_id == supplement.play_id
            ):
                self._supplements.activate(supplement)
                identity = rl_tracks.track_identity(record)
                rl_lyrics_cache.patch_track(
                    self._tracks,
                    identity,
                    lambda r: rl_supplement.merge_supplement(
                        r, supplement, record.artist, record.title
                    ),
                )
                self._publish(self._frame_if_changed(self._settle(now)))
            else:
                self._supplements.record_pending(supplement)

    def tick(self) -> None:
        """Settle the feed at the relay's time; push when the view changed."""
        with self._lock:
            self._publish(self._frame_if_changed(self._settle(self._clock())))

    def next_wait(self, interval_s: float) -> float:
        """How long the tick thread waits for its next `tick`: `interval_s`, or less.

        Less when the last view built ends sooner, so that tick pushes the ended view at
        its moment; never below zero, for an end already due.
        """
        with self._lock:
            if self._end_due is None:
                return interval_s
            return min(interval_s, max(0.0, self._end_due - self._clock()))

    def current_view(self) -> View:
        """The view at the relay's time, as a new page receives it; pushes nothing."""
        with self._lock:
            return self._settle(self._clock())

    def on_artist_held(self, artist: str) -> None:
        """Re-read `artist`'s held tracks; push when the followed track's view changed.

        Runs on the fetch worker's thread. linernotes is read before the lock is taken,
        so a slow cache never holds up a page.
        """
        changed = self._tracks.refresh_artist(artist)
        with self._lock:
            shown = self._resolved
            if shown is None or shown.key not in changed:
                return
            self._publish(self._frame_if_changed(self._settle(self._clock())))

    def nudge_lyrics(self, key: str, step: str) -> int | str:
        """Step the lyrics nudge of the track held under `key`; the new nudge, or why not.

        Only a file track with timed lyrics can be nudged. The table is saved first, so a
        failed save (named `offsets_unwritable` to the table's problem logger) changes
        nothing. Then the file's held copy, under whatever key it holds by then
        (`Tracks.renudge`), takes the new nudge, and the view is pushed when
        it is the followed track. Runs under the relay's lock, so two nudges never race.
        """
        with self._lock:
            held = self._tracks.held_track(key)
            if held is None:
                return UNKNOWN_KEY
            identity, resolved = held
            if identity[0] != "file" or not isinstance(resolved.lyrics, TimedLyrics):
                return NOT_NUDGEABLE
            try:
                nudge = self._tracks.offsets.step(identity[1], step)
            except rl_offsets.TableFull:
                return TABLE_FULL
            except OSError:
                self._tracks.on_problem(rl_offsets.OFFSETS_UNWRITABLE)
                return NOT_SAVED
            self._tracks.renudge(identity, nudge)
            if self._resolved is not None and self._resolved.key == key:
                self._publish(self._frame_if_changed(self._settle(self._clock())))
            return nudge

    def _settle(self, now: float) -> View:
        """Advance the feed to `now`, resolve a newly followed play, and build the view."""
        # Cleared first, so a settle that raises (in `_resolve` or `Tracks.info`) leaves no
        # deadline behind: a stale past one would make `next_wait` answer 0 forever.
        self._end_due = None
        self._feed.advance(now)
        state = self._feed.shown(now)
        record = self._feed.followed()
        if state == "idle" or record is None:
            if self._play is not None:
                self._play = self._resolved = None
                self._supplements.clear()
            return View("idle", 0.0, 1.0, None, None, False)
        resolved = self._resolve(record)
        arrived = self._feed.arrival_of(record.player)
        position = rl_feed.position_at(
            record, record.measured_at + max(0.0, now - arrived)
        )
        info = self._tracks.info(resolved)
        ended = self._ended(record, position, now)
        return View(state, position, record.rate, record, info, ended)

    def _ended(self, record: NowRecord, position: float, now: float) -> bool:
        """Whether `record` has ended at `position`; notes when it will, if it runs on."""
        tolerance = self._end_tolerance_s
        remaining = rl_feed.seconds_to_end(record, position, tolerance)
        self._end_due = None if remaining is None else now + remaining
        return rl_feed.is_ended(record, position, tolerance)

    def mark_never_search(self, key: str) -> bool:
        """Mark `key` never-search, clear auto-fetched lyrics only, and push `now`."""
        held = self._tracks.held_track(key)
        if held is None:
            return False
        identity, _resolved = held
        self._tracks.lyrics_cache.mark_never_search(identity)
        rl_lyrics_cache.patch_track(
            self._tracks,
            identity,
            lambda r: (
                replace(r, lyrics=None, lyrics_cached=False) if r.lyrics_cached else r
            ),
        )
        with self._lock:
            if self._resolved is not None and self._resolved.key == key:
                self._publish(self._frame_if_changed(self._settle(self._clock())))
        return True

    def _submit_extra_lookups(
        self,
        record: NowRecord,
        resolved: Resolved,
        identity: tuple[str, ...],
        prefs: rl_lookup_prefs.LookupPrefs,
    ) -> None:
        """Queue optional background lyrics and album notes fetches."""
        if self._worker is None or record.media_type != FETCHED_MEDIA:
            return
        if (
            prefs.auto_fetch_lyrics
            and resolved.lyrics is None
            and self.lyricsmith_cmd is not None
            and not self._tracks.lyrics_cache.is_never_search(identity)
        ):
            cmd = self.lyricsmith_cmd
            key = f"lyrics:{rl_lyrics_cache.identity_hash(identity)}"
            self._worker.submit_task(
                key, lambda: self._fetch_lyrics_bg(cmd, record, identity)
            )
        if prefs.online_lookup_notes and record.album and resolved.album is None:
            album = record.album
            key = f"album:{rl_lyrics_cache.identity_hash(('album', record.artist, album))}"
            self._worker.submit_task(
                key, lambda: self._fetch_album_bg(record.artist, album, identity)
            )

    def _fetch_lyrics_bg(
        self, cmd: tuple[str, ...], record: NowRecord, identity: tuple[str, ...]
    ) -> None:
        """Run `lyricsmith fetch` in the background, cache result, and push SSE `now`."""
        rl_bg_fetch.fetch_lyrics_bg(self, cmd, record, identity)

    def _fetch_album_bg(
        self, artist: str, album: str, identity: tuple[str, ...]
    ) -> None:
        """Run `ln_read.fetch_album_now` in the background and refresh the held track."""
        rl_bg_fetch.fetch_album_bg(self, artist, album, identity)

    def _fetch_cover_bg(self, record: NowRecord, identity: tuple[str, ...]) -> None:
        """Run `ln_read.fetch_cover_now` in the background, patch `Tracks`, and push `now`."""
        rl_bg_fetch.fetch_cover_bg(self, record, identity)

    def _resolve(self, record: NowRecord) -> Resolved:
        """The followed record's track: read on a new track, else the table's newest copy.

        A new play hands eligible lookups to the worker (`wants_fetch`, lyrics, album notes, covers).
        """
        identity = rl_tracks.track_identity(record)
        held = self._resolved
        if held is not None and self._play is not None and self._play[2] == identity:
            # The table holds the newest copy, since a refreshed artist replaces the entry.
            resolved = self._tracks.get(held.key) or held
        else:
            resolved = self._tracks.resolve(record)
        play: _Play = (record.player, record.play_id, identity)
        if play != self._play:
            supp = self._supplements.on_new_play(record.play_id)
            if supp is not None:
                merged = rl_supplement.merge_supplement(
                    resolved, supp, record.artist, record.title
                )
                if merged is not resolved:
                    rl_lyrics_cache.patch_track(
                        self._tracks, identity, lambda _r: merged
                    )
                    resolved = merged
            if self._worker is not None:
                prefs = self.lookup_prefs.get()
                if wants_fetch(
                    record, resolved, online_lookup_notes=prefs.online_lookup_notes
                ):
                    self._worker.submit(seed_of(record))
                self._submit_extra_lookups(record, resolved, identity, prefs)
                rl_bg_fetch.submit_cover_fetch(self, record, resolved, identity)
        self._play, self._resolved = play, resolved
        return resolved

    def _signature(self, view: View) -> _Signature:
        """What decides whether `view` differs from the one last pushed."""
        return (view.state, view.record, view.track, view.ended)

    def _frame_if_changed(self, view: View) -> bytes | None:
        """The frame for `view` when it differs from the last pushed, else None."""
        signature = self._signature(view)
        if signature == self._sent:
            return None
        self._sent = signature
        return self._frame(view)

    def _frame(self, view: View) -> bytes:
        """The `now` frame carrying `view`."""
        return rl_events.frame_event(NOW_EVENT, view_json(view))

    def _publish(self, frame: bytes | None) -> None:
        """Hand `frame` to every page, when there is one."""
        if frame is not None:
            self._hub.publish(frame)


def start_relay(
    *,
    feed: Feed,
    tracks: Tracks,
    hub: Hub,
    clock: Callable[[], float],
    end_tolerance_s: float,
    home: Path,
    fetch: Fetcher,
    on_problem: Callable[[str], None],
) -> Relay:
    """A relay with its fetch worker started: each fetch done refreshes the relay's view.

    The worker fetches into linernotes' data under `home` with the one `fetch` built at
    start (`linernotes.md`, "The read API"), names each problem by class to
    `on_problem`, and calls the relay's `on_artist_held` after each fetch. Nothing is
    submitted before the relay exists, so the worker never calls back before then.
    """
    built: list[Relay] = []
    worker = rl_fetch.FetchWorker(
        home,
        fetch,
        lambda artist: built[0].on_artist_held(artist),
        on_problem=on_problem,
    )
    built.append(
        Relay(
            feed=feed,
            tracks=tracks,
            hub=hub,
            worker=worker,
            clock=clock,
            end_tolerance_s=end_tolerance_s,
        )
    )
    return built[0]
