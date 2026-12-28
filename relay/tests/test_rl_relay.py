"""Tests for rl_relay: what a submit, a tick and a held artist push to the pages.

A real `Feed`, `Tracks` (over a temporary home and an invented album) and `Hub`, a fake
clock, and a fake fetch worker that records each artist it is handed.
"""

from __future__ import annotations

import json
import threading
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast
from unittest import mock

import _rl_fixtures
import ln_cache
import ln_names
import ln_paths
import rl_events
import rl_feed
import rl_fetch
import rl_relay
import rl_tracks
from ln_types import ArtistSeed
from rl_types import NowRecord, PlayerKey

ARTIST, TITLE, ALBUM = _rl_fixtures.ARTIST, _rl_fixtures.TITLE, _rl_fixtures.ALBUM
LRC = "[00:12.00]Lanterns low\n"
SUMMARY = "An invented band from an invented harbor town."
#: The contract's default stale window, and the relay's default idle window.
STALE_S, IDLE_S = 75.0, 300.0
#: The contract's `end_tolerance_seconds`.
TOLERANCE_S = 1.0
OTHER_PLAYER = PlayerKey("scrobbler", "Invented Player")
#: How long a blocked read may hold the test, and how quickly a view must answer meanwhile.
WAIT_S, QUICK_S = 5.0, 1.0


class FakeWorker:
    """Records each seed it is handed and each stop; answers `accept` from `submit`."""

    def __init__(self) -> None:
        self.seeds: list[ArtistSeed] = []
        self.tasks: list[tuple[str, Callable[[], None]]] = []
        self.accept = True
        self.stopped = 0

    def submit(self, seed: ArtistSeed) -> bool:
        self.seeds.append(seed)
        return self.accept

    def submit_task(self, key: str, work: Callable[[], None]) -> bool:
        self.tasks.append((key, work))
        return self.accept

    def stop(self) -> None:
        self.stopped += 1


class RelayCase(unittest.TestCase):
    def setUp(self) -> None:
        self.home = _rl_fixtures.temp_home(self)
        self.root = self.home / "Music"
        self.album = self.root / ARTIST / ALBUM
        self.paths = ln_paths.paths_for(self.home)
        self.counter = 0
        self.tracks = rl_tracks.Tracks(
            roots=[self.root], ln_paths=self.paths, mint=self.mint
        )
        self.clock = _rl_fixtures.FakeClock()
        self.hub = rl_events.Hub()
        self.inbox = self.hub.subscribe()
        assert self.inbox is not None
        self.worker = FakeWorker()
        self.relay = self.make_relay(cast(rl_fetch.FetchWorker, self.worker))

    def make_relay(self, worker: rl_fetch.FetchWorker | None) -> rl_relay.Relay:
        return rl_relay.Relay(
            feed=rl_feed.Feed(stale_after_s=STALE_S, idle_after_s=IDLE_S),
            tracks=self.tracks,
            hub=self.hub,
            worker=worker,
            clock=self.clock,
            end_tolerance_s=TOLERANCE_S,
        )

    def mint(self) -> str:
        self.counter += 1
        return f"k_{self.counter:016x}"

    def track(
        self, name: str = "03 Harbor Lights at Noon", *, lrc: bool = True
    ) -> Path:
        audio = _rl_fixtures.make_mp3(
            self.album / f"{name}.mp3", title=TITLE, artist=ARTIST, album=ALBUM
        )
        if lrc:
            audio.with_suffix(".lrc").write_text(LRC, encoding="utf-8", newline="\n")
        return audio

    def record(self, audio: Path | None = None, **changes: Any) -> NowRecord:
        fields: dict[str, Any] = {
            "file_path": None if audio is None else str(audio),
            "measured_at": self.clock(),
            **changes,
        }
        return _rl_fixtures.now_record(**fields)

    def pushed(self) -> list[dict[str, object]]:
        """Every view pushed since the last call (the inbox keeps only the newest)."""
        assert self.inbox is not None
        frame = self.inbox.next_frame(0)
        if frame is None:
            return []
        head, data = frame.decode("utf-8").split("\n")[:2]
        self.assertEqual(head, "event: now")
        return [cast(dict[str, object], json.loads(data[len("data: ") :]))]

    def hold_artist(self, state: str = "sure", **fields: object) -> None:
        conn = ln_cache.open_cache(self.paths.cache_db)
        try:
            ln_cache.put_artist(
                conn, key=ln_names.artist_key(ARTIST), name=ARTIST, state=state,
                now=1793000000, **fields,
            )  # fmt: skip
        finally:
            conn.close()


