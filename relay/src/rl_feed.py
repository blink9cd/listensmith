"""The relay's feed state: which player the pages follow, and what state they show.

A pure state machine: no threads, no I/O and no clock of its own. The caller hands every
record in with the relay's time of arrival, and asks for the shown state at the relay's
time, so the Mac's clock (`measured_at`) and the relay's never mix: `measured_at` is read
only to predict a record's position, never to age it.

Entry point assumptions: imported only, with `src/` on `sys.path`; no side effects.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from rl_types import NowRecord, PlayerKey, ShownState

#: How far a position may sit from where the previous record predicts before it counts as
#: a scrub, in seconds.
SCRUB_TOLERANCE_S: Final = 1.5
#: The states whose position runs forward with time; both show as playing.
_RUNNING: Final = frozenset({"playing", "buffering"})
#: The record state that ends a track wherever its position stands.
STOPPED: Final = "stopped"
#: The most players the feed holds; past it the oldest by event order is dropped,
#: never the followed one. Read at call time, so a test can change it.
MAX_PLAYERS: Final = 16


def position_at(record: NowRecord, now: float) -> float:
    """Where `record`'s play is at `now`, read on the same clock as `measured_at`.

    A playing or buffering record runs forward at its rate, capped at the duration when it
    is known; a clock behind `measured_at` never runs it backward. Any other state holds.
    """
    if record.state not in _RUNNING:
        return record.position_s
    position = record.position_s + max(0.0, now - record.measured_at) * record.rate
    if record.duration_s is None:
        return position
    return min(position, record.duration_s)


def is_ended(record: NowRecord, position_s: float, tolerance_s: float) -> bool:
    """Whether `record`'s track has ended with its play at `position_s`.

    Only the player decides: its state is `stopped`, or the duration is known and the
    position has come within `tolerance_s` of it. Lyrics never take part.
    """
    # A stopped track is over by the player's word. The feed shows a stopped record as idle,
    # so the relay serves no track to mark; the branch keeps the rule whole for any caller.
    if record.state == STOPPED:
        return True
    if record.duration_s is None:
        return False
    return position_s >= record.duration_s - tolerance_s


def seconds_to_end(
    record: NowRecord, position_s: float, tolerance_s: float
) -> float | None:
    """How long, on the record's clock, until `is_ended` turns true from `position_s`.

    None when it already holds, when the duration is unknown, or when the position does
    not run (paused or stopped), since then it never turns true by itself.
    """
    if record.state not in _RUNNING or record.duration_s is None:
        return None
    if is_ended(record, position_s, tolerance_s):
        return None
    return (record.duration_s - tolerance_s - position_s) / record.rate


def is_event(previous: NowRecord | None, record: NowRecord) -> bool:
    """Whether `record` takes the display: a first record, a new play, a resume or a scrub."""
    if previous is None or record.play_id != previous.play_id:
        return True
    if record.state == "playing" and previous.state != "playing":
        return True
    predicted = position_at(previous, record.measured_at)
    return abs(record.position_s - predicted) > SCRUB_TOLERANCE_S


@dataclass(frozen=True)
class _Seen:
    """A player's newest record, when it arrived, and the order of its newest event."""

    record: NowRecord
    arrival: float
    event_order: int


class Feed:
    """The newest record of each player, and which one the pages follow."""

    def __init__(self, *, stale_after_s: float, idle_after_s: float) -> None:
        """An empty feed: nothing followed, so idle until the first record arrives."""
        self._stale_after_s = stale_after_s
        self._idle_after_s = idle_after_s
        self._seen: dict[PlayerKey, _Seen] = {}
        self._followed: PlayerKey | None = None
        self._events = 0

    def accept(self, record: NowRecord, now: float) -> None:
        """Keep `record` as its player's newest, arrived at relay time `now`.

        An event from any player makes that player the followed one; a heartbeat updates
        its player's record and leaves the display where it is.
        """
        before = self._seen.get(record.player)
        if before is not None and not is_event(before.record, record):
            self._seen[record.player] = _Seen(record, now, before.event_order)
            return
        self._events += 1
        self._seen[record.player] = _Seen(record, now, self._events)
        self._followed = record.player
        self._drop_past_bound()

    def advance(self, now: float) -> None:
        """Settle the followed player at relay time `now`; the only call that hands over.

        A followed player gone idle (stopped, or silent for `idle_after_s`) hands over to
        the player with the newest event that still shows as playing, if there is one.
        Every other idle player is then forgotten: a later record of its starts over.
        Callers call `advance(now)` once per tick, then read `shown(now)` and `followed()`.
        """
        if self._followed is None:
            return
        if self._state_of(self._seen[self._followed], now) == "idle":
            successor = self._successor(now)
            if successor is not None:
                self._followed = successor
        self._drop_idle(now)

    def players(self) -> frozenset[PlayerKey]:
        """Every player the feed still holds; the followed one is always among them."""
        return frozenset(self._seen)

    def arrival_of(self, player: PlayerKey) -> float:
        """The relay time `player`'s newest record arrived; KeyError if it is not held."""
        return self._seen[player].arrival

    def followed(self) -> NowRecord | None:
        """The followed player's newest record, or None before any record arrives.

        A pure read: call `advance(now)` first, so a hand-over due at `now` has happened.
        """
        if self._followed is None:
            return None
        return self._seen[self._followed].record

    def shown(self, now: float) -> ShownState:
        """What the pages show at relay time `now` for the followed player.

        A pure computation that never hands over: call `advance(now)` first, then this.
        """
        if self._followed is None:
            return "idle"
        return self._state_of(self._seen[self._followed], now)

    def _state_of(self, seen: _Seen, now: float) -> ShownState:
        """One player's shown state at `now`, aged on the relay's clock."""
        age = now - seen.arrival
        if seen.record.state == "stopped" or age >= self._idle_after_s:
            return "idle"
        if seen.record.state == "paused":
            return "paused"
        return "stale" if age > self._stale_after_s else "playing"

    def _successor(self, now: float) -> PlayerKey | None:
        """The player with the newest event whose record is playing or buffering, not stale."""
        # Shown "playing" is exactly a playing or buffering record that is neither stale nor
        # idle, so the idle followed player never qualifies.
        candidates = [
            seen
            for seen in self._seen.values()
            if self._state_of(seen, now) == "playing"
        ]
        if not candidates:
            return None
        return max(candidates, key=lambda seen: seen.event_order).record.player

    def _drop_idle(self, now: float) -> None:
        """Forget every player but the followed one whose state at `now` is idle."""
        self._seen = {
            player: seen
            for player, seen in self._seen.items()
            if player == self._followed or self._state_of(seen, now) != "idle"
        }

    def _drop_past_bound(self) -> None:
        """Forget the oldest players by event order past `MAX_PLAYERS`, never the followed."""
        while len(self._seen) > MAX_PLAYERS:
            oldest = min(
                (
                    seen
                    for seen in self._seen.values()
                    if seen.record.player != self._followed
                ),
                key=lambda seen: seen.event_order,
            )
            del self._seen[oldest.record.player]
