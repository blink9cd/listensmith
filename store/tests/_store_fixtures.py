"""The fixtures every store suite is built on: a temporary store and invented listens.

Importing this module puts the store's `src/` on `sys.path` and, through `store_libs`,
the shared libraries and the contract, so a suite imports this first. Every value it
builds is invented: the artist, the track, the client and each play ID. Play IDs are
fixed lowercase UUIDs, never `uuid4()`, so a failure reproduces exactly.

Entry point assumptions: imported only. `temp_store` opens a store in a fresh
`TemporaryDirectory`, never under the real `~/.config` or `~/.local/share`.
"""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import store_libs  # noqa: E402, F401 - puts the contract and shared libraries on sys.path
import contract  # noqa: E402 - on sys.path once store_libs is imported
import store_db  # noqa: E402 - on sys.path above

#: One registry per process: loading it reads and checks every schema file.
REGISTRY = contract.load_registry()

#: The fixed clock every suite stamps a submission with.
NOW = 1793100000

#: Fixed, invented play IDs (lowercase, so the contract's pattern accepts them).
PLAY_A = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
PLAY_B = "1b2c3d4e-5f60-4b7c-9d8e-0f1a2b3c4d5e"
PLAY_C = "2c3d4e5f-6071-4c8d-ae9f-1a2b3c4d5e6f"


def temp_store(test: unittest.TestCase) -> sqlite3.Connection:
    """Open a fresh store in a temporary folder, closed and removed when `test` ends."""
    folder = tempfile.TemporaryDirectory()
    test.addCleanup(folder.cleanup)
    conn = store_db.open_store(Path(folder.name) / "store" / "listens.db")
    test.addCleanup(conn.close)
    return conn


def store_path(test: unittest.TestCase) -> Path:
    """A store path inside a temporary folder removed when `test` ends; nothing is opened."""
    folder = tempfile.TemporaryDirectory()
    test.addCleanup(folder.cleanup)
    return Path(folder.name) / "store" / "listens.db"


def listen(
    *,
    play_id: str,
    piece: int = 1,
    listened_at: int = 1793000000,
    heard: int = 201,
    length_ms: int | None = 214000,
    artist: str = "The Paper Lanterns",
    track: str = "Harbor Lights at Noon",
    client: str = "scrobbler",
    **extra: object,
) -> dict[str, object]:
    """One valid listen; each `extra` key joins `additional_info` as given."""
    info: dict[str, object] = {
        "submission_client": client,
        "submission_client_version": "0.1.0",
        "duration_played": heard,
        "ls_play_id": play_id,
        "ls_piece": piece,
    }
    if length_ms is not None:
        info["duration_ms"] = length_ms
    info.update(extra)
    return {
        "listened_at": listened_at,
        "track_metadata": {
            "artist_name": artist,
            "track_name": track,
            "additional_info": info,
        },
    }


def record(*listens: dict[str, object], listen_type: str = "import") -> bytes:
    """A submission body holding `listens`, as UTF-8 JSON bytes."""
    body = {"listen_type": listen_type, "payload": list(listens)}
    return json.dumps(body).encode("utf-8")


def info_of(entry: dict[str, object]) -> dict[str, object]:
    """The `additional_info` object of a listen built by `listen`, for a test to edit."""
    metadata = entry["track_metadata"]
    assert isinstance(metadata, dict)
    info = metadata["additional_info"]
    assert isinstance(info, dict)
    return info
