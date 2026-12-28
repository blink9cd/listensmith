"""Background lookup workers for `Relay`: lyrics, album notes, and first-play stream covers.

Extracted from `rl_relay` so the orchestrator stays compact while keeping every background
fetch path (lyrics CLI, linernotes album notes, and linernotes stream covers) cohesive.
Each background job runs off the relay thread via `FetchWorker.submit_task`, patches the
cached `Resolved` entry in `Tracks` via `rl_lyrics_cache.patch_track`, and publishes a fresh
SSE `now` frame if and only if that track is still the relay's active settled track.

Entry point assumptions: imported only, with `src/` on `sys.path` through `rl_libs`.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import rl_libs  # noqa: F401 - puts linernotes' src/ on sys.path before ln_read
import ln_read
import rl_art
import rl_credits
import rl_fetch
import rl_lyrics_cache
from rl_tracks import Resolved
from rl_types import NowRecord

if TYPE_CHECKING:  # pragma: no cover - typing only
    from rl_relay import Relay


def wants_cover_fetch(record: NowRecord, resolved: Resolved) -> bool:
    """Whether `record` is a stream lacking art with enough metadata to fetch a cover."""
    if record.file_path is not None or resolved.art is not None:
        return False
    return bool(record.artwork_url or record.catalog_id or record.album)


def submit_cover_fetch(
    relay: Relay,
    record: NowRecord,
    resolved: Resolved,
    identity: tuple[str, ...],
) -> None:
    """Queue a first-play background cover fetch on `relay`'s worker when eligible."""
    if relay._worker is None or not wants_cover_fetch(record, resolved):
        return
    key = f"cover:{rl_lyrics_cache.identity_hash(identity)}"
    relay._worker.submit_task(key, lambda: relay._fetch_cover_bg(record, identity))


def _publish_if_active(relay: Relay, updated_key: str | None) -> None:
    """Push a fresh `now` frame when `updated_key` is still the relay's active track."""
    if updated_key is None:
        return
    with relay._lock:
        if relay._resolved is not None and relay._resolved.key == updated_key:
            relay._publish(relay._frame_if_changed(relay._settle(relay._clock())))


def fetch_lyrics_bg(
    relay: Relay,
    cmd: tuple[str, ...],
    record: NowRecord,
    identity: tuple[str, ...],
) -> None:
    """Run `lyricsmith fetch` in the background, cache result, and push SSE `now`."""
    found = rl_lyrics_cache.fetch_lyrics_via_cli(
        cmd,
        artist=record.artist,
        title=record.title,
        album=record.album,
        duration_s=record.duration_s,
    )
    if found is None:
        return
    kind, text = found
    if not relay._tracks.lyrics_cache.write(identity, kind=kind, text=text):
        return
    cached = rl_credits.hide_credits(
        relay._tracks.lyrics_cache.read(identity), relay._tracks.hide
    )
    if cached is None:
        return
    updated_key = rl_lyrics_cache.patch_track(
        relay._tracks,
        identity,
        lambda r: (
            r
            if relay._tracks.lyrics_cache.is_never_search(identity)
            else replace(r, lyrics=cached, lyrics_cached=True)
        ),
    )
    _publish_if_active(relay, updated_key)


def fetch_album_bg(
    relay: Relay, artist: str, album: str, identity: tuple[str, ...]
) -> None:
    """Run `ln_read.fetch_album_now` in the background and refresh the held track."""
    assert relay._worker is not None
    outcome = ln_read.fetch_album_now(
        relay._worker._home, artist, album, fetch=relay._worker._fetch
    )
    if outcome.state == rl_fetch.FAILED:
        return
    info = ln_read.album_info(relay._tracks.ln_paths, artist, album)
    if info is None:
        return
    updated_key = rl_lyrics_cache.patch_track(
        relay._tracks, identity, lambda r: replace(r, album=info)
    )
    _publish_if_active(relay, updated_key)


def fetch_cover_bg(relay: Relay, record: NowRecord, identity: tuple[str, ...]) -> None:
    """Run `ln_read.fetch_cover_now` in the background, patch `Tracks`, and push `now`."""
    assert relay._worker is not None
    outcome = ln_read.fetch_cover_now(
        relay._worker._home,
        catalog_provider=record.catalog_provider,
        catalog_id=record.catalog_id,
        artist=record.artist,
        album=record.album,
        artwork_url=record.artwork_url,
        fetch=relay._worker._fetch,
    )
    if outcome.state == rl_fetch.FAILED:
        return
    art = rl_art.art_for(
        None,
        None,
        ln_paths=relay._tracks.ln_paths,
        catalog_id=record.catalog_id,
        catalog_provider=record.catalog_provider,
        artist=record.artist,
        album=record.album,
    )
    if art is None:
        return
    updated_key = rl_lyrics_cache.patch_track(
        relay._tracks, identity, lambda r: replace(r, art=art)
    )
    _publish_if_active(relay, updated_key)
