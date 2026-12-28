"""Counting on demand: plays built from pieces, corrected, then judged by the counting rule.

"Counted" is never stored. `plays` groups the indexed pieces of each play
(a play split by a long pause shares one play ID), sums their indexed time
heard, and judges it against the first piece's indexed length with `is_counted`. Changing
the rule therefore changes every view with nothing to migrate. The play's active correction
drops an ignored play and changes how an amended play's track reads; it never
changes heard time or length, which no amend may set, so a read never validates and
never fails because of an amend.

Entry point assumptions: imported only. The caller owns the connection. Conflicting
submissions never reach a play: `conflicts` rows are not in `listens`.
"""

from __future__ import annotations

import itertools
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, cast

import store_correct
import store_db

LONG_PLAY_MS: Final = 240_000  # four minutes
SHORT_TRACK_MS: Final = 30_000  # a track under 30 seconds
SHORT_TRACK_SHARE: Final = 0.9  # 90% heard
HALF: Final = 0.5

#: Every held piece, grouped by play, lowest piece first.
_PIECES: Final = """
SELECT submission_client, play_id, listened_at, heard_ms, length_ms, submission_id,
    payload_index
FROM listens ORDER BY submission_client, play_id, piece
"""

Listen = dict[str, object]
_Row = tuple[str, str, int, int | None, int | None, int, int]


@dataclass(frozen=True)
class Play:
    """One play: its pieces summed, its first piece's track as corrected, and its verdict."""

    submission_client: str
    play_id: str
    listened_at: int  # the first piece's: a play's start
    pieces: int
    heard_ms: int | None  # summed over pieces, or None when uncaptured
    length_ms: int | None
    track: Mapping[str, object]  # the first piece's track_metadata, corrected
    counted: bool  # computed now, never stored


def is_counted(heard_ms: int | None, length_ms: int | None) -> bool:
    """Counted at half the track or four minutes; under 30 seconds long, at 90% heard.

    When `heard_ms` is None (a foreign listen without duration played), return True.
    """
    if heard_ms is None:
        return True
    if length_ms is not None and length_ms < SHORT_TRACK_MS:
        return heard_ms >= SHORT_TRACK_SHARE * length_ms
    if length_ms is None:
        # No length captured (a missing field reads as not captured): the four-minute
        # bar is the only half of the rule that can be judged.
        return heard_ms >= LONG_PLAY_MS
    return heard_ms >= min(HALF * length_ms, LONG_PLAY_MS)


def in_range(listened_at: int, since: int | None, until: int | None) -> bool:
    """True when `since <= listened_at < until`, an absent bound being open."""
    return (since is None or listened_at >= since) and (
        until is None or listened_at < until
    )


class PieceReader:
    """Reads a play's first piece back from its submission, parsing each body once per call."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        """Read through `conn`, with an empty cache of parsed submission payloads."""
        self.conn = conn
        self.payloads: dict[int, list[Listen]] = {}

    def listen(self, submission_id: int, payload_index: int) -> Listen:
        """The listen at `payload_index` of submission `submission_id`."""
        if submission_id not in self.payloads:
            (body,) = self.conn.execute(
                "SELECT body FROM submissions WHERE id = ?", (submission_id,)
            ).fetchone()
            self.payloads[submission_id] = store_db.payload_of(body)
        return self.payloads[submission_id][payload_index]


def play_of(
    held: Sequence[_Row],
    track: Mapping[str, object],
    correction: store_correct.Correction | None,
) -> Play:
    """A play from its indexed pieces (lowest first) and its first piece's track_metadata."""
    client, play_id, listened_at, _, length, _, _ = held[0]
    if correction is not None:
        track = store_correct.apply_amend(
            track, cast(Mapping[str, object], correction.amend)
        )
    heard_parts = [row[3] for row in held if row[3] is not None]
    heard: int | None = sum(heard_parts) if heard_parts else None
    return Play(
        submission_client=client,
        play_id=play_id,
        listened_at=listened_at,
        pieces=len(held),
        heard_ms=heard,
        length_ms=length,
        track=track,
        counted=is_counted(heard, length),
    )


def plays(
    conn: sqlite3.Connection, *, since: int | None = None, until: int | None = None
) -> list[Play]:
    """Every play whose first piece starts in [since, until), corrected and counted now."""
    active = store_correct.active_corrections(conn)
    reader = PieceReader(conn)
    found = []
    rows = cast(list[_Row], conn.execute(_PIECES).fetchall())
    for key, group in itertools.groupby(rows, key=lambda row: (row[0], row[1])):
        held = list(group)
        correction = active.get(key)
        if not in_range(held[0][2], since, until) or (
            correction is not None and correction.kind == store_correct.IGNORE
        ):
            continue
        first = reader.listen(held[0][5], held[0][6])
        track = store_db.as_object(first["track_metadata"])
        found.append(play_of(held, track, correction))
    return sorted(found, key=lambda p: (p.listened_at, p.submission_client, p.play_id))
