"""The base cases and constants more than one linernotes suite builds on: `RunCase` and `CliCase`.

`RunCase` gives a temporary home with an open cache and an invented store, for the run and
watch suites; `CliCase` gives a fake `Host` on a temporary home, for the command-line
suites. They live here, not in a suite, so no suite imports another: importing a suite runs
its module-level code, and a shared base case belongs to no one suite. Neither base case
holds a test method, and the name lacks the `test_` prefix, so discovery never collects
this module. Every value is invented.

Entry point assumptions: imported only, after `_ln_fixtures` (which puts `src/` on the path).
"""

from __future__ import annotations

import io
import json
import sqlite3
import sys
import unittest
from pathlib import Path

import _ln_fixtures
import _ln_host_fixtures
import ln_cache
import ln_names
import ln_paths
from _ln_fixtures import MBID_1
from _ln_host_fixtures import Kit
from ln_types import ArtistSeed, Context, Outcome, Overrides
from mutagen.id3 import ID3, TALB, TPE1, TXXX

import contract
import run_lock
import store_db
import store_ingest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import linernotes  # noqa: E402 - the entry point, one folder up

#: The run suites' clock, the store's contract registry, and their invented listens and artists.
NOW = 1_800_000_000
REGISTRY = contract.load_registry()
PLAY_1 = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
PLAY_2 = "1b2c3d4e-5f60-4b7c-9d8e-0f1a2b3c4d5e"
SEED = ArtistSeed("Marigold Static", frozenset({"Night Transit"}))
SEED_2 = ArtistSeed("Velvet Orchard", frozenset({"Low Tide"}))

#: The command-line suites' program name, invented artist and stand-in cover bytes.
PROG = "listensmith linernotes"
ARTIST = "Velvet Orchard"
JPEG = b"\xff\xd8\xff" + b"invented"


def catalog_listen(play_id: str, artist: str, catalog_id: str) -> dict[str, object]:
    """One invented catalog listen."""
    return {
        "listened_at": 1793000000,
        "track_metadata": {
            "artist_name": artist,
            "track_name": "Quiet Engines",
            "release_name": "Night Transit",
            "additional_info": {
                "submission_client": "scrobbler",
                "submission_client_version": "0.1.0",
                "duration_played": 201,
                "ls_source": "catalog",
                "ls_catalog_id": catalog_id,
                "ls_play_id": play_id,
                "ls_piece": 1,
            },
        },
    }


def settle_artist(
    ctx: Context, seed: ArtistSeed, *, retry_failed: bool = False
) -> Outcome:
    """A stand-in for fetch_artist with its contract: a held artist is skipped."""
    key = ln_names.artist_key(seed.name)
    if not ln_cache.artist_due(ctx.cache, key, ctx.now(), retry_failed=retry_failed):
        return Outcome(key, seed.name, "skipped", "already held")
    ln_cache.put_artist(ctx.cache, key=key, name=seed.name, state="sure", now=ctx.now())
    return Outcome(key, seed.name, "sure", "found")


def write_track(path: Path, artist: str, album: str, mbid: str | None) -> None:
    """An empty file at `path` carrying ID3 tags only."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    frames = ID3()
    frames.add(TPE1(encoding=3, text=[artist]))
    frames.add(TALB(encoding=3, text=[album]))
    if mbid:
        frames.add(TXXX(encoding=3, desc="MusicBrainz Artist Id", text=[mbid]))
    frames.save(path)


class RunCase(unittest.TestCase):
    """A temporary home with an open cache, a context on a fixed clock, and a store maker."""

    def setUp(self) -> None:
        self.home = _ln_fixtures.temp_home(self)
        self.paths = ln_paths.paths_for(self.home)
        self.cache = ln_cache.open_cache(self.paths.cache_db)
        self.addCleanup(self.cache.close)
        self.out = io.StringIO()

    def ctx(self) -> Context:
        return Context(
            fetch=_ln_fixtures.as_fetcher(_ln_fixtures.FakeFetch({})),
            cache=self.cache,
            paths=self.paths,
            overrides=Overrides(artists={}, covers={}),
            now=lambda: NOW,
        )

    def hold_lock(self) -> run_lock.Lock:
        lock = run_lock.acquire(self.paths.lock)
        assert lock is not None
        self.addCleanup(lock.release)
        return lock

    def make_store(self, *listens: dict[str, object]) -> None:
        conn = store_db.open_store(self.paths.store_db)
        self.addCleanup(conn.close)
        body = json.dumps({"listen_type": "import", "payload": list(listens)}).encode()
        result = store_ingest.ingest(conn, body, now=NOW, registry=REGISTRY)
        self.assertEqual(result.findings, (), result.findings)


class CliCase(unittest.TestCase):
    """`linernotes.main` on a fake `Host` in a temporary home, with its output and cache."""

    def setUp(self) -> None:
        self.kit: Kit = _ln_host_fixtures.make_kit(self)
        self.paths = ln_paths.paths_for(self.kit.home)

    def main(self, *argv: str) -> int:
        return linernotes.main(list(argv), prog=PROG, host=self.kit.host)

    def out(self) -> str:
        return self.kit.out.getvalue()

    def err(self) -> str:
        return self.kit.err.getvalue()

    def answer(self, url: str, body: bytes | Exception) -> None:
        self.kit.fetch.responses[url] = body

    def albums(self) -> Path:
        root = self.kit.home / "Albums"
        write_track(root / ARTIST / "Low Tide" / "01.mp3", ARTIST, "Low Tide", MBID_1)
        return root

    def cache(self) -> sqlite3.Connection:
        conn = ln_cache.open_cache(self.paths.cache_db)
        self.addCleanup(conn.close)
        return conn
