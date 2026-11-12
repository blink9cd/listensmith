"""Tests for rl_events: SSE framing, and a hub whose subscribers keep only the newest frame."""

from __future__ import annotations

import json
import threading
import unittest
from unittest import mock

import _rl_fixtures  # noqa: F401 - the tripwire, first
import rl_events

#: How long a test waits for a frame another thread publishes.
WAIT_S = 5.0


class FrameTest(unittest.TestCase):
    def test_an_event_is_its_name_and_one_line_of_json(self) -> None:
        frame = rl_events.frame_event("now", {"state": "idle"})
        self.assertEqual(frame, b'event: now\ndata: {"state":"idle"}\n\n')

    def test_text_with_newlines_stays_on_one_data_line(self) -> None:
        frame = rl_events.frame_event("now", {"title": "Lanterns\nlow é"})
        lines = frame.decode("ascii").split("\n")
        self.assertEqual(lines[0], "event: now")
        self.assertTrue(lines[1].startswith("data: "))
        self.assertEqual(lines[2:], ["", ""])
        self.assertEqual(
            json.loads(lines[1][len("data: ") :]), {"title": "Lanterns\nlow é"}
        )

    def test_a_name_with_a_line_break_is_refused(self) -> None:
        for name in ("now\ndata: x", "now\r", ""):
            with self.subTest(name=name), self.assertRaises(ValueError):
                rl_events.frame_event(name, {})

    def test_a_non_finite_number_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            rl_events.frame_event("now", {"position_seconds": float("nan")})

    def test_the_keepalive_is_a_comment(self) -> None:
        self.assertEqual(rl_events.KEEPALIVE_FRAME, b": keepalive\n\n")
        self.assertEqual(rl_events.KEEPALIVE_S, 15.0)
        self.assertEqual(rl_events.MAX_CLIENTS, 16)


class HubTest(unittest.TestCase):
    def setUp(self) -> None:
        self.hub = rl_events.Hub()

    def test_a_published_frame_reaches_every_subscription(self) -> None:
        first, second = self.hub.subscribe(), self.hub.subscribe()
        assert first is not None and second is not None
        self.hub.publish(b"one")
        self.assertEqual(first.next_frame(0), b"one")
        self.assertEqual(second.next_frame(0), b"one")

    def test_only_the_newest_frame_is_held(self) -> None:
        subscription = self.hub.subscribe()
        assert subscription is not None
        for frame in (b"one", b"two", b"three"):
            self.hub.publish(frame)
        self.assertEqual(subscription.next_frame(0), b"three")
        self.assertIsNone(subscription.next_frame(0))

    def test_no_frame_before_the_timeout_is_none(self) -> None:
        subscription = self.hub.subscribe()
        assert subscription is not None
        self.assertIsNone(subscription.next_frame(0.01))

    def test_a_waiting_subscription_wakes_on_publish(self) -> None:
        subscription = self.hub.subscribe()
        assert subscription is not None
        got: list[bytes | None] = []
        reader = threading.Thread(
            target=lambda: got.append(subscription.next_frame(WAIT_S))
        )
        reader.start()
        self.hub.publish(b"woken")
        reader.join(WAIT_S)
        self.assertEqual(got, [b"woken"])

    def test_past_max_clients_subscribe_is_none(self) -> None:
        held = [self.hub.subscribe() for _ in range(rl_events.MAX_CLIENTS)]
        self.assertNotIn(None, held)
        self.assertIsNone(self.hub.subscribe())
        self.assertEqual(self.hub.count, rl_events.MAX_CLIENTS)

    def test_a_closed_subscription_frees_its_place(self) -> None:
        with mock.patch.object(rl_events, "MAX_CLIENTS", 1):
            first = self.hub.subscribe()
            assert first is not None
            self.assertIsNone(self.hub.subscribe())
            first.close()
            first.close()  # a second close changes nothing
            self.assertIsNotNone(self.hub.subscribe())

    def test_a_closed_subscription_gets_no_frames(self) -> None:
        subscription = self.hub.subscribe()
        assert subscription is not None
        subscription.close()
        self.hub.publish(b"late")
        self.assertIsNone(subscription.next_frame(0))
        self.assertTrue(subscription.closed)

    def test_an_offer_to_a_closed_subscription_is_dropped(self) -> None:
        subscription = self.hub.subscribe()
        assert subscription is not None
        subscription.close()
        subscription.offer(b"raced")  # a publish that took its list before the close
        self.assertIsNone(subscription.next_frame(0))

    def test_closing_the_hub_closes_and_wakes_every_subscription(self) -> None:
        subscription = self.hub.subscribe()
        assert subscription is not None
        got: list[bytes | None] = [b"unset"]
        reader = threading.Thread(
            target=lambda: got.__setitem__(0, subscription.next_frame(WAIT_S))
        )
        reader.start()
        self.hub.close()
        reader.join(WAIT_S)
        self.assertFalse(reader.is_alive())
        self.assertEqual(got, [None])
        self.assertTrue(subscription.closed)
        self.assertIsNone(self.hub.subscribe())
        self.assertEqual(self.hub.count, 0)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
