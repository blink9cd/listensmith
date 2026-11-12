"""The relay's event hub: server-sent event frames, and one slot per live page (H6).

`frame_event` writes one SSE frame, `event: <name>` and the data as one line of compact,
ASCII-only JSON, so no value can break the frame with a newline of its own. `Hub` hands each
`/events` client a `Subscription` and copies every published frame to all of them.

A subscription holds only the newest frame, never a queue: every `now` event carries the
whole view, so a slow or sleeping tablet that misses three frames loses nothing by reading
only the last, and a stalled one can never grow the relay's memory. At most `MAX_CLIENTS`
subscriptions are held at once; the next `subscribe` answers None and the server answers
503. `Hub.close` closes every subscription and refuses new ones, so a server stopping ends
each stream at once instead of after its next keepalive.

`MAX_CLIENTS` and `KEEPALIVE_S` are read at call time, so a test can lower them.

Entry point assumptions: imported only; no side effects.
"""

from __future__ import annotations

import json
import threading
from typing import Final

#: The most live pages streaming at once; the next is refused with 503.
MAX_CLIENTS: Final = 16
#: How long a stream may stay quiet before a keepalive comment goes out, in seconds.
KEEPALIVE_S: Final = 15.0
#: The keepalive: an SSE comment line, which EventSource ignores.
KEEPALIVE_FRAME: Final = b": keepalive\n\n"
#: The characters that end an SSE line, which an event name must not hold.
_LINE_BREAKS: Final = frozenset("\r\n")


def frame_event(name: str, data: dict[str, object]) -> bytes:
    """One SSE frame: `event: <name>`, then `data: <json>` on one line, then a blank line.

    Raises ValueError for an empty name or one holding a line break, and for a NaN or
    infinite number, which JSON forbids and the page's `JSON.parse` would refuse.
    """
    if not name or _LINE_BREAKS & set(name):
        raise ValueError("an event name is one non-empty line")
    payload = json.dumps(data, separators=(",", ":"), allow_nan=False)
    return f"event: {name}\ndata: {payload}\n\n".encode("ascii")


class Subscription:
    """One live page's slot: the newest frame not yet read, until it is closed."""

    def __init__(self, hub: Hub) -> None:
        """An open slot on `hub`, holding no frame yet."""
        self._hub = hub
        self._ready = threading.Condition()
        self._frame: bytes | None = None
        self._closed = False

    @property
    def closed(self) -> bool:
        """Whether this slot was closed, by its stream or by the hub."""
        with self._ready:
            return self._closed

    def offer(self, frame: bytes) -> None:
        """Hold `frame` in place of any unread one, and wake a waiting reader."""
        with self._ready:
            if self._closed:
                return
            self._frame = frame
            self._ready.notify_all()

    def next_frame(self, timeout_s: float) -> bytes | None:
        """The newest unread frame, waiting at most `timeout_s`; None on timeout or close."""
        with self._ready:
            self._ready.wait_for(
                lambda: self._frame is not None or self._closed, timeout=timeout_s
            )
            frame, self._frame = self._frame, None
            return None if self._closed else frame

    def close(self) -> None:
        """Give the slot back and wake a waiting reader; a second close does nothing."""
        with self._ready:
            self._closed = True
            self._frame = None
            self._ready.notify_all()
        self._hub.release(self)


class Hub:
    """Every open `Subscription`, and the one call that publishes to them all."""

    def __init__(self) -> None:
        """An open hub with no subscriptions."""
        self._lock = threading.Lock()
        self._subscriptions: set[Subscription] = set()
        self._closed = False

    @property
    def count(self) -> int:
        """How many subscriptions are open."""
        with self._lock:
            return len(self._subscriptions)

    def subscribe(self) -> Subscription | None:
        """A new slot, or None when `MAX_CLIENTS` are open or the hub is closed."""
        with self._lock:
            if self._closed or len(self._subscriptions) >= MAX_CLIENTS:
                return None
            subscription = Subscription(self)
            self._subscriptions.add(subscription)
            return subscription

    def release(self, subscription: Subscription) -> None:
        """Forget `subscription`, so its place is free; called by its `close`."""
        with self._lock:
            self._subscriptions.discard(subscription)

    def publish(self, frame: bytes) -> None:
        """Hand `frame` to every open subscription."""
        with self._lock:
            subscriptions = list(self._subscriptions)
        for subscription in subscriptions:
            subscription.offer(frame)

    def close(self) -> None:
        """Close every subscription and refuse any new one; a second close does nothing."""
        with self._lock:
            self._closed = True
            subscriptions = list(self._subscriptions)
        for subscription in subscriptions:
            subscription.close()
