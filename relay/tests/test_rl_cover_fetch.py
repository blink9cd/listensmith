"""Tests for first-play background cover fetch and SSE push on `Relay`."""

from __future__ import annotations

import json
import types
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast
from unittest import mock

import _rl_fixtures
import ln_cache
import ln_names
import ln_paths
import ln_read
import ln_types
import rl_events
import rl_feed
import rl_fetch
import rl_relay
import rl_tracks
from ln_types import ArtistSeed
from rl_types import Art, NowRecord

ARTIST, TITLE, ALBUM = _rl_fixtures.ARTIST, _rl_fixtures.TITLE, _rl_fixtures.ALBUM
WEBP = Art(
    b"RIFF\x1a\x00\x00\x00WEBPVP8 \x0e\x00\x00\x00\x00\x00\x00\x00", "image/webp"
)
NOW = 1793000000


class RecordingWorker:
    """Fake worker capturing both `submit` and `submit_task` calls with home/fetch."""

    def __init__(self, home: Path) -> None:
        self._home = home
        self._fetch = lambda _u, _t: b"{}"
        self.seeds: list[ArtistSeed] = []
        self.tasks: list[tuple[str, Callable[[], None]]] = []

    def submit(self, seed: ArtistSeed) -> bool:
        self.seeds.append(seed)
        return True

    def submit_task(self, key: str, work: Callable[[], None]) -> bool:
        self.tasks.append((key, work))
        return True

    def stop(self) -> None:
        return