class IdleTest(RelayCase):
    def test_before_any_record_the_view_is_idle(self) -> None:
        view = self.relay.current_view()
        self.assertEqual((view.state, view.record, view.track), ("idle", None, None))
        self.relay.tick()
        self.assertEqual(self.pushed(), [])

    def test_the_parts_are_exposed_for_the_server(self) -> None:
        self.assertIs(self.relay.tracks, self.tracks)
        self.assertIs(self.relay.hub, self.hub)


class SubmitTest(RelayCase):
    def test_a_submit_pushes_the_resolved_view(self) -> None:
        self.relay.submit(self.record(self.track()))
        (view,) = self.pushed()
        self.assertEqual(view["state"], "playing")
        self.assertEqual(view["key"], "k_0000000000000001")
        self.assertEqual(view["lyrics"], "timed")
        self.assertEqual(view["position_seconds"], 42.5)
        self.assertEqual(cast(dict[str, object], view["track"])["title"], TITLE)

    def test_the_position_is_rebased_to_the_relay_clock(self) -> None:
        # The Mac's clock runs an invented 500 seconds ahead of the relay's.
        self.relay.submit(self.record(self.track(), measured_at=self.clock() + 500))
        self.clock.advance(10)
        view = self.relay.current_view()
        self.assertEqual(view.position_s, 52.5)
        self.assertEqual(view.rate, 1.0)

    def test_a_heartbeat_of_the_followed_player_pushes(self) -> None:
        audio = self.track()
        self.relay.submit(self.record(audio))
        self.pushed()
        self.clock.advance(15)
        self.relay.submit(self.record(audio, position_s=57.5))
        (view,) = self.pushed()
        self.assertEqual(view["position_seconds"], 57.5)
        self.assertEqual(view["key"], "k_0000000000000001")

    def test_a_heartbeat_of_another_player_pushes_nothing(self) -> None:
        audio = self.track()
        other = self.record(audio, player=OTHER_PLAYER, play_id="other-play")
        self.relay.submit(other)
        self.relay.submit(self.record(audio))
        self.pushed()
        self.clock.advance(5)
        self.relay.submit(
            self.record(audio, player=OTHER_PLAYER, play_id="other-play",
                        position_s=42.5 + 5, measured_at=other.measured_at + 5)
        )  # fmt: skip
        self.assertEqual(self.pushed(), [])

    def test_a_stopped_record_pushes_idle(self) -> None:
        audio = self.track()
        self.relay.submit(self.record(audio))
        self.pushed()
        self.relay.submit(self.record(audio, state="stopped"))
        self.assertEqual(self.pushed(), [{"state": "idle", "ended": False}])

    def test_a_new_track_is_resolved_under_a_new_key(self) -> None:
        self.relay.submit(self.record(self.track()))
        self.pushed()
        second = self.track("04 Night Ferry Waltz", lrc=False)
        self.relay.submit(self.record(second, play_id="second-play"))
        (view,) = self.pushed()
        self.assertEqual((view["key"], view["lyrics"]), ("k_0000000000000002", "none"))

    def test_a_hand_over_resolves_the_new_followed_track(self) -> None:
        first = self.track()
        self.relay.submit(self.record(first, player=OTHER_PLAYER, play_id="first"))
        second = self.track("04 Night Ferry Waltz")
        self.relay.submit(self.record(second))
        self.relay.submit(self.record(second, state="stopped"))
        view = self.relay.current_view()
        self.assertEqual(view.state, "playing")
        assert view.record is not None and view.track is not None
        self.assertEqual(view.record.player, OTHER_PLAYER)
        self.assertEqual(view.track.key, "k_0000000000000001")


class PlayerBoundTest(RelayCase):
    def test_arrivals_come_from_the_feed_alone(self) -> None:
        # The feed bounds the players it holds, and the relay keeps no arrival
        # table of its own beside it, so nothing outgrows the bound.
        self.assertFalse(hasattr(self.relay, "_arrivals"))
        players = [
            PlayerKey("scrobbler", f"Invented Player {n}")
            for n in range(rl_feed.MAX_PLAYERS + 1)
        ]
        for player in players:
            self.relay.submit(self.record(player=player))
            self.clock.advance(1)
        self.clock.advance(9)
        # The last player arrived ten seconds ago, so its position is ten seconds on.
        self.assertEqual(self.relay.current_view().position_s, 42.5 + 10)


class PublishOrderHub(rl_events.Hub):
    """A hub that, on its first publish, has `race` submit from another thread first.

    So a frame published outside the relay's lock would reach the pages after the frame
    a later settle made.
    """

    def __init__(self) -> None:
        super().__init__()
        self.race: Callable[[], None] = lambda: None
        self.racers: list[threading.Thread] = []
        self.order: list[bytes] = []

    def publish(self, frame: bytes) -> None:
        race, self.race = self.race, lambda: None
        racer = threading.Thread(target=race, daemon=True)
        self.racers.append(racer)
        racer.start()
        racer.join(
            QUICK_S
        )  # under the relay's lock, the racer waits: the bound ends it
        self.order.append(frame)
        super().publish(frame)


