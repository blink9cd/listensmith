"""Tests for rl_feed: which player the pages follow, what state they show, and where it is."""

from __future__ import annotations

import dataclasses
import unittest

import _relay_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import _rl_fixtures
import rl_feed
from hypothesis import given, settings
from hypothesis import strategies as st
from rl_types import NowRecord, PlayerKey

#: The contract's `stale_after_seconds` and the relay config's `idle_after_seconds` default.
STALE_AFTER_S = 75.0
IDLE_AFTER_S = 300.0

PLAYER_A = PlayerKey(client="invented-mac", player="Music")
PLAYER_B = PlayerKey(client="invented-mac", player="Podcasts")
PLAYER_C = PlayerKey(client="invented-laptop", player="")


def record(
    player: PlayerKey = PLAYER_A,
    *,
    play_id: str | None = "play-1",
    state: str = "playing",
    position_s: float = 10.0,
    measured_at: float = _rl_fixtures.CLOCK_START,
    rate: float = 1.0,
    duration_s: float | None = 240.0,
) -> NowRecord:
    """An invented `playing_now` record with the fields a test names."""
    return NowRecord(
        player=player,
        play_id=play_id,
        state=state,
        position_s=position_s,
        measured_at=measured_at,
        rate=rate,
        artist="The Paper Lanterns",
        title="Harbor Lights at Noon",
        album="Saltwater Almanac",
        duration_s=duration_s,
        media_type="music",
        file_path=None,
        catalog_id=None,
        year=None,
        favorited=None,
    )


def heartbeat(previous: NowRecord, seconds: float) -> NowRecord:
    """The same play, still playing, `seconds` later and where it should be."""
    return dataclasses.replace(
        previous,
        position_s=previous.position_s + seconds * previous.rate,
        measured_at=previous.measured_at + seconds,
    )


class FeedCase(unittest.TestCase):
    """A fresh feed and a fake relay clock for each test."""

    def setUp(self) -> None:
        self.clock = _rl_fixtures.FakeClock()
        self.feed = rl_feed.Feed(stale_after_s=STALE_AFTER_S, idle_after_s=IDLE_AFTER_S)

    def accept(self, item: NowRecord) -> NowRecord:
        """Hand `item` to the feed at the clock's time and return it."""
        self.feed.accept(item, self.clock())
        return item

    def shown(self) -> str:
        """The feed's shown state at the clock's time."""
        return self.feed.shown(self.clock())

    def settle(self) -> str:
        """Advance the feed to the clock's time, as the relay's tick does, then read it."""
        self.feed.advance(self.clock())
        return self.shown()

    def a_then_b_playing(self) -> tuple[NowRecord, NowRecord]:
        """A plays, then B starts a play of its own; B is followed."""
        first = self.accept(record(PLAYER_A, measured_at=self.clock()))
        self.clock.advance(5)
        second = self.accept(record(PLAYER_B, play_id="b-1", measured_at=self.clock()))
        return first, second


class FollowTest(FeedCase):
    def test_no_record_is_idle_and_follows_nothing(self) -> None:
        self.assertIsNone(self.feed.followed())
        self.assertEqual(self.shown(), "idle")

    def test_first_record_is_followed(self) -> None:
        first = self.accept(record())
        self.assertIs(self.feed.followed(), first)
        self.assertEqual(self.shown(), "playing")

    def test_heartbeat_from_b_never_takes_the_display_from_a(self) -> None:
        b_first = self.accept(record(PLAYER_B, play_id="b-1"))
        self.clock.advance(1)
        a_first = self.accept(record(PLAYER_A, measured_at=self.clock()))
        self.clock.advance(30)
        self.accept(heartbeat(b_first, 31))
        self.assertIs(self.feed.followed(), a_first)

    def test_heartbeat_from_the_followed_player_updates_its_record(self) -> None:
        first = self.accept(record())
        self.clock.advance(30)
        beat = self.accept(heartbeat(first, 30))
        self.assertIs(self.feed.followed(), beat)

    def test_new_play_on_b_takes_the_display(self) -> None:
        _, b_first = self.a_then_b_playing()
        self.assertIs(self.feed.followed(), b_first)

    def test_scrub_on_b_takes_the_display(self) -> None:
        b_first = self.accept(record(PLAYER_B, play_id="b-1"))
        self.clock.advance(1)
        self.accept(record(PLAYER_A, measured_at=self.clock()))
        self.clock.advance(30)
        scrub = self.accept(
            dataclasses.replace(heartbeat(b_first, 30), position_s=200.0)
        )
        self.assertIs(self.feed.followed(), scrub)

    def test_resume_on_b_takes_the_display(self) -> None:
        b_paused = self.accept(record(PLAYER_B, play_id="b-1", state="paused"))
        self.clock.advance(1)
        self.accept(record(PLAYER_A, measured_at=self.clock()))
        self.clock.advance(30)
        resumed = self.accept(dataclasses.replace(b_paused, state="playing"))
        self.assertIs(self.feed.followed(), resumed)


