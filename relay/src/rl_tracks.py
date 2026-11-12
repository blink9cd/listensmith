"""The relay's track table: each shown track's opaque key and what it resolved to.

`Tracks.resolve` turns a `playing_now` record into a `Resolved`: its lyrics (`rl_lyrics`),
its art (`rl_art`) and, only when it has no lyrics (M15), what linernotes holds for its
artist. A record's `ls_file_path` is confined by `rl_roots.resolve_inside` first; a path
refused or missing resolves with no lyrics and the stream's art lookup, so a stream cover
linernotes holds still shows.

Each track is resolved once per identity (`track_identity`) and held under a key minted
by `mint`, an unguessable token, in a least-recently-resolved table of `CAPACITY` tracks
holding no more than `HELD_BUDGET_BYTES` of art and encoded `/lyrics` answers together:
past either bound the least recently resolved tracks drop. A key the table has dropped
answers None, and the page shows its placeholder. One lock guards the table, because the server's threads call `get`
while the relay's thread calls `resolve`; the files are read outside it, so a slow disk
never holds up a page.

Every failure on the way is named to `on_problem` by class only, never by a path,
artist or title: each tag problem, `lrc_unreadable` and `txt_unreadable`, and the type
name of linernotes' `OverrideError` or a sqlite error, the two failures linernotes' reads
let out on purpose, after which the track resolves without that part. A refresh
that meets one of those changes nothing.

Entry point assumptions: imported only, with `src/` on `sys.path` through `rl_libs`.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
import threading
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Final, TypeVar

import rl_libs  # noqa: F401 - puts linernotes' src/ on sys.path before ln_read
import ln_overrides
import ln_read
import rl_art
import rl_lyrics
import rl_roots
import rl_tags
from ln_read import ArtistInfo
from ln_types import Paths
from rl_resources import lyrics_json
from rl_types import Art, Lyrics, LyricsKind, NowRecord, TimedLyrics, TrackInfo

#: How many tracks the table holds: the 64 newest.
CAPACITY: Final = 64
#: The most bytes the table holds at once, art and encoded `/lyrics` answers together;
#: past it the oldest tracks drop. Both count because each can be tens of megabytes for
#: one track (a 32 MiB picture; a `.lrc` of astral text, six bytes a character once
#: encoded), so a cap on track count alone would let 64 tracks hold gigabytes.
HELD_BUDGET_BYTES: Final = 256 * 1024 * 1024
#: The two failures linernotes' reads raise on purpose, caught and named by class.
LINERNOTES_ERRORS: Final = (ln_overrides.OverrideError, sqlite3.Error)
#: The prefix of a minted key, and the random bytes after it (16 hex digits).
KEY_PREFIX: Final = "k_"
KEY_BYTES: Final = 8
#: Where a `Resolved` keeps its encoded `/lyrics` answer.
_BODY_ATTRIBUTE: Final = "_lyrics_body"

_T = TypeVar("_T")


@dataclass(frozen=True)
class Resolved:
    """What one shown track resolved to; `artist` is None whenever `lyrics` is not."""

    key: str
    lyrics: Lyrics
    art: Art | None
    artist: ArtistInfo | None

    #: Guards this track's one encode of its `/lyrics` answer (`Tracks.lyrics_body`); one
    #: per track, so one track's encode never holds up another's. Not set by `replace`,
    #: which gives the copy a lock of its own.
    body_lock: threading.Lock = field(
        default_factory=threading.Lock, init=False, compare=False, repr=False
    )

    def held_body(self) -> bytes | None:
        """The encoded `/lyrics` answer this track keeps, or None before the first ask."""
        return self.__dict__.get(_BODY_ATTRIBUTE)


def track_identity(record: NowRecord) -> tuple[str, ...]:
    """What makes two records the same track: a file's path, else a stream's IDs and names."""
    if record.file_path is not None:
        return ("file", record.file_path)
    return (
        "stream",
        record.catalog_id or "",
        record.artist,
        record.album or "",
        record.title,
    )


def held_size(resolved: Resolved) -> int:
    """How many bytes `resolved` holds against the budget: its art and its kept body."""
    art = 0 if resolved.art is None else len(resolved.art.data)
    return art + len(resolved.held_body() or b"")


def mint_key() -> str:
    """A fresh unguessable key: `k_` and 16 random hex digits."""
    return KEY_PREFIX + secrets.token_hex(KEY_BYTES)


def lyrics_kind(lyrics: Lyrics) -> LyricsKind:
    """How a `now` event names `lyrics`."""
    if lyrics is None:
        return "none"
    return "timed" if isinstance(lyrics, TimedLyrics) else "untimed"


def has_panel(artist: ArtistInfo | None) -> bool:
    """Whether `artist` holds anything a panel shows: a summary, a page link or a photo."""
    if artist is None:
        return False
    return any(
        part is not None for part in (artist.summary, artist.page_url, artist.photo)
    )


@dataclass(frozen=True)
class _Entry:
    """One held track: what it resolved to, and the artist name it was resolved for."""

    resolved: Resolved
    artist: str


class Tracks:
    """The bounded table of shown tracks, keyed by identity and by opaque key."""

    def __init__(
        self,
        *,
        roots: Sequence[Path],
        ln_paths: Paths,
        mint: Callable[[], str] = mint_key,
        on_problem: Callable[[str], None] = lambda _cls: None,
    ) -> None:
        """An empty table confining files to `roots` and reading linernotes at `ln_paths`."""
        self.roots = tuple(roots)
        self.ln_paths = ln_paths
        self.mint = mint
        self.on_problem = on_problem
        self._lock = threading.Lock()
        self._by_identity: OrderedDict[tuple[str, ...], _Entry] = OrderedDict()
        self._identity_by_key: dict[str, tuple[str, ...]] = {}
        # The bytes every held track carries (`held_size`), for the budget; changed only
        # under the lock, as is a held track's body, so the two always agree.
        self._held_bytes = 0

    @property
    def held_bytes(self) -> int:
        """The bytes of art and kept bodies the table holds now."""
        with self._lock:
            return self._held_bytes

    def _guarded(self, read: Callable[[], _T], fallback: _T) -> _T:
        """`read()`, or `fallback` with the class named when linernotes refuses."""
        try:
            return read()
        except LINERNOTES_ERRORS as error:
            self.on_problem(type(error).__name__)
            return fallback

    def _artist(self, name: str) -> ArtistInfo | None:
        """What linernotes holds for `name`; None when nothing, or when it refuses."""
        return self._guarded(lambda: ln_read.artist_info(self.ln_paths, name), None)

    def _read(self, record: NowRecord) -> tuple[Lyrics, Art | None]:
        """The lyrics and art of `record`, from its confined file or as a stream."""
        audio = None
        if record.file_path is not None:
            audio = rl_roots.resolve_inside(record.file_path, self.roots)
        tags = None
        lyrics: Lyrics = None
        if audio is not None:
            tags = rl_tags.read_tags(audio)
            for problem in tags.problems:
                self.on_problem(problem)
            lyrics = rl_lyrics.lyrics_for(audio, tags, on_problem=self.on_problem)
        art = self._guarded(
            lambda: rl_art.art_for(
                audio,
                tags,
                ln_paths=self.ln_paths,
                catalog_id=record.catalog_id,
                artist=record.artist,
                album=record.album,
            ),
            None,
        )
        return lyrics, art

    def _fresh_key(self) -> str:
        """A minted key no held track uses; the lock is held."""
        key = self.mint()
        while key in self._identity_by_key:
            key = self.mint()
        return key

    def _hit(self, identity: tuple[str, ...]) -> Resolved | None:
        """The held track for `identity`, made the newest; None when not held."""
        with self._lock:
            entry = self._by_identity.get(identity)
            if entry is None:
                return None
            self._by_identity.move_to_end(identity)
            return entry.resolved

    def _hold(
        self, identity: tuple[str, ...], record: NowRecord, parts: Resolved
    ) -> Resolved:
        """Hold `parts` under a fresh key as the newest track, then keep the table in bounds."""
        with self._lock:
            held = self._by_identity.get(identity)
            if held is not None:
                return held.resolved  # another caller resolved it while this one read
            resolved = replace(parts, key=self._fresh_key())
            self._by_identity[identity] = _Entry(resolved, record.artist)
            self._identity_by_key[resolved.key] = identity
            self._held_bytes += held_size(resolved)
            self._evict_past_bounds()
            return resolved

    def _evict_past_bounds(self) -> None:
        """Drop the oldest tracks past `CAPACITY` or `HELD_BUDGET_BYTES`; the lock is held.

        The newest track always stays, so one image past the whole budget is still shown.
        The budget is read at call time, so a test can lower it.
        """
        while len(self._by_identity) > 1 and (
            len(self._by_identity) > CAPACITY or self._held_bytes > HELD_BUDGET_BYTES
        ):
            _, oldest = self._by_identity.popitem(last=False)
            del self._identity_by_key[oldest.resolved.key]
            self._held_bytes -= held_size(oldest.resolved)

    def _is_held(self, resolved: Resolved) -> bool:
        """Whether `resolved` itself is the track the table holds under its key; locked."""
        identity = self._identity_by_key.get(resolved.key)
        return identity is not None and self._by_identity[identity].resolved is resolved

    def _keep_body(self, resolved: Resolved, body: bytes) -> None:
        """Keep `body` on `resolved`, counting it when the table still holds the track.

        Set under the table's lock so eviction, which counts a track by what it holds,
        never subtracts a body that was not added. A track already dropped or replaced
        keeps its body uncounted: only the request holding it still reaches it.
        """
        with self._lock:
            # Not a field, so it stays out of equality and `replace`; set through object
            # because the class is frozen.
            object.__setattr__(resolved, _BODY_ATTRIBUTE, body)
            if self._is_held(resolved):
                self._held_bytes += len(body)
                self._evict_past_bounds()

    def lyrics_body(self, resolved: Resolved) -> bytes:
        """What `/lyrics/<key>` answers for `resolved`, as JSON, encoded once and kept.

        The largest answer the caps allow is tens of megabytes, so encoding it per
        request would let many home peers each force a fresh encode; kept, it counts
        against `HELD_BUDGET_BYTES`. A kept answer is returned without a lock, and the
        track's own lock makes two first requests at once encode it once between them.
        """
        body = resolved.held_body()
        if body is not None:
            return body
        with resolved.body_lock:
            body = resolved.held_body()
            if body is None:
                body = json.dumps(lyrics_json(resolved.lyrics)).encode("utf-8")
                self._keep_body(resolved, body)
            return body

    def resolve(self, record: NowRecord) -> Resolved:
        """The track `record` plays, read on its first record and held after that."""
        identity = track_identity(record)
        held = self._hit(identity)
        if held is not None:
            return held
        lyrics, art = self._read(record)
        artist = self._artist(record.artist) if lyrics is None else None
        return self._hold(identity, record, Resolved("", lyrics, art, artist))

    def get(self, key: str) -> Resolved | None:
        """The track held under `key`, or None when the table no longer holds it."""
        with self._lock:
            identity = self._identity_by_key.get(key)
            return None if identity is None else self._by_identity[identity].resolved

    def _lyricless_of(self, artist: str) -> list[tuple[tuple[str, ...], _Entry]]:
        """The held tracks by `artist` with no lyrics, the ones an artist panel serves."""
        with self._lock:
            return [
                (identity, entry)
                for identity, entry in self._by_identity.items()
                if entry.artist == artist and entry.resolved.lyrics is None
            ]

    def refresh_artist(self, artist: str) -> list[str]:
        """Re-read linernotes for `artist`'s lyricless tracks; the keys whose panel changed."""
        candidates = self._lyricless_of(artist)
        if not candidates:
            return []
        try:
            info = ln_read.artist_info(self.ln_paths, artist)
        except LINERNOTES_ERRORS as error:
            self.on_problem(type(error).__name__)
            return []  # nothing new is known, so every track stays as it is
        changed = []
        with self._lock:
            for identity, entry in candidates:
                current = self._by_identity.get(identity)
                if current is None or current.resolved.artist == info:
                    continue  # dropped while linernotes was read, or nothing new
                resolved = replace(current.resolved, artist=info)
                self._by_identity[identity] = _Entry(resolved, artist)
                # The copy keeps no body, so the old track's body stops counting.
                self._held_bytes += held_size(resolved) - held_size(current.resolved)
                changed.append(resolved.key)
        return changed

    def info(self, resolved: Resolved) -> TrackInfo:
        """Which routes answer for `resolved`, as a `now` event carries it."""
        return TrackInfo(
            key=resolved.key,
            lyrics=lyrics_kind(resolved.lyrics),
            art=resolved.art is not None,
            artist_panel=resolved.lyrics is None and has_panel(resolved.artist),
        )
