"""In-memory tracking and formatting of recently seen relay clients.

`ClientRegistry` records each client name with the Unix epoch second of its most recent
`playing_now` submission or `GET /now` probe carrying `X-Listensmith-Client`. Header
values are sanitized to bounded ASCII identifier characters before recording.

Entry point assumptions: imported only, with `src/` on `sys.path` through `rl_libs`.
"""

from __future__ import annotations

import re
import threading
from datetime import datetime
from typing import Final

import rl_libs  # noqa: F401 - puts the store on sys.path
import store_report

#: Optional HTTP header a client may send on `GET /now` to announce itself.
CLIENT_HEADER: Final = "X-Listensmith-Client"
#: Maximum accepted length for `CLIENT_HEADER`.
MAX_CLIENT_LENGTH: Final = 64
#: Allowed characters for `CLIENT_HEADER`: ASCII letters, digits, hyphens, underscores.
_CLIENT_PATTERN: Final = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
#: Display text when the relay is reachable but has not seen any client yet.
NONE_YET: Final = "none yet"


def sanitize_header(raw: str | None) -> str | None:
    """Return `raw` trimmed when it is a valid client header value, else None."""
    if raw is None:
        return None
    cleaned = raw.strip()
    if not _CLIENT_PATTERN.fullmatch(cleaned):
        return None
    return cleaned


class ClientRegistry:
    """Thread-safe map of client name to last-seen Unix epoch seconds."""

    def __init__(self) -> None:
        """Start with no clients seen yet."""
        self._lock = threading.Lock()
        self._seen: dict[str, int] = {}

    def record(self, client: str, now: float) -> None:
        """Record `client` as seen at `now` (truncated to whole epoch seconds)."""
        with self._lock:
            self._seen[client] = int(now)

    def snapshot(self) -> dict[str, int]:
        """Return a shallow copy of the current client-to-timestamp map."""
        with self._lock:
            return dict(self._seen)


def format_clients_seen(raw: object, now: datetime) -> str | None:
    """Format a `/now` `clients_seen` mapping for `relay status`, or None if invalid.

    Entries are sorted by most recent timestamp descending, then client name ascending.
    An empty mapping formats as `"none yet"`.
    """
    if not isinstance(raw, dict):
        return None
    entries: list[tuple[str, int]] = [
        (client, timestamp)
        for client, timestamp in raw.items()
        if isinstance(client, str)
        and client
        and isinstance(timestamp, int)
        and not isinstance(timestamp, bool)
    ]
    if not entries:
        return NONE_YET
    entries.sort(key=lambda item: (-item[1], item[0]))
    return ", ".join(
        f"{client} ({store_report.shown_time(timestamp, now)})"
        for client, timestamp in entries
    )
