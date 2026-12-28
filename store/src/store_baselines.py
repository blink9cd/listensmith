"""On-demand baseline reconciliation: Finder-synced iPhone plays computed from baselines.

Reconciled plays are never inserted into `submissions` or `listens`. Instead,
`reconcile` reads consecutive play-count baselines from the `baselines` truth table,
matches tracks across each window `(t_i, t_{i+1}]` using the identity cascade
(`ls_persistent_id`, then normalized `ls_file_path`, then case-folded
`(artist_name, track_name, release_name)`), and subtracts Music.app-coupled Mac plays
while respecting active corrections and `ls_music_played_count` increments.

Entry point assumptions: imported only. The caller owns the read-only or read-write
connection; this module never writes to the database and never logs track values.
"""

from __future__ import annotations

import itertools
import json
import posixpath
import sqlite3
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, cast

import store_correct
import store_count
import store_db

IPHONE_SYNC_SOURCE: Final = "iphone_sync"
DEFAULT_COUPLED_CLIENTS: Final[frozenset[str]] = frozenset({"scrobbler"})
#: Music.app increments its own play count on near-completion (~90% heard).
MUSIC_COMPLETION_SHARE: Final = 0.9
#: Half-width in seconds around a Mac play's end time that clobbers `last_played_at`.
CLOBBER_WINDOW_S: Final = 15.0

_BASELINES_QUERY: Final = (
    "SELECT body, captured_at FROM baselines ORDER BY captured_at ASC, id ASC"
)
_PIECES_QUERY: Final = """
SELECT submission_client, play_id, listened_at, heard_ms, length_ms, submission_id,
    payload_index
FROM listens ORDER BY submission_client, play_id, piece
"""

_PieceRow = tuple[str, str, int, int | None, int | None, int, int]
_NameKey = tuple[str, str, str]


@dataclass(frozen=True)
class ReconciledPlay:
    """One Finder-synced iPhone play reconciled from consecutive baselines."""

    source: str
    artist: str
    track: str
    album: str | None
    duration_seconds: int
    file_path: str | None
    persistent_id: str | None
    recording_mbid: str | None
    timed: bool
    listened_at: int | None
    window_start: int
    window_end: int


@dataclass(frozen=True)
class _BaselineTrack:
    """One track entry parsed from a stored baseline document."""

    artist_name: str
    track_name: str
    release_name: str | None
    duration_seconds: int
    play_count: int
    last_played_at: int | None
    file_path: str | None
    persistent_id: str | None
    recording_mbid: str | None
    norm_path: str | None
    norm_names: _NameKey


@dataclass(frozen=True)
class _Baseline:
    """One stored baseline: its capture time and parsed tracks."""

    captured_at: int
    tracks: tuple[_BaselineTrack, ...]


@dataclass(frozen=True)
class _CoupledPlay:
    """One non-ignored coupled-client play with summed heard time and match keys."""

    submission_client: str
    play_id: str
    listened_at: int
    heard_ms: int | None
    length_ms: int | None
    persistent_id: str | None
    norm_path: str | None
    norm_names: _NameKey
    music_played_count: int | None
    end_time: float


@dataclass(frozen=True)
class _TrackIndex:
    """Cascade lookup tables mapping track keys to their index in a baseline."""

    by_pid: dict[str, int]
    by_path: dict[str, int]
    by_names: dict[_NameKey, int]


def _normalize_path(path: str | None) -> str | None:
    """Normalize a file path for identity matching (NFC, POSIX slashes, normpath, casefold)."""
    if path is None:
        return None
    cleaned = unicodedata.normalize("NFC", path.replace("\\", "/"))
    return posixpath.normpath(cleaned).casefold()


def _normalize_names(artist: str, track: str, album: str | None) -> _NameKey:
    """Normalize `(artist, track, album)` for fallback identity matching."""

    def _fold(text: str) -> str:
        return unicodedata.normalize("NFC", text).strip().casefold()

    return (_fold(artist), _fold(track), _fold(album or ""))


def _opt_str(mapping: Mapping[str, object], key: str) -> str | None:
    """Return `mapping[key]` when it is a string, else None."""
    value = mapping.get(key)
    return value if isinstance(value, str) else None


def _opt_int(mapping: Mapping[str, object], key: str) -> int | None:
    """Return `mapping[key]` when it is a real int (not bool), else None."""
    value = mapping.get(key)
    return value if type(value) is int else None


