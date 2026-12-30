"""Chronological recent tracks from the store, read-only, with corrections applied.

`recent_tracks` walks the store's `listens` table newest-first, collapses multi-piece plays
sharing `(submission_client, play_id)` into one entry (keeping the newest `listened_at`),
applies active corrections (`ignore` drops the play; `amend` overlays its display fields and
additional metadata), and returns up to `limit` `RecentTrack` entries. A missing database or
a store of another schema version returns `[]` without raising.

Entry point assumptions: imported only; `store_db_path` is the store's `listens.sqlite3`.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import ln_libs  # noqa: F401 - puts the store's modules on sys.path
import ln_store_read
import store_correct
from store_db import SCHEMA_VERSION, open_readonly

Track = Mapping[str, object]

#: Default number of recent tracks returned by `recent_tracks`.
DEFAULT_LIMIT: Final = 12
#: Default SQLite lock wait in seconds for read-only store access.
DEFAULT_TIMEOUT_S: Final = 2.0

_NEWEST_FIRST: Final = (
    "SELECT submission_id, payload_index, submission_client, play_id, listened_at, "
    "artist_name, track_name, release_name, media_type FROM listens "
    "ORDER BY listened_at DESC, id DESC"
)


@dataclass(frozen=True)
class RecentTrack:
    """One chronological listen from the store, newest first."""

    title: str
    artist: str
    album: str | None
    listened_at: int
    catalog_id: str | None = None
    file_path: str | None = None
    catalog_provider: str | None = None
    media_type: str = "music"


def _open_store(store_db_path: Path, timeout_s: float) -> sqlite3.Connection | None:
    """Open `store_db_path` read-only if present and matching `SCHEMA_VERSION`."""
    conn = open_readonly(store_db_path, timeout=timeout_s)
    if conn is None:
        return None
    try:
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    except BaseException:
        conn.close()
        raise
    if version != SCHEMA_VERSION:
        conn.close()
        return None
    return conn


def _stored_info(
    conn: sqlite3.Connection,
    submission_id: int,
    index: int,
    amend: Track | None,
) -> Track:
    """The `additional_info` of one stored listen, read through `amend`, or `{}`."""
    stored = ln_store_read._stored_metadata(conn, submission_id, index)
    if stored is None:
        return {}
    raw = ln_store_read._corrected(stored, amend).get("additional_info")
    return raw if isinstance(raw, dict) else {}


def _collect_recent_tracks(conn: sqlite3.Connection, limit: int) -> list[RecentTrack]:
    """Walk `listens` newest-first, collapsing multi-piece plays and applying corrections."""
    active = store_correct.active_corrections(conn)
    seen_plays: set[tuple[str, str]] = set()
    tracks: list[RecentTrack] = []
    for row in conn.execute(_NEWEST_FIRST):
        play_key = (str(row["submission_client"]), str(row["play_id"]))
        if play_key in seen_plays:
            continue
        seen_plays.add(play_key)
        correction = active.get(play_key)
        if correction is not None and correction.kind == store_correct.IGNORE:
            continue
        amend = None if correction is None else correction.amend
        names: dict[str, object] = {
            "artist_name": row["artist_name"],
            "track_name": row["track_name"],
            "release_name": row["release_name"],
        }
        track = ln_store_read._corrected(names, amend)
        artist = ln_store_read._text(track.get("artist_name"))
        title = ln_store_read._text(track.get("track_name"))
        if artist is None or title is None:
            continue
        info = _stored_info(
            conn, int(row["submission_id"]), int(row["payload_index"]), amend
        )
        tracks.append(
            RecentTrack(
                title=title,
                artist=artist,
                album=ln_store_read._text(track.get("release_name")),
                listened_at=int(row["listened_at"]),
                catalog_id=ln_store_read._text(info.get("ls_catalog_id")),
                file_path=ln_store_read._text(info.get("ls_file_path")),
                catalog_provider=ln_store_read._text(info.get("ls_catalog_provider")),
                media_type=(
                    ln_store_read._text(info.get("ls_media_type"))
                    or ln_store_read._text(row["media_type"])
                    or "music"
                ),
            )
        )
        if len(tracks) >= limit:
            break
    return tracks


def recent_tracks(
    store_db_path: Path,
    *,
    limit: int = DEFAULT_LIMIT,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> list[RecentTrack]:
    """Return up to `limit` newest distinct plays from `store_db_path`, newest first."""
    if limit <= 0:
        return []
    conn = _open_store(store_db_path, timeout_s)
    if conn is None:
        return []
    try:
        return _collect_recent_tracks(conn, limit)
    finally:
        conn.close()