class CoverFetchTest(unittest.TestCase):
    def setUp(self) -> None:
        self.home = _rl_fixtures.temp_home(self)
        self.root = self.home / "Music"
        self.album_dir = self.root / ARTIST / ALBUM
        self.paths = ln_paths.paths_for(self.home)
        self.counter = 0
        self.tracks = rl_tracks.Tracks(
            roots=[self.root], ln_paths=self.paths, mint=self.mint
        )
        self.clock = _rl_fixtures.FakeClock()
        self.hub = rl_events.Hub()
        self.inbox = self.hub.subscribe()
        assert self.inbox is not None
        self.worker = RecordingWorker(self.home)
        self.relay = rl_relay.Relay(
            feed=rl_feed.Feed(stale_after_s=75.0, idle_after_s=300.0),
            tracks=self.tracks,
            hub=self.hub,
            worker=cast(rl_fetch.FetchWorker, self.worker),
            clock=self.clock,
            end_tolerance_s=1.0,
        )

    def mint(self) -> str:
        self.counter += 1
        return f"k_{self.counter:016x}"

    def stream_record(self, **changes: Any) -> NowRecord:
        fields: dict[str, Any] = {
            "file_path": None,
            "measured_at": self.clock(),
            "catalog_provider": "spotify",
            "catalog_id": "sp123",
            "artwork_url": "https://i.scdn.co/image/cover-sample",
            **changes,
        }
        return _rl_fixtures.now_record(**fields)

    def pushed(self) -> list[dict[str, object]]:
        assert self.inbox is not None
        frame = self.inbox.next_frame(0)
        if frame is None:
            return []
        head, data = frame.decode("utf-8").split("\n")[:2]
        self.assertEqual(head, "event: now")
        return [cast(dict[str, object], json.loads(data[len("data: ") :]))]

    def hold_cover(self, key: str, data: bytes) -> None:
        self.paths.covers.mkdir(parents=True, exist_ok=True)
        (self.paths.covers / f"{key}.webp").write_bytes(data)
        conn = ln_cache.open_cache(self.paths.cache_db)
        try:
            ln_cache.put_cover(conn, key=key, state="held", now=NOW, file=f"{key}.webp")
        finally:
            conn.close()

    def test_first_play_stream_without_art_queues_cover_fetch_once_per_play(
        self,
    ) -> None:
        rec = self.stream_record()
        self.relay.submit(rec)
        cover_tasks = [t for t in self.worker.tasks if t[0].startswith("cover:")]
        self.assertEqual(len(cover_tasks), 1)
        # Heartbeat of same play does not queue again.
        self.relay.submit(self.stream_record(position_s=50.0))
        cover_tasks = [t for t in self.worker.tasks if t[0].startswith("cover:")]
        self.assertEqual(len(cover_tasks), 1)
        # New play_id queues again while art is still missing.
        self.relay.submit(self.stream_record(play_id="second-play"))
        cover_tasks = [t for t in self.worker.tasks if t[0].startswith("cover:")]
        self.assertEqual(len(cover_tasks), 2)

    def test_local_file_or_cached_art_or_no_metadata_skips_cover_fetch(self) -> None:
        # Local file: never queued.
        audio = _rl_fixtures.make_mp3(
            self.album_dir / "01.mp3", title=TITLE, artist=ARTIST, album=ALBUM
        )
        self.relay.submit(_rl_fixtures.now_record(file_path=str(audio)))
        self.assertEqual(
            [t for t in self.worker.tasks if t[0].startswith("cover:")], []
        )
        # Stream with no artwork_url, catalog_id, or album: never queued.
        self.relay.submit(
            self.stream_record(
                play_id="no-meta",
                artwork_url=None,
                catalog_id=None,
                album=None,
            )
        )
        self.assertEqual(
            [t for t in self.worker.tasks if t[0].startswith("cover:")], []
        )
        # Stream with already-cached cover: never queued.
        self.hold_cover(ln_names.catalog_cover_key("cached1", "spotify"), WEBP.data)
        self.relay.submit(self.stream_record(play_id="cached", catalog_id="cached1"))
        self.assertEqual(
            [t for t in self.worker.tasks if t[0].startswith("cover:")], []
        )

    def test_bg_cover_fetch_patches_track_and_pushes_sse_when_still_active(
        self,
    ) -> None:
        rec = self.stream_record()
        self.relay.submit(rec)
        (before,) = self.pushed()
        self.assertIs(before["art"], False)
        (_, work) = [t for t in self.worker.tasks if t[0].startswith("cover:")][0]

        def _fake_fetch_cover_now(home: Path, **kwargs: object) -> ln_types.Outcome:
            self.assertEqual(home, self.home)
            self.assertEqual(kwargs["catalog_provider"], "spotify")
            self.assertEqual(kwargs["catalog_id"], "sp123")
            self.assertEqual(kwargs["artwork_url"], rec.artwork_url)
            self.hold_cover(ln_names.catalog_cover_key("sp123", "spotify"), WEBP.data)
            return ln_types.Outcome("k", "label", "held", "ok")

        with mock.patch.object(
            ln_read, "fetch_cover_now", side_effect=_fake_fetch_cover_now
        ):
            work()

        (after,) = self.pushed()
        self.assertIs(after["art"], True)
        self.assertEqual(after["key"], before["key"])
        resolved = self.tracks.get(cast(str, before["key"]))
        assert resolved is not None
        self.assertEqual(resolved.art, WEBP)

    def test_bg_cover_fetch_caches_old_track_without_publishing_over_new_track(
        self,
    ) -> None:
        rec_a = self.stream_record(play_id="play-a", catalog_id="sp-a", title="Song A")
        self.relay.submit(rec_a)
        (view_a,) = self.pushed()
        key_a = cast(str, view_a["key"])
        (_, work_a) = [t for t in self.worker.tasks if t[0].startswith("cover:")][0]

        # Track B replaces Track A before Track A's download finishes.
        rec_b = self.stream_record(play_id="play-b", catalog_id="sp-b", title="Song B")
        self.relay.submit(rec_b)
        (view_b,) = self.pushed()
        key_b = cast(str, view_b["key"])
        self.assertNotEqual(key_a, key_b)

        def _fake_fetch_a(_home: Path, **_kwargs: object) -> ln_types.Outcome:
            self.hold_cover(ln_names.catalog_cover_key("sp-a", "spotify"), WEBP.data)
            return ln_types.Outcome("k", "label", "held", "ok")

        with mock.patch.object(ln_read, "fetch_cover_now", side_effect=_fake_fetch_a):
            work_a()

        # Track A's art is cached in Tracks, but nothing was published over Track B.
        resolved_a = self.tracks.get(key_a)
        assert resolved_a is not None
        self.assertEqual(resolved_a.art, WEBP)
        self.assertEqual(self.pushed(), [])
        current = self.relay.current_view()
        assert current.track is not None
        self.assertEqual(current.track.key, key_b)

    def test_bg_cover_fetch_handles_failed_missing_and_evicted_outcomes(self) -> None:
        rec = self.stream_record()
        self.relay.submit(rec)
        (view,) = self.pushed()
        key = cast(str, view["key"])
        ident = rl_tracks.track_identity(rec)

        with mock.patch.object(
            ln_read,
            "fetch_cover_now",
            return_value=ln_types.Outcome("k", "label", "failed", "err"),
        ):
            self.relay._fetch_cover_bg(rec, ident)
        self.assertEqual(self.pushed(), [])

        with mock.patch.object(
            ln_read,
            "fetch_cover_now",
            return_value=ln_types.Outcome("k", "label", "skipped", "none"),
        ):
            self.relay._fetch_cover_bg(rec, ident)
        self.assertEqual(self.pushed(), [])

        # Evicted / unknown identity: patch_track returns None, no push.
        self.hold_cover(ln_names.catalog_cover_key("sp123", "spotify"), WEBP.data)
        with mock.patch.object(
            ln_read,
            "fetch_cover_now",
            return_value=ln_types.Outcome("k", "label", "held", "ok"),
        ):
            self.relay._fetch_cover_bg(
                rec, ("stream", "spotify", "gone", "A", "B", "C")
            )
        self.assertEqual(self.pushed(), [])
        resolved = self.tracks.get(key)
        assert resolved is not None
        self.assertIsNone(resolved.art)

        # Idle/cleared _resolved: no push even when patch_track succeeds.
        self.relay._resolved = None
        dummy = types.SimpleNamespace(_home=self.home, _fetch=lambda _u, _t: b"{}")
        self.relay._worker = cast(rl_fetch.FetchWorker, dummy)
        with mock.patch.object(
            ln_read,
            "fetch_cover_now",
            return_value=ln_types.Outcome("k", "label", "held", "ok"),
        ):
            self.relay._fetch_cover_bg(rec, ident)
        self.assertEqual(self.pushed(), [])


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
