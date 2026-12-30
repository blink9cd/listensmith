"""The cover wall's albums: the newest the store holds, each under an opaque key, and its art.

`RecentTable.refresh` reads the store's newest albums through linernotes' read-only
`ln_read.recent_albums` (its `store_db.open_readonly` opener; nothing here writes the
store) and answers the `/recent` body: each album's key, newest first, at most
`RECENT_MAX`, and the newest listen's title, artist, and seconds since it was heard. A
store that is absent, locked past linernotes' wait, of another schema, or unreadable
answers no albums, its failure named to `on_problem` by class only.

`RecentTable.answer` is what the server answers `/recent` with: one read shared for
`RECENT_TTL_S` by every request, its age recounted on each, since one read walks the
store's listens and any home-network peer may ask in a loop. A request that arrives
while the read is in flight waits for it rather than starting another. A refused read
is shared the same way, so a locked store is waited on once per window, not once per
request.

Each album is held under a key minted by `rl_tracks.mint_key`, by `album_identity`, so the
same album keeps its key across refreshes and the page's cached cover stays valid. The
table holds at most `RECENT_MAX` albums; past it the least recently listed drop, and
their keys answer nothing.

`RecentTable.cover` reads an album's art on each request, in `rl_art.art_for`'s order:
the newest listened file's embedded picture, its folder's cover, and, when no file was
read (a stream, or a path `rl_roots.resolve_inside` refused), linernotes' cover. Each is
capped at `rl_tags.MAX_ART_BYTES` by the readers; the browser keeps the answer for a day
by its cache header, so nothing is held here. A file outside the music roots is never
opened. Any home-network peer may ask, so each peer (`rl_net.peer_key`) runs one read at
a time, the home network at most `COVER_READS_MAX` at once, and this Mac's loopback one
more of its own, so no one address looping one key can starve another (a device with
several addresses can still take the network's reads); a request that finds no slot free
within `COVER_WAIT_S` is `CoversBusy`, which the server answers 503.

Entry point assumptions: imported only, with `src/` on `sys.path` through `rl_libs`.
"""

from __future__ import annotations

import os
import sqlite3
import threading
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, TypedDict

import rl_libs  # noqa: F401 - puts linernotes' src/ on sys.path before ln_read
import ln_names
import ln_read
import ln_recent_tracks
import rl_art
import rl_net
import rl_roots
import rl_tags
import rl_tracks
from ln_recent_tracks import RecentTrack
from ln_store_read import RecentAlbum
from ln_types import Paths
from rl_types import Art
from store_db import StoreError

#: The most albums `/recent` lists, and the most the table holds keys for.
RECENT_MAX: Final = 96
#: The most chronological recent tracks `/recent` lists.
RECENT_TRACKS_MAX: Final = 12
#: The failures a store read meets on purpose: sqlite's, another schema, the file system.
STORE_ERRORS: Final = (sqlite3.Error, StoreError, OSError)
#: How long one `/recent` read is shared, in seconds. One read of a store of 100,000
#: listens took about 200 ms, so a peer asking in a loop costs at most that per window.
RECENT_TTL_S: Final = 5.0
#: The most cover reads the home network runs at once, one per peer. Each may read a whole
#: tag block, so a burst of `/cover` requests is bounded here rather than by the peer cap
#: alone; loopback's one read is beside these, never one of them.
COVER_READS_MAX: Final = 2
#: How long a cover read waits for a free slot before it is refused as busy.
COVER_WAIT_S: Final = 2.0


class CoversBusy(Exception):
    """Every cover read slot stayed taken through `COVER_WAIT_S`; the caller sheds the request."""


#: Reads the `limit` newest albums, newest first.
Reader = Callable[[int], Sequence[RecentAlbum]]
#: Reads the `limit` newest distinct tracks, newest first.
TrackReader = Callable[[int], Sequence[RecentTrack]]


def store_reader(paths: Paths) -> Reader:
    """The real read: linernotes' `recent_albums` over the store `paths` names."""
    return lambda limit: ln_read.recent_albums(paths, limit=limit)


