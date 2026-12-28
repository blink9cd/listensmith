"""Guided first-run setup and environment doctor for Listensmith Studio.

Detects store health, shared write token, and installed local music players, and
initializes `listens.sqlite3` plus an owner-only (`0600`) 64-character hex token without
ever overwriting an existing token.

Entry point assumptions: imported by `studio.py`, `st_server.py`, and tests with `src/` on `sys.path`.
"""

from __future__ import annotations

import contextlib
import os
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import st_libs  # noqa: F401 - bootstraps sibling roles and shared libraries
import ins_read
import store_db
import store_token

DEFAULT_APP_DIRS: Final = (Path("/Applications"), Path("/System/Applications"))

_PLAYER_BUNDLES: Final = (
    ("apple_music", "Apple Music", ("Music.app",)),
    ("spotify", "Spotify", ("Spotify.app",)),
    (
        "youtube_music",
        "YouTube Music (Chromium)",
        ("Google Chrome.app", "Brave Browser.app", "Chromium.app"),
    ),
    ("podcasts", "Apple Podcasts", ("Podcasts.app",)),
)


@dataclass(frozen=True)
class PlayerCheck:
    """Detection result for one supported music player."""

    id: str
    name: str
    installed: bool


@dataclass(frozen=True)
class SetupStatus:
    """Snapshot of Listensmith's local setup readiness."""

    store_exists: bool
    play_count: int
    token_exists: bool
    players: tuple[PlayerCheck, ...]
    ready: bool
    store_error: str | None = None

    def to_dict(self) -> dict[str, object]:
        """Serialize to a JSON-compatible dictionary."""
        return {
            "store_exists": self.store_exists,
            "play_count": self.play_count,
            "store_error": self.store_error,
            "token_exists": self.token_exists,
            "ready": self.ready,
            "players": [
                {"id": p.id, "name": p.name, "installed": p.installed}
                for p in self.players
            ],
        }


@dataclass(frozen=True)
class InitResult:
    """Outcome of running `studio init`."""

    store_created: bool
    token_created: bool
    status: SetupStatus

    def to_dict(self) -> dict[str, object]:
        """Serialize to a JSON-compatible dictionary."""
        return {
            "store_created": self.store_created,
            "token_created": self.token_created,
            "status": self.status.to_dict(),
        }


def detect_players(
    apps_dirs: Sequence[Path] = DEFAULT_APP_DIRS,
) -> tuple[PlayerCheck, ...]:
    """Check which supported player app bundles are present under `apps_dirs`."""
    found: list[PlayerCheck] = []
    for player_id, display_name, bundles in _PLAYER_BUNDLES:
        installed = any(
            (root / bundle).exists() for root in apps_dirs for bundle in bundles
        )
        found.append(PlayerCheck(id=player_id, name=display_name, installed=installed))
    return tuple(found)


def _current_uid() -> int:
    """Return the POSIX user ID, or 0 on platforms without `os.getuid`."""
    return int(getattr(os, "getuid", lambda: 0)())


def inspect_setup(
    db_path: Path,
    config_dir: Path,
    *,
    apps_dirs: Sequence[Path] = DEFAULT_APP_DIRS,
) -> SetupStatus:
    """Inspect store, write token, and installed players without modifying anything."""
    store_exists = db_path.is_file()
    play_count = 0
    store_error: str | None = None
    if store_exists:
        try:
            play_count = len(ins_read.load_plays(db_path))
        except (store_db.StoreError, sqlite3.Error, OSError, ValueError) as error:
            store_error = str(error)
    token_path = config_dir / "token"
    try:
        store_token.read_token(token_path, uid=_current_uid())
        token_exists = True
    except store_token.TokenError:
        token_exists = False
    players = detect_players(apps_dirs)
    return SetupStatus(
        store_exists=store_exists,
        play_count=play_count,
        token_exists=token_exists,
        players=players,
        ready=store_exists and store_error is None and token_exists,
        store_error=store_error,
    )


def run_init(
    db_path: Path,
    config_dir: Path,
    *,
    apps_dirs: Sequence[Path] = DEFAULT_APP_DIRS,
) -> InitResult:
    """Idempotently initialize `db_path` and an owner-only (`0600`) shared write token."""
    existed_store = db_path.is_file()
    with contextlib.closing(store_db.open_store(db_path)):
        pass

    token_path = config_dir / "token"
    _, token_created = store_token.ensure_token(token_path, uid=_current_uid())

    status = inspect_setup(db_path, config_dir, apps_dirs=apps_dirs)
    return InitResult(
        store_created=not existed_store,
        token_created=token_created,
        status=status,
    )


def format_setup_markdown(result: InitResult | SetupStatus) -> str:
    """Format a setup status or init result as clean Markdown."""
    if isinstance(result, InitResult):
        status = result.status
        if status.store_error is not None:
            store_line = f"- **Store initialized:** error ({status.store_error})"
        else:
            store_line = f"- **Store initialized:** {'created' if result.store_created else 'already present'} ({status.play_count} plays)"
        header = [
            "# Listensmith Setup",
            "",
            store_line,
            f"- **Write token:** {'created (0600)' if result.token_created else 'already present'}",
        ]
    else:
        status = result
        if status.store_error is not None:
            store_line = f"- **Store:** error ({status.store_error})"
        else:
            store_line = f"- **Store:** {'ready' if status.store_exists else 'missing'} ({status.play_count} plays)"
        header = [
            "# Listensmith Setup Status",
            "",
            store_line,
            f"- **Write token:** {'present' if status.token_exists else 'missing'}",
        ]
    lines = header + ["", "## Detected Players"]
    for p in status.players:
        mark = "detected" if p.installed else "not detected"
        lines.append(f"- **{p.name}:** {mark}")
    return "\n".join(lines) + "\n"