class PublishOrderTest(RelayCase):
    def test_frames_reach_a_subscriber_in_settle_order(self) -> None:
        hub = PublishOrderHub()
        relay = rl_relay.Relay(
            feed=rl_feed.Feed(stale_after_s=STALE_S, idle_after_s=IDLE_S),
            tracks=self.tracks,
            hub=hub,
            worker=None,
            clock=self.clock,
            end_tolerance_s=TOLERANCE_S,
        )
        audio = self.track()
        stop = self.record(audio, state="stopped")
        hub.race = lambda: relay.submit(stop)
        relay.submit(self.record(audio))
        for racer in hub.racers:
            racer.join(WAIT_S)
        states = [
            json.loads(frame.decode("utf-8").split("\n")[1][len("data: ") :])["state"]
            for frame in hub.order
        ]
        self.assertEqual(states, ["playing", "idle"])


class TickTest(RelayCase):
    def test_a_tick_pushes_only_when_the_shown_state_changes(self) -> None:
        self.relay.submit(self.record(self.track()))
        self.pushed()
        self.clock.advance(STALE_S - 1)
        self.relay.tick()
        self.assertEqual(self.pushed(), [])
        self.clock.advance(2)
        self.relay.tick()
        (view,) = self.pushed()
        self.assertEqual(view["state"], "stale")
        self.relay.tick()
        self.assertEqual(self.pushed(), [])
        self.clock.advance(IDLE_S)
        self.relay.tick()
        self.assertEqual(self.pushed(), [{"state": "idle", "ended": False}])

    def test_the_current_view_alone_never_pushes(self) -> None:
        self.relay.submit(self.record(self.track()))
        self.pushed()
        self.clock.advance(STALE_S + 1)
        self.assertEqual(self.relay.current_view().state, "stale")
        self.assertEqual(self.pushed(), [])
        self.relay.tick()
        self.assertEqual([view["state"] for view in self.pushed()], ["stale"])


class FetchTest(RelayCase):
    def test_a_lyricless_track_of_an_unheld_artist_is_fetched(self) -> None:
        self.relay.submit(self.record(self.track(lrc=False)))
        self.assertEqual(self.worker.seeds, [ArtistSeed(ARTIST, frozenset({ALBUM}))])

    def test_a_heartbeat_does_not_fetch_again(self) -> None:
        audio = self.track(lrc=False)
        self.relay.submit(self.record(audio))
        self.relay.submit(self.record(audio, position_s=43.0))
        self.relay.tick()
        self.assertEqual(len(self.worker.seeds), 1)

    def test_a_new_play_fetches_again(self) -> None:
        audio = self.track(lrc=False)
        self.relay.submit(self.record(audio))
        self.relay.submit(self.record(audio, play_id="replay", position_s=0.0))
        self.assertEqual(len(self.worker.seeds), 2)

    def test_a_track_with_lyrics_is_not_fetched(self) -> None:
        self.relay.submit(self.record(self.track()))
        self.assertEqual(self.worker.seeds, [])

    def test_a_held_artist_is_not_fetched_but_a_failed_one_is(self) -> None:
        audio = self.track(lrc=False)
        self.hold_artist(summary=SUMMARY)
        self.relay.submit(self.record(audio))
        self.assertEqual(self.worker.seeds, [])
        self.hold_artist(state="failed")
        other = self.track("04 Night Ferry Waltz", lrc=False)
        self.relay.submit(self.record(other, play_id="second-play"))
        self.assertEqual(len(self.worker.seeds), 1)

    def test_a_stream_without_an_album_and_a_podcast(self) -> None:
        self.relay.submit(self.record(None, album=None, title="Tide Charts"))
        self.assertEqual(self.worker.seeds, [ArtistSeed(ARTIST, frozenset())])
        self.relay.submit(
            self.record(None, media_type="podcast", play_id="episode", title="Ep 1")
        )
        self.assertEqual(len(self.worker.seeds), 1)

    def test_with_no_worker_nothing_is_fetched(self) -> None:
        relay = self.make_relay(None)
        relay.submit(self.record(self.track(lrc=False)))
        self.assertEqual(relay.current_view().state, "playing")