class HandOverTest(FeedCase):
    def test_a_stops_and_b_buffering_takes_over(self) -> None:
        self.accept(record(PLAYER_B, play_id="b-1"))
        self.clock.advance(1)
        a_first = self.accept(record(PLAYER_A, measured_at=self.clock()))
        self.clock.advance(30)
        b_buffering = self.accept(
            record(
                PLAYER_B,
                play_id="b-1",
                state="buffering",
                position_s=41.0,
                measured_at=self.clock(),
            )
        )
        self.accept(dataclasses.replace(a_first, state="stopped"))
        self.assertEqual(self.settle(), "playing")
        self.assertIs(self.feed.followed(), b_buffering)

    def test_shown_without_advance_never_hands_over(self) -> None:
        self.accept(record(PLAYER_B, play_id="b-1"))
        self.clock.advance(1)
        a_first = self.accept(record(PLAYER_A, measured_at=self.clock()))
        a_stopped = self.accept(dataclasses.replace(a_first, state="stopped"))
        self.assertEqual(self.shown(), "idle")
        self.assertEqual(self.shown(), "idle")
        self.assertIs(self.feed.followed(), a_stopped)
        self.assertEqual(self.settle(), "playing")
        self.assertIsNot(self.feed.followed(), a_stopped)

    def test_advance_on_an_empty_feed_follows_nothing(self) -> None:
        self.assertEqual(self.settle(), "idle")
        self.assertIsNone(self.feed.followed())

    def test_advance_leaves_a_live_followed_player(self) -> None:
        _, b_first = self.a_then_b_playing()
        self.assertEqual(self.settle(), "playing")
        self.assertIs(self.feed.followed(), b_first)

    def test_a_stops_and_b_still_playing_takes_over(self) -> None:
        b_first = self.accept(record(PLAYER_B, play_id="b-1"))
        self.clock.advance(1)
        a_first = self.accept(record(PLAYER_A, measured_at=self.clock()))
        self.clock.advance(30)
        b_beat = self.accept(heartbeat(b_first, 31))
        self.accept(dataclasses.replace(a_first, state="stopped"))
        self.assertEqual(self.settle(), "playing")
        self.assertIs(self.feed.followed(), b_beat)

    def test_a_gone_idle_hands_over_to_b(self) -> None:
        b_beat = self.accept(record(PLAYER_B, play_id="b-1"))
        self.clock.advance(1)
        self.accept(record(PLAYER_A, measured_at=self.clock()))
        # B keeps sending heartbeats, each under the stale bar, while A falls silent.
        for _ in range(5):
            self.clock.advance(IDLE_AFTER_S / 5)
            b_beat = self.accept(heartbeat(b_beat, IDLE_AFTER_S / 5))
        self.assertEqual(self.settle(), "playing")
        self.assertIs(self.feed.followed(), b_beat)

    def test_no_hand_over_to_a_stale_player(self) -> None:
        self.accept(record(PLAYER_B, play_id="b-1"))
        self.clock.advance(STALE_AFTER_S + 1)
        a_first = self.accept(record(PLAYER_A, measured_at=self.clock()))
        self.accept(dataclasses.replace(a_first, state="stopped"))
        self.assertEqual(self.settle(), "idle")
        followed = self.feed.followed()
        self.assertIsNotNone(followed)
        assert followed is not None
        self.assertEqual(followed.state, "stopped")

    def test_no_hand_over_to_a_paused_player(self) -> None:
        self.accept(record(PLAYER_B, play_id="b-1", state="paused"))
        self.clock.advance(1)
        a_first = self.accept(record(PLAYER_A, measured_at=self.clock()))
        self.accept(dataclasses.replace(a_first, state="stopped"))
        self.assertEqual(self.settle(), "idle")

    def test_hand_over_picks_the_newest_event(self) -> None:
        self.accept(record(PLAYER_B, play_id="b-1"))
        self.clock.advance(1)
        c_first = self.accept(record(PLAYER_C, play_id="c-1", measured_at=self.clock()))
        self.clock.advance(1)
        a_first = self.accept(record(PLAYER_A, measured_at=self.clock()))
        self.accept(dataclasses.replace(a_first, state="stopped"))
        self.assertEqual(self.settle(), "playing")
        self.assertIs(self.feed.followed(), c_first)


