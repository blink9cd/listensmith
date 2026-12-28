"""The cache's failed lookups, and the causes that name them to the Monitor's Acknowledge.

Every failed lookup is read, whether or not its retry time has come, since an acknowledged
row must know the ones that will come due later from new ones. A lookup's cause is its kind,
a hash of its key, and a hash of why it failed. The time it failed is left out, so a retry
that fails alike keeps its cause; one that failed, succeeded, and fails again is told apart
only because no answer between named it. A cause never holds an artist's name.

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Sequence
from typing import Final

import ln_album_cache
import ln_cache
import ln_song_cache

#: The most causes one group of lookups sends. Past it the newest are named, and the last
#: cause stands for all the older ones together: any change among those is told as new, so a
#: new failure is never hidden, though a settled old one may then bring a row back.
MAX_CAUSES: Final = 500
#: Later than every retry time: the largest integer SQLite holds.
_EVER: Final = 2**63 - 1
#: The hex digits kept of a hash: enough that two lookups never share a key's, and that two
#: reasons one lookup gives do not share theirs.
_KEY_DIGITS: Final = 16
_REASON_DIGITS: Final = 8


def rows(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Every failed artist, cover, album, and song, due or not."""
    failed = conn.execute(ln_cache.DUE_FAILURES, {"now": _EVER}).fetchall()
    failed += ln_album_cache.due_rows(conn, _EVER)
    failed += ln_song_cache.due_rows(conn, _EVER)
    return failed


def is_due(row: sqlite3.Row, now: int) -> bool:
    """Whether `row`'s retry time has come, by the rule of `ln_cache.DUE_FAILURES`."""
    return row["retry_at"] is None or int(row["retry_at"]) <= now


def _digest(text: str, digits: int) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:digits]


def _cause(row: sqlite3.Row) -> str:
    """What names the failed lookup `row`."""
    key = _digest(str(row["key"]), _KEY_DIGITS)
    return f"{row['kind']} {key} {_digest(str(row['reason']), _REASON_DIGITS)}"


def causes(group: Sequence[sqlite3.Row]) -> tuple[str, ...]:
    """The cause of each lookup in `group`, the newest failure first, at most `MAX_CAUSES`."""
    newest_first = sorted(
        group, key=lambda row: (-int(row["fetched_at"]), row["kind"], row["key"])
    )
    named = [_cause(row) for row in newest_first]
    if len(named) <= MAX_CAUSES:
        return tuple(named)
    older = sorted(named[MAX_CAUSES - 1 :])
    together = f"{len(older)} older {_digest(' '.join(older), _KEY_DIGITS)}"
    return (*named[: MAX_CAUSES - 1], together)
