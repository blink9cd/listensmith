"""Tests for the view's `ended`: decided by the relay from the player alone, never lyrics.

A track is ended once its live position comes within the contract's
`end_tolerance_seconds` of its known duration, or when its record is stopped. The relay
pushes the view at that moment: `next_wait` shortens the tick thread's wait to it.
The relay is the real one over a fake clock (`test_rl_relay.RelayCase`).
"""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

import _rl_fixtures
import rl_feed
import rl_types
from test_rl_relay import TOLERANCE_S, RelayCase

#: The invented track: 4:18 long, its last lyric line sung at 3:51, then an outro.
DURATION_S = 258.0
LAST_LINE_S = 231.0
#: A timed `.lrc` whose last line starts at `LAST_LINE_S`, long before the track ends.
OUTRO_LRC = "[00:12.00]Lanterns low\n[03:51.00]and the harbor sleeps\n"
#: The tick interval the server passes, in seconds.
INTERVAL_S = 1.0


class EndCase(RelayCase):
    """A relay with one 258-second track of each lyrics kind to hand."""

    def lyrics_track(self, kind: str) -> Path:
        """A 258-second track whose lyrics are `kind`: timed, untimed, or none."""
        audio = self.track(f"track {kind}", lrc=False)
        if kind == "timed":
            audio.with_suffix(".lrc").write_text(
                OUTRO_LRC, encoding="utf-8", newline="\n"
            )
        elif kind == "untimed":
            audio.with_suffix(".txt").write_text(
                "words\n", encoding="utf-8", newline="\n"
            )
        return audio

    def play(self, audio: Path, position_s: float = 0.0, **changes: object) -> None:
        """Submit a record of `audio` at `position_s` of a 258-second track."""
        fields: dict[str, object] = {"duration_s": DURATION_S, "position_s": position_s}
        fields.update(changes)
        self.relay.submit(self.record(audio, **fields))

    def ended_at(self, seconds_in: float) -> bool:
        """The view's `ended` once the clock reads `seconds_in` past the record's arrival."""
        self.clock.advance(_rl_fixtures.CLOCK_START + seconds_in - self.clock())
        return self.relay.current_view().ended


class EndedTest(EndCase):
    def test_every_lyrics_kind_ends_only_at_the_duration(self) -> None:
        for kind in ("timed", "untimed", "none"):
            with self.subTest(kind=kind):
                self.clock.advance(_rl_fixtures.CLOCK_START - self.clock())
                self.play(self.lyrics_track(kind), play_id=f"play-{kind}")
                track = self.relay.current_view().track
                assert track is not None
                self.assertEqual(track.lyrics, kind)
                self.assertFalse(self.ended_at(0.0))
                self.assertFalse(self.ended_at(LAST_LINE_S))
                self.assertFalse(self.ended_at(256.0))
                self.assertTrue(self.ended_at(257.1))

    def test_a_view_pushed_carries_ended(self) -> None:
        self.play(self.lyrics_track("timed"))
        (view,) = self.pushed()
        self.assertIs(view["ended"], False)

    def test_a_paused_track_at_the_end_stays_ended(self) -> None:
        self.play(self.lyrics_track("timed"), 257.5, state="paused")
        self.assertTrue(self.ended_at(0.0))
        self.assertTrue(
            self.ended_at(200.0)
        )  # paused past the stale window, not yet idle

    def test_a_scrub_back_clears_it_and_pushes(self) -> None:
        audio = self.lyrics_track("timed")
        self.play(audio, 257.5)
        (first,) = self.pushed()
        self.assertIs(first["ended"], True)
        self.play(audio, 100.0)
        (second,) = self.pushed()
        self.assertIs(second["ended"], False)

    def test_a_new_track_starts_not_ended(self) -> None:
        self.play(self.lyrics_track("timed"), 257.5)
        self.play(self.lyrics_track("none"), play_id="next-play")
        self.assertFalse(self.relay.current_view().ended)

    def test_a_first_record_within_the_tolerance_starts_ended(self) -> None:
        # The literal rule: no earlier view of the track is needed to call it ended.
        self.play(self.lyrics_track("timed"), DURATION_S - TOLERANCE_S / 2)
        (view,) = self.pushed()
        self.assertIs(view["ended"], True)

    def test_an_unknown_duration_never_ends(self) -> None:
        self.play(self.lyrics_track("none"), duration_s=None)
        self.assertFalse(self.ended_at(10.0**6))
        self.assertEqual(self.relay.next_wait(INTERVAL_S), INTERVAL_S)

    def test_an_idle_view_is_not_ended(self) -> None:
        audio = self.lyrics_track("timed")
        self.play(audio, 257.5)
        self.play(audio, 257.5, state="stopped")
        self.assertEqual(self.pushed(), [{"state": "idle", "ended": False}])