class ArtistHeldTest(RelayCase):
    def test_a_held_artist_of_the_followed_track_pushes_its_panel(self) -> None:
        self.relay.submit(self.record(self.track(lrc=False)))
        (before,) = self.pushed()
        self.assertFalse(before["artist_panel"])
        self.hold_artist(summary=SUMMARY)
        self.relay.on_artist_held(ARTIST)
        (after,) = self.pushed()
        self.assertTrue(after["artist_panel"])
        self.assertEqual(after["key"], before["key"])

    def test_a_held_artist_of_a_lyrics_track_pushes_its_record(self) -> None:
        self.relay.submit(self.record(self.track()))
        (before,) = self.pushed()
        self.hold_artist(summary=SUMMARY)
        self.relay.on_artist_held(ARTIST)
        (after,) = self.pushed()
        self.assertEqual((before["artist"], after["artist"]), (False, True))
        self.assertFalse(after["artist_panel"])

    def test_another_artist_pushes_nothing(self) -> None:
        self.relay.submit(self.record(self.track(lrc=False)))
        self.pushed()
        self.relay.on_artist_held("The Invented Tide")
        self.assertEqual(self.pushed(), [])

    def test_a_held_artist_while_idle_pushes_nothing(self) -> None:
        self.relay.on_artist_held(ARTIST)
        self.assertEqual(self.pushed(), [])


class BlockingTracks(rl_tracks.Tracks):
    """A track table whose file reads wait on `gate`, announcing each on `reading`."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.gate = threading.Event()
        self.reading = threading.Event()

    def _read(self, record: NowRecord) -> Any:
        self.reading.set()
        self.gate.wait(timeout=WAIT_S)
        return super()._read(record)


class LockTest(RelayCase):
    def test_a_slow_read_holds_up_neither_tick_nor_current_view(self) -> None:
        tracks = BlockingTracks(roots=[self.root], ln_paths=self.paths, mint=self.mint)
        self.addCleanup(tracks.gate.set)
        relay = rl_relay.Relay(
            feed=rl_feed.Feed(stale_after_s=STALE_S, idle_after_s=IDLE_S),
            tracks=tracks,
            hub=self.hub,
            worker=None,
            clock=self.clock,
            end_tolerance_s=TOLERANCE_S,
        )
        record = self.record(self.track())
        submitter = threading.Thread(target=relay.submit, args=(record,), daemon=True)
        submitter.start()
        self.assertTrue(tracks.reading.wait(WAIT_S))
        answered = threading.Event()

        def read_the_view() -> None:
            relay.tick()
            relay.current_view()
            answered.set()

        threading.Thread(target=read_the_view, daemon=True).start()
        self.assertTrue(answered.wait(QUICK_S), "the view waited on a file read")
        tracks.gate.set()
        submitter.join(WAIT_S)
        self.assertEqual(relay.current_view().state, "playing")

    def test_a_stop_reads_no_track(self) -> None:
        with mock.patch.object(self.tracks, "resolve") as resolve:
            self.relay.submit(self.record(self.track(), state="stopped"))
        resolve.assert_not_called()


class CloseTest(RelayCase):
    def test_close_ends_every_page_s_stream_and_stops_the_worker(self) -> None:
        self.relay.close()
        self.assertEqual(self.worker.stopped, 1)
        self.assertIsNone(self.hub.subscribe())

    def test_close_without_a_worker_ends_the_streams(self) -> None:
        self.make_relay(None).close()
        self.assertIsNone(self.hub.subscribe())


class StartRelayTest(RelayCase):
    def test_the_worker_is_wired_to_the_relay_and_the_log(self) -> None:
        built: dict[str, Any] = {}

        def fake_worker(
            home: Path, fetch: object, on_done: Callable[[str], None], **kw: Any
        ) -> FakeWorker:
            built.update(home=home, fetch=fetch, on_done=on_done, **kw)
            return self.worker

        problems: list[str] = []
        fetch = object()
        with mock.patch.object(rl_fetch, "FetchWorker", fake_worker):
            relay = rl_relay.start_relay(
                feed=rl_feed.Feed(stale_after_s=STALE_S, idle_after_s=IDLE_S),
                tracks=self.tracks,
                hub=self.hub,
                clock=self.clock,
                end_tolerance_s=TOLERANCE_S,
                home=self.home,
                fetch=cast(Any, fetch),
                on_problem=problems.append,
            )
        self.assertEqual((built["home"], built["fetch"]), (self.home, fetch))
        self.assertEqual(built["on_problem"], problems.append)
        relay.submit(self.record(self.track(lrc=False)))
        self.assertEqual(len(self.worker.seeds), 1)
        self.pushed()
        self.hold_artist(summary=SUMMARY)
        built["on_done"](ARTIST)
        (after,) = self.pushed()
        self.assertTrue(after["artist_panel"])


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