def store_track_reader(paths: Paths) -> TrackReader:
    """The real read: linernotes' `recent_tracks` over the store `paths` names."""
    return lambda limit: ln_recent_tracks.recent_tracks(
        paths.store_db, limit=limit, timeout_s=ln_read.READ_TIMEOUT_S
    )


def album_identity(album: RecentAlbum) -> tuple[str, ...]:
    """What makes two listed albums the same: a file's folder, an Apple catalog ID, or names.

    A file's folder plus album name (without track artist) keeps one key across tracks
    of a multi-artist compilation in the same folder while still separating two albums
    that share a folder. Non-Apple streaming providers carry track-level catalog IDs, so
    only Apple Music (or legacy records omitting `catalog_provider`) group by catalog ID;
    all other streams group by normalized `(artist, album)`.
    """
    if album.file_path is not None:
        folder = os.path.dirname(album.file_path)
        return ("file", folder, album.album)
    if album.catalog_id is not None and album.catalog_provider in (
        None,
        "apple_music",
    ):
        return ("catalog", album.catalog_id)
    return ("names", ln_names.name_key(album.artist), ln_names.name_key(album.album))


class _KeyJsonRequired(TypedDict):
    key: str


class KeyJson(_KeyJsonRequired, total=False):
    """One album on the wall, by its key and optional non-music media type."""

    media_type: str


class _LastJsonRequired(TypedDict):
    title: str
    artist: str
    ago_seconds: int


class LastJson(_LastJsonRequired, total=False):
    """The newest listen: its title, artist, whole seconds since heard, and optional media type."""

    media_type: str


class _TrackJsonRequired(TypedDict):
    title: str
    artist: str
    album: str | None
    ago_seconds: int
    cover_key: str | None


class TrackJson(_TrackJsonRequired, total=False):
    """One chronological recent listen with live age, optional cover key, and optional media type."""

    media_type: str


class _AlbumsJson(TypedDict):
    albums: list[KeyJson]


class RecentJson(_AlbumsJson, total=False):
    """The `/recent` body; `last` and `tracks` are absent when the store holds none."""

    last: LastJson
    tracks: list[TrackJson]


def key_json(key: str, media_type: str) -> KeyJson:
    """One album entry as `/recent` carries it; `media_type` is omitted for music."""
    entry: KeyJson = {"key": key}
    if media_type != "music":
        entry["media_type"] = media_type
    return entry


def last_json(album: RecentAlbum, now: float) -> LastJson:
    """The newest listen as `/recent` carries it; a time ahead of `now` is zero seconds."""
    entry: LastJson = {
        "title": album.last_title,
        "artist": album.artist,
        "ago_seconds": max(0, int(now) - album.last_listened_at),
    }
    if album.media_type != "music":
        entry["media_type"] = album.media_type
    return entry


def track_json(track: RecentTrack, cover_key: str | None, now: float) -> TrackJson:
    """One recent track as `/recent` carries it; a time ahead of `now` is zero seconds."""
    entry: TrackJson = {
        "title": track.title,
        "artist": track.artist,
        "album": track.album,
        "ago_seconds": max(0, int(now - track.listened_at)),
        "cover_key": cover_key,
    }
    if track.media_type != "music":
        entry["media_type"] = track.media_type
    return entry


def _track_album(track: RecentTrack) -> RecentAlbum | None:
    """A `RecentAlbum` for `track`'s cover lookup, or None when it has no cover identity."""
    has_apple_catalog = track.catalog_id is not None and track.catalog_provider in (
        None,
        "apple_music",
    )
    if track.album is None and track.file_path is None and not has_apple_catalog:
        return None
    return RecentAlbum(
        artist=track.artist,
        album=track.album or "",
        catalog_id=track.catalog_id,
        file_path=track.file_path,
        last_listened_at=track.listened_at,
        last_title=track.title,
        catalog_provider=track.catalog_provider,
        media_type=track.media_type,
    )


@dataclass(frozen=True)
class _HeldTrack:
    """One recent track paired with its minted `/cover/<key>`, if any."""

    track: RecentTrack
    cover_key: str | None


@dataclass(frozen=True)
class _Listed:
    """One read's albums and tracks as `/recent` lists them, and when it was read."""

    read_at: float
    albums: tuple[tuple[str, str], ...]
    newest: RecentAlbum | None
    tracks: tuple[_HeldTrack, ...] = ()