class EndPushTest(EndCase):
    def test_the_push_fires_at_the_deadline(self) -> None:
        self.play(self.lyrics_track("timed"), 250.0)
        self.pushed()
        self.assertEqual(self.relay.next_wait(INTERVAL_S), INTERVAL_S)
        self.clock.advance(6.5)
        self.assertAlmostEqual(self.relay.next_wait(INTERVAL_S), 0.5)
        self.relay.tick()
        self.assertEqual(self.pushed(), [])
        self.clock.advance(0.5)
        self.relay.tick()
        (view,) = self.pushed()
        self.assertIs(view["ended"], True)
        self.assertEqual(view["position_seconds"], DURATION_S - TOLERANCE_S)
        self.assertEqual(self.relay.next_wait(INTERVAL_S), INTERVAL_S)

    def test_the_deadline_runs_at_the_rate(self) -> None:
        self.play(self.lyrics_track("none"), 256.0, rate=2.0)
        self.assertAlmostEqual(self.relay.next_wait(INTERVAL_S), 0.5)

    def test_a_deadline_already_passed_waits_nothing(self) -> None:
        self.play(self.lyrics_track("none"), 250.0)
        self.relay.current_view()
        self.clock.advance(30.0)
        self.assertEqual(self.relay.next_wait(INTERVAL_S), 0.0)

    def test_a_failed_tick_leaves_no_stale_deadline(self) -> None:
        # Regression: a tick raising after the deadline passed kept it, so `next_wait`
        # answered 0.0 forever and the tick thread spun.
        self.play(self.lyrics_track("none"), 250.0)
        self.relay.current_view()
        self.clock.advance(30.0)
        failure = RuntimeError("invented failure")
        with mock.patch.object(self.tracks, "info", side_effect=failure):
            with self.assertRaises(RuntimeError):
                self.relay.tick()
        self.assertEqual(self.relay.next_wait(INTERVAL_S), INTERVAL_S)

    def test_a_paused_track_has_no_deadline(self) -> None:
        self.play(self.lyrics_track("none"), 256.9, state="paused")
        self.assertEqual(self.relay.next_wait(INTERVAL_S), INTERVAL_S)

    def test_idle_has_no_deadline(self) -> None:
        self.assertEqual(self.relay.next_wait(INTERVAL_S), INTERVAL_S)


class EndRuleTest(unittest.TestCase):
    """`rl_feed`'s pure rule: the player's state and position, nothing else."""

    def record(self, **changes: object) -> rl_types.NowRecord:
        return _rl_fixtures.now_record(duration_s=DURATION_S, **changes)

    def test_a_stopped_record_is_ended_wherever_it_stands(self) -> None:
        stopped = self.record(state="stopped", position_s=12.0)
        self.assertTrue(rl_feed.is_ended(stopped, 12.0, TOLERANCE_S))
        self.assertIsNone(rl_feed.seconds_to_end(stopped, 12.0, TOLERANCE_S))

    def test_the_tolerance_bounds_the_end(self) -> None:
        playing = self.record()
        self.assertFalse(rl_feed.is_ended(playing, 256.99, TOLERANCE_S))
        self.assertTrue(rl_feed.is_ended(playing, 257.0, TOLERANCE_S))

    def test_seconds_to_end_is_none_once_ended_or_without_a_duration(self) -> None:
        self.assertIsNone(rl_feed.seconds_to_end(self.record(), 257.0, TOLERANCE_S))
        unknown = _rl_fixtures.now_record(duration_s=None)
        self.assertIsNone(rl_feed.seconds_to_end(unknown, 0.0, TOLERANCE_S))
        self.assertFalse(rl_feed.is_ended(unknown, 10.0**9, TOLERANCE_S))

    def test_seconds_to_end_counts_on_the_record_clock_at_its_rate(self) -> None:
        buffering = self.record(state="buffering", rate=0.5)
        self.assertEqual(rl_feed.seconds_to_end(buffering, 256.0, TOLERANCE_S), 2.0)


class ViewJsonEndedTest(unittest.TestCase):
    def test_every_view_carries_ended(self) -> None:
        record = _rl_fixtures.now_record()
        shown = rl_types.View("playing", 3.0, 1.0, record, None, True)
        idle = rl_types.View("idle", 0.0, 1.0, None, None, False)
        self.assertIs(rl_types.view_json(shown)["ended"], True)
        self.assertEqual(rl_types.view_json(idle), {"state": "idle", "ended": False})


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