def numbered(count: int) -> list[PlayerKey]:
    """`count` invented players on one invented Mac."""
    return [
        PlayerKey(client="invented-mac", player=f"Player {n}") for n in range(count)
    ]


class ArrivalTest(FeedCase):
    """`arrival_of`: the relay time a player's newest record arrived, heartbeats included."""

    def test_each_record_moves_its_player_s_arrival(self) -> None:
        first = self.accept(record())
        start = self.clock()
        self.assertEqual(self.feed.arrival_of(PLAYER_A), start)
        self.clock.advance(30)
        self.accept(heartbeat(first, 30))
        self.assertEqual(self.feed.arrival_of(PLAYER_A), start + 30)
        self.clock.advance(5)
        self.accept(record(PLAYER_B, play_id="b-1"))
        self.assertEqual(self.feed.arrival_of(PLAYER_A), start + 30)
        self.assertEqual(self.feed.arrival_of(PLAYER_B), start + 35)


class BoundTest(FeedCase):
    """The feed holds at most `MAX_PLAYERS` players and forgets idle ones."""

    def test_the_bound_is_sixteen(self) -> None:
        self.assertEqual(rl_feed.MAX_PLAYERS, 16)

    def test_seventeen_players_leave_sixteen_without_the_oldest(self) -> None:
        players = numbered(rl_feed.MAX_PLAYERS + 1)
        for player in players:
            self.accept(record(player, measured_at=self.clock()))
            self.clock.advance(1)
        held = self.feed.players()
        self.assertEqual(len(held), rl_feed.MAX_PLAYERS)
        self.assertNotIn(players[0], held)
        self.assertEqual(held, frozenset(players[1:]))

    def test_the_followed_player_survives_the_bound(self) -> None:
        players = numbered(rl_feed.MAX_PLAYERS + 4)
        for player in players:
            self.accept(record(player, measured_at=self.clock()))
            self.clock.advance(1)
            followed = self.feed.followed()
            assert followed is not None
            self.assertEqual(followed.player, player)
            self.assertIn(player, self.feed.players())
            self.assertLessEqual(len(self.feed.players()), rl_feed.MAX_PLAYERS)

    def test_a_stopped_player_not_followed_is_dropped_on_advance(self) -> None:
        first, _ = self.a_then_b_playing()
        self.accept(
            dataclasses.replace(first, state="stopped", measured_at=self.clock())
        )
        self.assertIn(PLAYER_A, self.feed.players())
        self.settle()
        self.assertEqual(self.feed.players(), frozenset({PLAYER_B}))

    def test_a_silent_player_not_followed_is_dropped_once_idle(self) -> None:
        _, second = self.a_then_b_playing()
        # A arrived 5 s before B, so it goes idle 5 s before B's heartbeat would.
        self.clock.advance(IDLE_AFTER_S - 10)
        self.accept(heartbeat(second, IDLE_AFTER_S - 10))
        self.assertEqual(self.settle(), "playing")
        self.assertIn(PLAYER_A, self.feed.players())
        self.clock.advance(5)
        self.assertEqual(self.settle(), "playing")
        self.assertEqual(self.feed.players(), frozenset({PLAYER_B}))

    def test_an_idle_followed_player_is_kept(self) -> None:
        only = self.accept(record(PLAYER_A, measured_at=self.clock()))
        self.accept(dataclasses.replace(only, state="stopped"))
        self.assertEqual(self.settle(), "idle")
        self.assertEqual(self.feed.players(), frozenset({PLAYER_A}))


