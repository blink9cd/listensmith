"""Read-only play loader and text normalization for `listensmith insights`.

Opens `listens.sqlite3` read-only via `store_db.open_readonly`, enforces `SCHEMA_VERSION`,
and wraps `store_count.plays` into typed `PlayRecord` items carrying both counted plays
and uncounted partial/skipped plays (needed for skip-rate analytics and cleanup).

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

import contextlib
import sqlite3
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import ins_libs  # noqa: F401 - bootstraps store, contract, and shared utilities
import store_count
import store_db

STORE_TIMEOUT_S: Final = 5.0


@dataclass(frozen=True)
class PlayRecord:
    """One play from the store after active corrections, counted or skipped."""

    submission_client: str
    play_id: str
    listened_at: int
    artist: str
    track: str
    album: str | None
    heard_ms: int | None
    length_ms: int | None
    counted: bool


def norm_text(text: str) -> str:
    """NFKC-normalize, case-fold, and collapse internal whitespace for comparisons."""
    return " ".join(unicodedata.normalize("NFKC", text).strip().casefold().split())


def _opt_str(value: object) -> str | None:
    """Return a non-empty string value, else None."""
    return value if isinstance(value, str) and value.strip() else None


def _to_record(play: store_count.Play) -> PlayRecord:
    """Convert one `store_count.Play` into a typed `PlayRecord`."""
    artist = _opt_str(play.track.get("artist_name")) or ""
    track = _opt_str(play.track.get("track_name")) or ""
    album = _opt_str(play.track.get("release_name"))
    return PlayRecord(
        submission_client=play.submission_client,
        play_id=play.play_id,
        listened_at=play.listened_at,
        artist=artist,
        track=track,
        album=album,
        heard_ms=play.heard_ms,
        length_ms=play.length_ms,
        counted=play.counted,
    )


def load_plays_from_conn(conn: sqlite3.Connection) -> tuple[PlayRecord, ...]:
    """Read all non-ignored plays from an open `conn`, sorted by `listened_at`."""
    return tuple(_to_record(play) for play in store_count.plays(conn))


def load_plays(db_path: Path) -> tuple[PlayRecord, ...]:
    """Open `db_path` read-only, check `SCHEMA_VERSION`, and return all non-ignored plays."""
    conn = store_db.open_readonly(db_path, timeout=STORE_TIMEOUT_S)
    if conn is None:
        raise store_db.StoreError(f"store database not found: {db_path}")
    with contextlib.closing(conn):
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if version != store_db.SCHEMA_VERSION:
            raise store_db.StoreError(
                f"store schema {version} does not match expected {store_db.SCHEMA_VERSION}"
            )
        return load_plays_from_conn(conn)