def _parse_track(raw: Mapping[str, object]) -> _BaselineTrack:
    """Parse one baseline track object into its reconciled representation."""
    artist = str(raw["artist_name"])
    track = str(raw["track_name"])
    album = _opt_str(raw, "release_name")
    duration_ms = _opt_int(raw, "duration_ms")
    duration_seconds = (
        0 if duration_ms is None else round(duration_ms / store_db.MS_PER_SECOND)
    )
    file_path = _opt_str(raw, "ls_file_path")
    persistent_id = _opt_str(raw, "ls_persistent_id")
    return _BaselineTrack(
        artist_name=artist,
        track_name=track,
        release_name=album,
        duration_seconds=duration_seconds,
        play_count=store_db.as_int(raw["play_count"]),
        last_played_at=_opt_int(raw, "last_played_at"),
        file_path=file_path,
        persistent_id=persistent_id,
        recording_mbid=_opt_str(raw, "recording_mbid"),
        norm_path=_normalize_path(file_path),
        norm_names=_normalize_names(artist, track, album),
    )


def _load_baselines(conn: sqlite3.Connection) -> list[_Baseline]:
    """Load all stored baselines ordered by `(captured_at ASC, id ASC)`."""
    rows = conn.execute(_BASELINES_QUERY).fetchall()
    loaded: list[_Baseline] = []
    for body, captured_at in rows:
        doc = store_db.as_object(json.loads(bytes(body).decode("utf-8")))
        raw_tracks = cast(list[dict[str, object]], doc["tracks"])
        tracks = tuple(_parse_track(item) for item in raw_tracks)
        loaded.append(_Baseline(captured_at=int(captured_at), tracks=tracks))
    return loaded


def _load_coupled_plays(
    conn: sqlite3.Connection, coupled_clients: frozenset[str]
) -> list[_CoupledPlay]:
    """Load non-ignored plays from `coupled_clients`, grouped by `(client, play_id)`."""
    if not coupled_clients:
        return []
    active = store_correct.active_corrections(conn)
    reader = store_count.PieceReader(conn)
    rows = cast(list[_PieceRow], conn.execute(_PIECES_QUERY).fetchall())
    plays: list[_CoupledPlay] = []
    for key, group in itertools.groupby(rows, key=lambda row: (row[0], row[1])):
        client, play_id = key
        if client not in coupled_clients:
            continue
        correction = active.get(key)
        if correction is not None and correction.kind == store_correct.IGNORE:
            continue
        held = list(group)
        _, _, listened_at, _, length_ms, submission_id, payload_index = held[0]
        heard_parts = [row[3] for row in held if row[3] is not None]
        heard_ms: int | None = sum(heard_parts) if heard_parts else None
        first = reader.listen(submission_id, payload_index)
        track: Mapping[str, object] = store_db.as_object(first["track_metadata"])
        if correction is not None and correction.amend is not None:
            track = store_correct.apply_amend(track, correction.amend)
        artist = str(track["artist_name"])
        title = str(track["track_name"])
        album = _opt_str(track, "release_name")
        info = store_db.as_object(track.get("additional_info", {}))
        plays.append(
            _CoupledPlay(
                submission_client=client,
                play_id=play_id,
                listened_at=int(listened_at),
                heard_ms=heard_ms,
                length_ms=length_ms,
                persistent_id=_opt_str(info, "ls_persistent_id"),
                norm_path=_normalize_path(_opt_str(info, "ls_file_path")),
                norm_names=_normalize_names(artist, title, album),
                music_played_count=_opt_int(info, "ls_music_played_count"),
                end_time=int(listened_at) + (heard_ms or 0) / store_db.MS_PER_SECOND,
            )
        )
    return sorted(plays, key=lambda p: (p.listened_at, p.submission_client, p.play_id))


def _index_tracks(tracks: Sequence[_BaselineTrack]) -> _TrackIndex:
    """Build cascade lookup maps for `tracks`."""
    by_pid: dict[str, int] = {}
    by_path: dict[str, int] = {}
    by_names: dict[_NameKey, int] = {}
    for idx, track in enumerate(tracks):
        if track.persistent_id is not None:
            by_pid.setdefault(track.persistent_id, idx)
        if track.norm_path is not None:
            by_path.setdefault(track.norm_path, idx)
        by_names.setdefault(track.norm_names, idx)
    return _TrackIndex(by_pid=by_pid, by_path=by_path, by_names=by_names)


def _match_index(
    persistent_id: str | None,
    norm_path: str | None,
    norm_names: _NameKey,
    index: _TrackIndex,
) -> int | None:
    """Resolve a track index via the identity cascade: persistent ID -> path -> names."""
    if persistent_id is not None and persistent_id in index.by_pid:
        return index.by_pid[persistent_id]
    if norm_path is not None and norm_path in index.by_path:
        return index.by_path[norm_path]
    return index.by_names.get(norm_names)