class ShownStateTest(FeedCase):
    def test_playing_is_stale_after_75_seconds_and_not_at_75(self) -> None:
        self.accept(record())
        self.clock.advance(STALE_AFTER_S)
        self.assertEqual(self.shown(), "playing")
        self.clock.advance(0.001)
        self.assertEqual(self.shown(), "stale")

    def test_buffering_goes_stale_too(self) -> None:
        self.accept(record(state="buffering"))
        self.assertEqual(self.shown(), "playing")
        self.clock.advance(STALE_AFTER_S + 1)
        self.assertEqual(self.shown(), "stale")

    def test_paused_is_never_stale_and_idle_at_300_seconds(self) -> None:
        self.accept(record(state="paused"))
        self.clock.advance(IDLE_AFTER_S - 1)
        self.assertEqual(self.shown(), "paused")
        self.clock.advance(1)
        self.assertEqual(self.shown(), "idle")
        self.clock.advance(600 - IDLE_AFTER_S)
        self.assertEqual(self.shown(), "idle")

    def test_playing_is_idle_at_300_seconds(self) -> None:
        self.accept(record())
        self.clock.advance(IDLE_AFTER_S)
        self.assertEqual(self.shown(), "idle")

    def test_stopped_is_idle_at_once(self) -> None:
        self.accept(record(state="stopped"))
        self.assertEqual(self.shown(), "idle")

    def test_age_is_read_from_the_relay_clock_not_measured_at(self) -> None:
        self.accept(record(measured_at=_rl_fixtures.CLOCK_START - 3600))
        self.assertEqual(self.shown(), "playing")


class PositionAtTest(unittest.TestCase):
    def test_playing_advances_at_its_rate(self) -> None:
        item = record(position_s=10.0, measured_at=100.0, rate=1.5)
        self.assertAlmostEqual(rl_feed.position_at(item, 120.0), 40.0)

    def test_buffering_advances(self) -> None:
        item = record(state="buffering", position_s=10.0, measured_at=100.0)
        self.assertAlmostEqual(rl_feed.position_at(item, 105.0), 15.0)

    def test_position_is_capped_at_the_duration(self) -> None:
        item = record(position_s=230.0, measured_at=100.0, rate=1.5, duration_s=240.0)
        self.assertEqual(rl_feed.position_at(item, 200.0), 240.0)

    def test_no_duration_means_no_cap(self) -> None:
        item = record(position_s=230.0, measured_at=100.0, duration_s=None)
        self.assertAlmostEqual(rl_feed.position_at(item, 200.0), 330.0)

    def test_a_clock_behind_measured_at_never_runs_backward(self) -> None:
        item = record(position_s=10.0, measured_at=100.0)
        self.assertEqual(rl_feed.position_at(item, 90.0), 10.0)

    def test_paused_and_stopped_hold_their_position(self) -> None:
        for state in ("paused", "stopped"):
            with self.subTest(state=state):
                item = record(state=state, position_s=10.0, measured_at=100.0)
                self.assertEqual(rl_feed.position_at(item, 200.0), 10.0)