@dataclass(frozen=True)
class _Held:
    """One listed album under its key, as last read."""

    key: str
    album: RecentAlbum


class RecentTable:
    """The listed albums by key, bounded at `RECENT_MAX`, least recently listed dropped."""

    def __init__(
        self,
        *,
        read: Reader,
        roots: Sequence[Path],
        ln_paths: Paths,
        clock: Callable[[], float],
        mint: Callable[[], str] = rl_tracks.mint_key,
        on_problem: Callable[[str], None] = lambda _cls: None,
        read_tracks: TrackReader | None = None,
    ) -> None:
        """An empty table reading through `read`, confining files to `roots`."""
        self.read = read
        self.read_tracks = (
            store_track_reader(ln_paths) if read_tracks is None else read_tracks
        )
        self.roots = tuple(roots)
        self.ln_paths = ln_paths
        self.clock = clock
        self.mint = mint
        self.on_problem = on_problem
        # Server threads refresh and look up at once; the store and files are read
        # outside the lock.
        self._lock = threading.Lock()
        self._by_identity: OrderedDict[tuple[str, ...], _Held] = OrderedDict()
        self._identity_by_key: dict[str, tuple[str, ...]] = {}
        # One request reads the store at a time; the rest wait and share its answer.
        self._answer_lock = threading.Lock()
        self._listed: _Listed | None = None
        # The peers with a cover read in flight, each by `rl_net.peer_key`.
        self._cover_turns = threading.Condition()
        self._reading: set[str] = set()

    def _read_albums(self) -> Sequence[RecentAlbum]:
        """The newest albums, at most `RECENT_MAX`; none when the store refuses."""
        try:
            return tuple(self.read(RECENT_MAX))[:RECENT_MAX]
        except STORE_ERRORS as error:
            self.on_problem(type(error).__name__)
            return ()

    def _read_tracks(self) -> Sequence[RecentTrack]:
        """The newest tracks, at most `RECENT_TRACKS_MAX`; none when the store refuses."""
        try:
            return tuple(self.read_tracks(RECENT_TRACKS_MAX))[:RECENT_TRACKS_MAX]
        except STORE_ERRORS as error:
            self.on_problem(type(error).__name__)
            return ()

    def _cover_key_for(self, track: RecentTrack) -> str | None:
        """Reuse or mint a `/cover/<key>` for `track`; the lock is held."""
        proxy = _track_album(track)
        if proxy is None:
            return None
        identity = album_identity(proxy)
        held = self._by_identity.get(identity)
        if held is not None:
            self._by_identity.move_to_end(identity)
            return held.key
        return self._hold(proxy)

    def _fresh_key(self) -> str:
        """A minted key no held album uses; the lock is held."""
        key = self.mint()
        while key in self._identity_by_key:
            key = self.mint()
        return key

    def _hold(self, album: RecentAlbum) -> str:
        """Hold `album` as the most recently listed, under its key; the lock is held."""
        identity = album_identity(album)
        held = self._by_identity.get(identity)
        key = self._fresh_key() if held is None else held.key
        self._by_identity[identity] = _Held(key, album)
        self._by_identity.move_to_end(identity)
        self._identity_by_key[key] = identity
        return key

    def _evict_past_bound(self, bound: int = RECENT_MAX) -> None:
        """Drop the least recently listed entries past `bound`; the lock is held."""
        while len(self._by_identity) > bound:
            _, oldest = self._by_identity.popitem(last=False)
            del self._identity_by_key[oldest.key]

    def _list(self, now: float) -> _Listed:
        """Read the store and hold each album's and track's cover key, as read at `now`."""
        albums = self._read_albums()
        tracks = self._read_tracks()
        with self._lock:
            # Oldest first, so the newest ends most recently listed and stays longest, and
            # holds the key when two listed albums share an identity (a catalog ID).
            held = [
                (self._hold(album), album.media_type) for album in reversed(albums)
            ][::-1]
            album_keys = {key for key, _ in held}
            held_tracks = tuple(
                _HeldTrack(track, self._cover_key_for(track))
                for track in reversed(tracks)
            )[::-1]
            extra = len(
                {
                    entry.cover_key
                    for entry in held_tracks
                    if entry.cover_key is not None and entry.cover_key not in album_keys
                }
            )
            self._evict_past_bound(RECENT_MAX + extra)
        # Each key once, where it is newest: a shared identity lists one album.
        seen: dict[str, str] = {}
        for key, media_type in held:
            seen.setdefault(key, media_type)
        return _Listed(
            now, tuple(seen.items()), albums[0] if albums else None, held_tracks
        )

    def _body(self, listed: _Listed) -> RecentJson:
        """The `/recent` body for `listed`, ages counted live at `self.clock()`."""
        now = self.clock()
        body: RecentJson = {
            "albums": [key_json(key, media_type) for key, media_type in listed.albums]
        }
        if listed.newest is not None:
            body["last"] = last_json(listed.newest, now)
        if listed.tracks:
            body["tracks"] = [
                track_json(entry.track, entry.cover_key, now) for entry in listed.tracks
            ]
        return body

    def refresh(self) -> RecentJson:
        """Read the store now and answer the `/recent` body, holding each album's key."""
        return self._body(self._list(self.clock()))

    def answer(self) -> RecentJson:
        """The `/recent` body, read at most once per `RECENT_TTL_S` however many ask.

        A clock set back past the last read reads again. The keys a shared answer lists
        stay held, since only a read drops a key.
        """
        with self._answer_lock:
            now = self.clock()
            listed = self._listed
            if listed is None or not 0 <= now - listed.read_at < RECENT_TTL_S:
                listed = self._listed = self._list(now)
        return self._body(listed)

    def get(self, key: str) -> RecentAlbum | None:
        """The album held under `key`, as last read; None when not held."""
        with self._lock:
            identity = self._identity_by_key.get(key)
            return None if identity is None else self._by_identity[identity].album

    def _may_read(self, peer: str) -> bool:
        """True when `peer` may start a cover read now; the turns' lock is held."""
        if peer in self._reading:
            return False
        if peer == rl_net.LOOPBACK_KEY:
            return True
        return len(self._reading - {rl_net.LOOPBACK_KEY}) < COVER_READS_MAX

    def _take_turn(self, peer: str) -> None:
        """Wait at most `COVER_WAIT_S` for `peer`'s turn to read, else `CoversBusy`."""
        with self._cover_turns:
            free = self._cover_turns.wait_for(
                lambda: self._may_read(peer), timeout=COVER_WAIT_S
            )
            if not free:
                raise CoversBusy
            self._reading.add(peer)

    def _end_turn(self, peer: str) -> None:
        """End `peer`'s read and wake every waiting read to look again."""
        with self._cover_turns:
            self._reading.discard(peer)
            self._cover_turns.notify_all()

    def cover(self, key: str, *, peer: str) -> Art | None:
        """The art of the album held under `key`, for `peer`; None when unknown or none.

        The read waits for its turn: `peer`'s earlier read to end, and for a home-network
        peer one of `COVER_READS_MAX` slots. With none through `COVER_WAIT_S` it raises
        `CoversBusy` and reads nothing.
        """
        album = self.get(key)
        if album is None:
            return None
        turn = rl_net.peer_key(peer)
        self._take_turn(turn)
        try:
            return self._read_cover(album)
        finally:
            self._end_turn(turn)

    def _read_cover(self, album: RecentAlbum) -> Art | None:
        """The art of `album`, read now in `rl_art.art_for`'s order; a slot is held."""
        audio = None
        if album.file_path is not None:
            audio = rl_roots.resolve_inside(album.file_path, self.roots)
        tags = None
        if audio is not None:
            tags = rl_tags.read_tags(audio)
            for problem in tags.problems:
                self.on_problem(problem)
        try:
            return rl_art.art_for(
                audio,
                tags,
                ln_paths=self.ln_paths,
                catalog_id=album.catalog_id,
                catalog_provider=album.catalog_provider,
                artist=album.artist,
                album=album.album,
            )
        except rl_tracks.LINERNOTES_ERRORS as error:
            self.on_problem(type(error).__name__)
            return None
