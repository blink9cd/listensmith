"""Track facts: counted plays of a shown track, its album, and its artist, from the store.

`/track-facts/<key>` answers how many counted plays (`store_count.is_counted`, through
`store_count.plays`, corrections applied) the store holds of the shown track, of its
album, and of its artist since the store began, and when the track's first counted play
started. Names match by linernotes' `ln_names.name_key`, the key its cache and its
covers use, so a listen whose names differ only in case, spacing, or punctuation counts
with the others. A track is its artist, album, and title, so one song heard on two
albums counts apart on each; the album is its artist and album; a track whose record
names no album has no album count (`None`).

The store is read read-only, as `/recent` reads it: through `store_db.open_readonly`,
waiting at most linernotes' `READ_TIMEOUT_S` for a writer's lock, and refusing a store
of another schema as linernotes' own store reads do. One read tallies every play at
once (`tally_plays`), so every key is answered from the same `Tally`, and the table
reads again only when the store's files change: a new listen is a write to the store,
which changes its database or write-ahead log, so `store_signature`'s sizes and times
change with it. A refused read is named to `on_problem` by class and answers the last
tally, and is not retried until the files change again. Before any read has succeeded
there is no tally to answer, so `answer` is None, which the route sends as 503 rather
than claim zero plays.

Entry point assumptions: imported only, with `src/` on `sys.path` through `rl_libs`.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Final

import rl_libs  # noqa: F401 - puts linernotes' src/ and the store on sys.path
import ln_names
import ln_read
import store_count
import store_db
from ln_types import Paths
from rl_types import TrackNames
from store_count import Play
from store_db import StoreError

#: How long a store read waits for a writer's lock: linernotes' own read wait.
READ_TIMEOUT_S: Final = ln_read.READ_TIMEOUT_S
#: The failures a store read meets on purpose: sqlite's, another schema, the file system.
STORE_ERRORS: Final = (sqlite3.Error, StoreError, OSError)
#: The read signature before the first read, equal to no signature a store gives.
_UNREAD: Final = object()
#: The suffix sqlite gives a database's write-ahead log.
WAL_SUFFIX: Final = "-wal"
#: Number of trailing UTC calendar months returned in `Facts.monthly`.
MONTHLY_BUCKETS: Final = 12

#: A track's keys: its artist's, its album's ("" for none), and its title's.
TrackKey = tuple[str, str, str]
#: What the store's files looked like at a read: each file's (size, mtime_ns), or None.
Signature = tuple[tuple[int, int] | None, tuple[int, int] | None]


@dataclass(frozen=True)
class Facts:
    """One track's facts: counted plays, first play, monthly trend, and album track counts.

    `album` is None for a track with no album; `first_played` is the epoch seconds its
    first counted play started, None before one; `monthly` holds the trailing 12 UTC
    calendar months `[oldest..current]`; `album_tracks` maps normalized track titles
    in the queried album to their counted play counts (`{}` with no album or plays).
    """

    track: int
    album: int | None
    artist: int
    first_played: int | None
    monthly: tuple[int, ...] = (0,) * MONTHLY_BUCKETS
    album_tracks: Mapping[str, int] = field(default_factory=dict)


def _utc_month_index(epoch: float) -> int:
    """UTC calendar month as a monotonic index (`year * 12 + month - 1`)."""
    moment = datetime.fromtimestamp(epoch, tz=timezone.utc)
    return moment.year * 12 + (moment.month - 1)


def _text(value: object) -> str:
    """`value` when it is text, else "" (a damaged or absent name)."""
    return value if isinstance(value, str) else ""


def track_key(artist: str, album: str | None, title: str) -> TrackKey:
    """The keys a track is counted under, each name through `ln_names.name_key`."""
    return (
        ln_names.name_key(artist),
        ln_names.name_key(album or ""),
        ln_names.name_key(title),
    )


def play_key(played: Play) -> TrackKey:
    """The keys of the track `played` heard, read from its corrected metadata."""
    track = played.track
    return track_key(
        _text(track.get("artist_name")),
        _text(track.get("release_name")),
        _text(track.get("track_name")),
    )


@dataclass(frozen=True)
class Tally:
    """Counted plays by track (with first start and monthly counts), album, and artist."""

    tracks: Mapping[TrackKey, tuple[int, int]] = field(default_factory=dict)
    albums: Mapping[tuple[str, str], int] = field(default_factory=dict)
    artists: Mapping[str, int] = field(default_factory=dict)
    track_months: Mapping[TrackKey, Mapping[int, int]] = field(default_factory=dict)
    album_tracks: Mapping[tuple[str, str], Mapping[str, int]] = field(
        default_factory=dict
    )

    def facts(self, names: TrackNames, *, now: float | None = None) -> Facts:
        """The facts of the track played under `names`, with `monthly` anchored at `now`."""
        artist, album, title = track_key(names.artist, names.album, names.title)
        count, first = self.tracks.get((artist, album, title), (0, None))
        current_month = _utc_month_index(time.time() if now is None else now)
        start_month = current_month - (MONTHLY_BUCKETS - 1)
        by_month = self.track_months.get((artist, album, title), {})
        monthly = tuple(
            by_month.get(start_month + offset, 0) for offset in range(MONTHLY_BUCKETS)
        )
        album_counts = dict(self.album_tracks.get((artist, album), {})) if album else {}
        return Facts(
            track=count,
            album=self.albums.get((artist, album), 0) if album else None,
            artist=self.artists.get(artist, 0),
            first_played=first,
            monthly=monthly,
            album_tracks=album_counts,
        )


def tally_plays(plays: Iterable[Play]) -> Tally:
    """Every counted play in `plays`, counted by track, album, artist, and UTC month."""
    tracks: dict[TrackKey, tuple[int, int]] = {}
    albums: dict[tuple[str, str], int] = {}
    artists: dict[str, int] = {}
    track_months: dict[TrackKey, dict[int, int]] = {}
    album_tracks: dict[tuple[str, str], dict[str, int]] = {}
    for played in plays:
        if not played.counted:
            continue
        key = play_key(played)
        count, first = tracks.get(key, (0, played.listened_at))
        tracks[key] = (count + 1, min(first, played.listened_at))
        albums[key[:2]] = albums.get(key[:2], 0) + 1
        artists[key[0]] = artists.get(key[0], 0) + 1
        month_idx = _utc_month_index(played.listened_at)
        months = track_months.setdefault(key, {})
        months[month_idx] = months.get(month_idx, 0) + 1
        if key[1]:
            per_album = album_tracks.setdefault(key[:2], {})
            per_album[key[2]] = per_album.get(key[2], 0) + 1
    return Tally(tracks, albums, artists, track_months, album_tracks)


def _read_plays(database: Path) -> list[Play]:
    """Every play in the store at `database`, read-only; none with no store file."""
    conn = store_db.open_readonly(database, timeout=READ_TIMEOUT_S)
    if conn is None:
        return []
    try:
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if version != store_db.SCHEMA_VERSION:
            # As linernotes' store reads refuse it: another version's tables may differ.
            raise StoreError(f"store schema {version} is not the one this relay reads")
        return store_count.plays(conn)
    finally:
        conn.close()


def store_plays(paths: Paths) -> Callable[[], Sequence[Play]]:
    """The real read: every play in the store `paths` names."""
    return lambda: _read_plays(paths.store_db)


def _stat(path: Path) -> tuple[int, int] | None:
    """`path`'s size and modification time in ns; None when it cannot be read."""
    try:
        found = os.stat(path)
    except OSError:
        return None
    return found.st_size, found.st_mtime_ns