class IsEventTest(unittest.TestCase):
    def test_a_first_record_is_an_event(self) -> None:
        self.assertTrue(rl_feed.is_event(None, record(state="paused")))

    def test_a_heartbeat_is_not(self) -> None:
        first = record(measured_at=100.0)
        self.assertFalse(rl_feed.is_event(first, heartbeat(first, 30)))

    def test_a_new_play_id_is(self) -> None:
        first = record(measured_at=100.0)
        self.assertTrue(
            rl_feed.is_event(first, dataclasses.replace(first, play_id="play-2"))
        )

    def test_a_change_into_playing_is_and_out_of_it_is_not(self) -> None:
        paused = record(state="paused", measured_at=100.0)
        playing = dataclasses.replace(paused, state="playing")
        self.assertTrue(rl_feed.is_event(paused, playing))
        self.assertFalse(rl_feed.is_event(playing, paused))

    def test_buffering_back_to_playing_is_an_event(self) -> None:
        buffering = record(state="buffering", measured_at=100.0)
        self.assertTrue(
            rl_feed.is_event(buffering, dataclasses.replace(buffering, state="playing"))
        )

    def test_a_jump_past_the_tolerance_is_a_scrub(self) -> None:
        first = record(position_s=10.0, measured_at=100.0)
        beat = heartbeat(first, 30)
        tolerance = rl_feed.SCRUB_TOLERANCE_S
        at_edge = dataclasses.replace(beat, position_s=beat.position_s + tolerance)
        past = dataclasses.replace(beat, position_s=beat.position_s - tolerance - 0.01)
        self.assertFalse(rl_feed.is_event(first, at_edge))
        self.assertTrue(rl_feed.is_event(first, past))


#: One accept step of a fuzzed feed: which player, its play, state, position, and a
#: clock advance before it arrives.
_ACCEPT = st.tuples(
    st.sampled_from((PLAYER_A, PLAYER_B, PLAYER_C)),
    st.sampled_from(("p-1", "p-2", None)),
    st.sampled_from(("playing", "paused", "buffering", "stopped")),
    st.floats(min_value=0, max_value=600, allow_nan=False),
    st.floats(min_value=0, max_value=400, allow_nan=False),
)
#: A bare clock advance, with no record arriving.
_TICK = st.floats(min_value=0, max_value=400, allow_nan=False)
_STEP = st.one_of(_ACCEPT, _TICK)
#: What each non-idle shown state requires of the followed record's own state.
_STATES_BEHIND: dict[str, frozenset[str]] = {
    "playing": frozenset({"playing", "buffering"}),
    "stale": frozenset({"playing", "buffering"}),
    "paused": frozenset({"paused"}),
}


class FeedPropertyTest(unittest.TestCase):
    def check(self, feed: rl_feed.Feed, now: float, accepted: list[NowRecord]) -> None:
        """Advance, then assert the shown state agrees with an accepted followed record."""
        feed.advance(now)
        shown = feed.shown(now)
        followed = feed.followed()
        if not accepted:
            self.assertIsNone(followed)
            self.assertEqual(shown, "idle")
            return
        self.assertTrue(any(followed is candidate for candidate in accepted))
        assert followed is not None
        if shown != "idle":
            self.assertIn(followed.state, _STATES_BEHIND[shown])

    @settings(max_examples=120, deadline=None)
    @given(st.lists(_STEP, max_size=14))
    def test_any_steps_show_a_state_behind_an_accepted_record(
        self, steps: list[tuple[PlayerKey, str | None, str, float, float] | float]
    ) -> None:
        clock = _rl_fixtures.FakeClock()
        feed = rl_feed.Feed(stale_after_s=STALE_AFTER_S, idle_after_s=IDLE_AFTER_S)
        accepted: list[NowRecord] = []
        self.check(feed, clock(), accepted)
        for step in steps:
            if isinstance(step, float):
                clock.advance(step)
            else:
                player, play_id, state, position_s, advance = step
                clock.advance(advance)
                item = record(
                    player,
                    play_id=play_id,
                    state=state,
                    position_s=position_s,
                    measured_at=clock(),
                )
                feed.accept(item, clock())
                accepted.append(item)
            self.check(feed, clock(), accepted)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
