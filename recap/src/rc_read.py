"""Read-only listen loader for `listensmith recap`.

Opens `listens.sqlite3` via `store_db.open_readonly`, enforces `SCHEMA_VERSION`, applies
active `store_correct` ignores and amends, and returns `Listen` records in ascending
`listened_at` order.

Entry point assumptions: imported only, with `src/` on `sys.path` via `rc_libs`.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import rc_libs  # noqa: F401 - puts store and linernotes modules on sys.path
import store_baselines
import store_correct
from store_db import SCHEMA_VERSION, StoreError, open_readonly, payload_of

STORE_TIMEOUT_S: Final = 5.0
_ACTIVE_CORRECTIONS: Final = (
    "SELECT id, submission_client, play_id, kind, amend, made_at, undone_at "
    "FROM corrections WHERE undone_at IS NULL"
)
_ALL_LISTENS: Final = (
    "SELECT submission_id, payload_index, submission_client, play_id, listened_at, "
    "artist_name, track_name, release_name, device, device_type FROM listens "
    "ORDER BY listened_at ASC, id ASC"
)


@dataclass(frozen=True)
class Listen:
    """One counted listen after applying active corrections."""

    listened_at: int | None
    artist: str
    track: str
    album: str | None
    duration_seconds: int
    file_path: str | None
    catalog_id: str | None
    recording_mbid: str | None
    catalog_provider: str | None = None
    source: str = "scrobbler"
    timed: bool = True
    window_start: int | None = None
    window_end: int | None = None
    device: str | None = None
    device_type: str | None = None

    @property
    def effective_ts(self) -> int:
        """Timestamp used for ordering and period bucketing."""
        if self.timed and self.listened_at is not None:
            return self.listened_at
        if self.window_end is not None:
            return self.window_end
        return 0


def _text(value: object) -> str | None:
    """`value` when it is a non-empty string, else None."""
    return value if isinstance(value, str) and value else None


def _nonneg_int(value: object) -> int:
    """`value` as a non-negative integer, else 0."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return max(0, int(value))


def _ms_to_seconds(value: object) -> int:
    """`value` in milliseconds rounded to non-negative seconds, else 0."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return max(0, round(value / 1000))


def _duration_seconds(info: Mapping[str, object]) -> int:
    """Duration in seconds from played duration, falling back to track duration."""
    for sec_key, ms_key in (
        ("duration_played", "duration_played_ms"),
        ("duration", "duration_ms"),
    ):
        seconds = info.get(sec_key)
        if seconds is not None:
            return _nonneg_int(seconds)
        ms = info.get(ms_key)
        if ms is not None:
            return _ms_to_seconds(ms)
    return 0


def _sound_correction(
    row: tuple[str, str, str, str, str | None, int, int | None],
) -> store_correct.Correction | None:
    """Parse one active correction row, returning None when its amend JSON is damaged."""
    try:
        correction = store_correct.correction_of(row)
        if correction.amend is not None:
            store_correct.apply_amend({}, correction.amend)
    except (ValueError, AttributeError, TypeError):
        return None
    return correction


def _active_corrections(
    conn: sqlite3.Connection,
) -> dict[tuple[str, str], store_correct.Correction]:
    """Active sound corrections keyed by `(submission_client, play_id)`."""
    active: dict[tuple[str, str], store_correct.Correction] = {}
    for row in conn.execute(_ACTIVE_CORRECTIONS):
        correction = _sound_correction(tuple(row))
        if correction is not None:
            active[(correction.submission_client, correction.play_id)] = correction
    return active


def _submission_bodies(conn: sqlite3.Connection) -> dict[int, list[dict[str, object]]]:
    """Decode each submission payload once so per-listen metadata reads stay O(1)."""
    decoded: dict[int, list[dict[str, object]]] = {}
    for sub_id, body in conn.execute("SELECT id, body FROM submissions"):
        try:
            decoded[int(sub_id)] = payload_of(body)
        except (AttributeError, ValueError, KeyError, TypeError):
            continue
    return decoded


def _extra_info(
    bodies: Mapping[int, list[dict[str, object]]],
    sub_id: int,
    index: int,
    amend: Mapping[str, object] | None,
) -> Mapping[str, object]:
    """Read `additional_info` for one listen, applying `amend` when present."""
    payload = bodies.get(sub_id)
    if payload is None or not (0 <= index < len(payload)):
        return {}
    metadata = payload[index].get("track_metadata")
    if not isinstance(metadata, dict):
        return {}
    if "additional_info" in metadata and not isinstance(
        metadata["additional_info"], dict
    ):
        return {}
    merged = metadata if amend is None else store_correct.apply_amend(metadata, amend)
    info = merged.get("additional_info")
    return info if isinstance(info, dict) else {}


def read_listens(
    store_db_path: Path, *, timeout_s: float = STORE_TIMEOUT_S
) -> tuple[Listen, ...]:
    """Read all counted listens from `store_db_path` in ascending `listened_at` order."""
    conn = open_readonly(store_db_path, timeout=timeout_s)
    if conn is None:
        raise StoreError(f"store database not found: {store_db_path}")
    try:
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if version != SCHEMA_VERSION:
            raise StoreError(
                f"store schema {version} is not the one listensmith reads ({SCHEMA_VERSION})"
            )
        active = _active_corrections(conn)
        bodies = _submission_bodies(conn)
        out: list[Listen] = []
        for row in conn.execute(_ALL_LISTENS):
            correction = active.get((row["submission_client"], row["play_id"]))
            if correction is not None and correction.kind == store_correct.IGNORE:
                continue
            amend = None if correction is None else correction.amend
            names: dict[str, object] = {
                "artist_name": row["artist_name"],
                "track_name": row["track_name"],
                "release_name": row["release_name"],
            }
            track = names if amend is None else store_correct.apply_amend(names, amend)
            artist = _text(track.get("artist_name"))
            title = _text(track.get("track_name"))
            if artist is None or title is None:
                continue
            info = _extra_info(
                bodies, int(row["submission_id"]), int(row["payload_index"]), amend
            )
            out.append(
                Listen(
                    listened_at=int(row["listened_at"]),
                    artist=artist,
                    track=title,
                    album=_text(track.get("release_name")),
                    duration_seconds=_duration_seconds(info),
                    file_path=_text(info.get("ls_file_path")),
                    catalog_id=_text(info.get("ls_catalog_id")),
                    recording_mbid=_text(info.get("recording_mbid")),
                    catalog_provider=_text(info.get("ls_catalog_provider")),
                    source=str(row["submission_client"]),
                    timed=True,
                    device=_text(row["device"]),
                    device_type=_text(row["device_type"]),
                )
            )
        for play in store_baselines.reconcile(conn):
            out.append(
                Listen(
                    listened_at=play.listened_at,
                    artist=play.artist,
                    track=play.track,
                    album=play.album,
                    duration_seconds=play.duration_seconds,
                    file_path=play.file_path,
                    catalog_id=None,
                    recording_mbid=play.recording_mbid,
                    source=play.source,
                    timed=play.timed,
                    window_start=play.window_start,
                    window_end=play.window_end,
                    device=None,
                    device_type="phone",
                )
            )
        out.sort(key=lambda item: (item.effective_ts, not item.timed, item.source))
        return tuple(out)
    finally:
        conn.close()