def store_signature(paths: Paths) -> Callable[[], Signature]:
    """The store's files as they stand: the database's and its write-ahead log's stats."""
    database = paths.store_db
    log = database.with_name(database.name + WAL_SUFFIX)
    return lambda: (_stat(database), _stat(log))


class FactsTable:
    """The store's tally, read again only when the store's files change."""

    def __init__(
        self,
        *,
        read: Callable[[], Sequence[Play]],
        signature: Callable[[], object],
        on_problem: Callable[[str], None] = lambda _cls: None,
    ) -> None:
        """A table reading plays through `read` whenever `signature()` changes."""
        self.read = read
        self.signature = signature
        self.on_problem = on_problem
        # One request reads at a time; the rest wait and share its tally.
        self._lock = threading.Lock()
        self._tally: Tally | None = None
        # The signature at the last read, refused or not; `_UNREAD` before the first.
        self._read_at: object = _UNREAD

    @classmethod
    def for_store(
        cls, paths: Paths, *, on_problem: Callable[[str], None] = lambda _cls: None
    ) -> FactsTable:
        """The table over the store `paths` names, read-only."""
        return cls(
            read=store_plays(paths),
            signature=store_signature(paths),
            on_problem=on_problem,
        )

    def _current(self) -> Tally | None:
        """The tally for the store as it stands, or the last; None before any; locked."""
        now = self.signature()
        if now == self._read_at:
            return self._tally
        self._read_at = now
        try:
            self._tally = tally_plays(self.read())
        except STORE_ERRORS as error:
            self.on_problem(type(error).__name__)
        return self._tally

    def answer(self, names: TrackNames, *, now: float | None = None) -> Facts | None:
        """The facts of the track played under `names`; None when the store was never read."""
        with self._lock:
            tally = self._current()
            return None if tally is None else tally.facts(names, now=now)