def _count_mac_increments(plays: Sequence[_CoupledPlay]) -> int:
    """Count how many coupled-client plays incremented Music.app's play count."""
    increments = 0
    for idx, play in enumerate(plays):
        completed = (
            play.heard_ms >= MUSIC_COMPLETION_SHARE * play.length_ms
            if play.heard_ms is not None
            and play.length_ms is not None
            and play.length_ms > 0
            else store_count.is_counted(play.heard_ms, None)
        )
        f4_jumped = False
        if idx + 1 < len(plays):
            nxt = plays[idx + 1]
            if (
                play.music_played_count is not None
                and nxt.music_played_count is not None
                and nxt.music_played_count > play.music_played_count
            ):
                f4_jumped = True
        if completed or f4_jumped:
            increments += 1
    return increments


def _emit_plays(
    track: _BaselineTrack,
    *,
    count: int,
    can_time: bool,
    window_start: int,
    window_end: int,
) -> list[ReconciledPlay]:
    """Build `count` reconciled plays (at most one timed when `can_time` is True)."""
    emitted: list[ReconciledPlay] = []
    for idx in range(count):
        is_timed = can_time and idx == 0
        emitted.append(
            ReconciledPlay(
                source=IPHONE_SYNC_SOURCE,
                artist=track.artist_name,
                track=track.track_name,
                album=track.release_name,
                duration_seconds=track.duration_seconds,
                file_path=track.file_path,
                persistent_id=track.persistent_id,
                recording_mbid=track.recording_mbid,
                timed=is_timed,
                listened_at=track.last_played_at if is_timed else None,
                window_start=window_start,
                window_end=window_end,
            )
        )
    return emitted


def _reconcile_pair(
    prev: _Baseline,
    curr: _Baseline,
    coupled_plays: Sequence[_CoupledPlay],
) -> list[ReconciledPlay]:
    """Reconcile one consecutive baseline pair `(prev, curr)`."""
    t0, t1 = prev.captured_at, curr.captured_at
    if t1 <= t0:
        return []
    prev_index = _index_tracks(prev.tracks)
    curr_index = _index_tracks(curr.tracks)
    mac_by_track: dict[int, list[_CoupledPlay]] = {}
    for play in coupled_plays:
        if not (t0 < play.listened_at <= t1):
            continue
        matched = _match_index(
            play.persistent_id, play.norm_path, play.norm_names, curr_index
        )
        if matched is not None:
            mac_by_track.setdefault(matched, []).append(play)

    emitted: list[ReconciledPlay] = []
    for idx, track in enumerate(curr.tracks):
        prev_idx = _match_index(
            track.persistent_id, track.norm_path, track.norm_names, prev_index
        )
        if prev_idx is not None:
            delta_total = max(0, track.play_count - prev.tracks[prev_idx].play_count)
        elif (
            track.play_count > 0
            and track.last_played_at is not None
            and t0 < track.last_played_at <= t1
        ):
            delta_total = track.play_count
        else:
            delta_total = 0
        if delta_total == 0:
            continue
        track_mac_plays = mac_by_track.get(idx, ())
        iphone_delta = max(0, delta_total - _count_mac_increments(track_mac_plays))
        if iphone_delta == 0:
            continue
        last_played = track.last_played_at
        clobbered = last_played is not None and any(
            abs(last_played - p.end_time) <= CLOBBER_WINDOW_S for p in track_mac_plays
        )
        can_time = last_played is not None and t0 < last_played <= t1 and not clobbered
        emitted.extend(
            _emit_plays(
                track,
                count=iphone_delta,
                can_time=can_time,
                window_start=t0,
                window_end=t1,
            )
        )
    return emitted


def reconcile(
    conn: sqlite3.Connection,
    *,
    coupled_clients: frozenset[str] = DEFAULT_COUPLED_CLIENTS,
) -> tuple[ReconciledPlay, ...]:
    """Reconcile Finder-synced iPhone plays across all stored baselines on demand."""
    baselines = _load_baselines(conn)
    if len(baselines) < 2:
        return ()
    coupled_plays = _load_coupled_plays(conn, coupled_clients)
    reconciled: list[ReconciledPlay] = []
    for prev, curr in itertools.pairwise(baselines):
        reconciled.extend(_reconcile_pair(prev, curr, coupled_plays))
    return tuple(reconciled)
