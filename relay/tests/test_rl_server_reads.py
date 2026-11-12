"""Tests for rl_server's read routes: the event stream and a shown track's resources.

The server runs on a thread bound to 127.0.0.1; each read arrives from an injected
home-network peer and names the relay by its invented `.local` name.
"""

from __future__ import annotations

import http.client
import json
import time
import unittest
from collections.abc import Callable
from typing import Any
from urllib.parse import quote
from unittest import mock

import _rl_fixtures
import _rl_server_fixtures as fx
import ln_cache
import ln_names
import rl_events
import rl_net
import rl_resources
import rl_serving
from rl_types import Art

JPEG = Art(_rl_fixtures.tiny_jpeg(), "image/jpeg")
PNG = Art(_rl_fixtures.tiny_png(), "image/png")
SUMMARY = "An invented band from an invented harbor town."
PAGE = "https://en.wikipedia.org/wiki/The_Paper_Lanterns_(invented)"
AUTHOR = "An Invented Photographer"
SOURCE = "https://commons.wikimedia.org/wiki/File:Invented_lanterns.jpg"


class StreamCase(fx.ServerCase):
    def open_stream(self) -> http.client.HTTPResponse:
        """A GET of /events from a home peer; the answer, its headers read."""
        self.as_peer(fx.HOME_PEER)
        connection = self.connect()
        connection.putrequest("GET", "/events", skip_host=True)
        connection.putheader("Host", f"{fx.LOCAL}:{self.port}")
        connection.endheaders()
        return connection.getresponse()

    def next_frame(self, response: http.client.HTTPResponse) -> bytes:
        """The next whole frame on the stream: its lines up to the blank one."""
        lines: list[bytes] = []
        while True:
            line = response.readline()
            if line in (b"\n", b""):
                return b"".join(lines)
            lines.append(line)

    def view_of(self, frame: bytes) -> dict[str, Any]:
        head, data = frame.decode("utf-8").splitlines()
        self.assertEqual(head, "event: now")
        return dict(json.loads(data[len("data: ") :]))


class EventsTest(StreamCase):
    def test_the_current_view_arrives_at_once(self) -> None:
        response = self.open_stream()
        self.assertEqual(response.status, 200)
        self.assertEqual(response.getheader("Content-Type"), "text/event-stream")
        self.assertEqual(response.getheader("Cache-Control"), "no-store")
        self.assertEqual(self.view_of(self.next_frame(response)), {"state": "idle"})

    def test_a_now_event_arrives_after_a_submit(self) -> None:
        response = self.open_stream()
        self.next_frame(response)
        audio = self.track()
        self.assertEqual(self.submit(self.body(audio)).status, 200)
        view = self.view_of(self.next_frame(response))
        self.assertEqual(view["state"], "playing")
        self.assertEqual((view["key"], view["lyrics"]), ("k_0000000000000001", "timed"))
        self.assertEqual(view["track"]["title"], fx.TITLE)

    def test_a_keepalive_follows_a_quiet_spell(self) -> None:
        with mock.patch.object(rl_events, "KEEPALIVE_S", 0.05):
            response = self.open_stream()
            self.next_frame(response)
            self.assertEqual(self.next_frame(response), b": keepalive\n")

    def test_the_seventeenth_client_is_503(self) -> None:
        # Every test connection comes from 127.0.0.1, so the per-peer cap is lifted here.
        with mock.patch.object(rl_serving, "MAX_PER_PEER", rl_events.MAX_CLIENTS + 1):
            self.server = self.start()
        streams = [self.open_stream() for _ in range(rl_events.MAX_CLIENTS)]
        for response in streams:
            self.assertEqual(response.status, 200)
            self.next_frame(response)
        refused = self.open_stream()
        self.assertEqual(refused.status, 503)
        self.assertEqual(json.loads(refused.read())["error"], "too many live pages")

    def test_a_client_that_goes_frees_its_place(self) -> None:
        with (
            mock.patch.object(rl_events, "MAX_CLIENTS", 1),
            mock.patch.object(rl_events, "KEEPALIVE_S", 0.02),
        ):
            first = self.open_stream()
            self.next_frame(first)
            first.close()
            self.assertTrue(self.wait_until(lambda: self.hub.count == 0))
            second = self.open_stream()
            self.assertEqual(second.status, 200)

    def test_a_closed_hub_ends_the_stream(self) -> None:
        response = self.open_stream()
        self.next_frame(response)
        self.hub.close()
        self.assertEqual(response.readline(), b"")

    def test_the_stream_is_refused_off_the_home_network(self) -> None:
        self.assertEqual(self.read("/events", peer=fx.OUTSIDE_PEER).status, 403)

    def wait_until(self, condition: Callable[[], bool]) -> bool:
        deadline = time.monotonic() + fx.TIMEOUT_S
        while not condition():
            if time.monotonic() > deadline:
                return False
            time.sleep(0.01)
        return True


class CrossSiteTest(StreamCase):
    """Another site's page cannot read, and so cannot hold the stream's places."""

    def read_with(self, target: str = "/", **headers: str) -> fx.Response:
        self.as_peer(fx.HOME_PEER)
        return self.call("GET", target, host=f"{fx.LOCAL}:{self.port}", headers=headers)

    def test_a_cross_site_fetch_is_403(self) -> None:
        for target in ("/", "/events", "/live/live.css"):
            with self.subTest(target=target):
                answer = self.read_with(target, **{"Sec-Fetch-Site": "cross-site"})
                self.assertEqual(answer.status, 403)
                self.assertEqual(answer.json()["error"], rl_net.CROSS_SITE_READ)
        self.assertEqual(self.hub.count, 0)

    def test_an_origin_not_the_relay_is_403(self) -> None:
        for origin in ("http://rebind.invalid", f"http://{fx.LOCAL}:1", "null"):
            with self.subTest(origin=origin):
                self.assertEqual(self.read_with(Origin=origin).status, 403)

    def test_the_relay_s_own_page_and_a_direct_load_are_allowed(self) -> None:
        own = f"http://{fx.LOCAL}:{self.port}"
        for headers in (
            {},
            {"Sec-Fetch-Site": "same-origin"},
            {"Sec-Fetch-Site": "none"},
            {"Origin": own},
            {"Sec-Fetch-Site": "same-origin", "Origin": own},
        ):
            with self.subTest(headers=headers):
                self.assertEqual(self.read_with(**headers).status, 200)


class LyricsTest(fx.ServerCase):
    def test_timed_lyrics_carry_lines_and_words(self) -> None:
        key = self.shown_key(self.track())
        answer = self.read(f"/lyrics/{key}")
        self.assertEqual(answer.status, 200)
        self.assertEqual(answer.headers["content-type"], "application/json")
        self.assertEqual(
            answer.json(),
            {
                "kind": "timed",
                "lines": [
                    {"ms": 12000, "text": "Lanterns low",
                     "words": [{"ms": 12000, "text": "Lanterns"},
                               {"ms": 12600, "text": "low"}]},
                    {"ms": 15500, "text": "Harbor lights", "words": []},
                ],
            },
        )  # fmt: skip

    def test_two_requests_reuse_one_encoding(self) -> None:
        # Regression: the JSON was encoded on every request, so many home peers could
        # each force a fresh encode of the largest answer the caps allow.
        key = self.shown_key(self.track())
        with mock.patch.object(
            rl_resources, "line_json", wraps=rl_resources.line_json
        ) as encode_line:
            first, second = self.read(f"/lyrics/{key}"), self.read(f"/lyrics/{key}")
        self.assertEqual(encode_line.call_count, len(first.json()["lines"]))
        self.assertEqual(first.json(), second.json())
        self.assertEqual(first.json()["kind"], "timed")
        self.assertEqual(second.headers["cache-control"], "no-store")

    def test_untimed_lyrics_are_the_text(self) -> None:
        audio = self.track(lrc=False)
        audio.with_suffix(".txt").write_text(
            "Lanterns low\nHarbor lights\n", encoding="utf-8", newline="\n"
        )
        answer = self.read(f"/lyrics/{self.shown_key(audio)}")
        self.assertEqual(answer.json()["kind"], "untimed")
        self.assertIn("Harbor lights", answer.json()["text"])

    def test_no_lyrics_is_none(self) -> None:
        answer = self.read(f"/lyrics/{self.shown_key(self.track(lrc=False))}")
        self.assertEqual(answer.json(), {"kind": "none"})

    def test_an_unknown_key_is_404(self) -> None:
        for route in ("lyrics", "art", "artist", "artist-photo"):
            with self.subTest(route=route):
                self.assertEqual(self.read(f"/{route}/k_ffffffffffffffff").status, 404)
                self.assertEqual(self.read(f"/{route}/").status, 404)


class ArtTest(fx.ServerCase):
    def test_the_art_is_its_bytes_and_type(self) -> None:
        for art in (JPEG, PNG):
            with self.subTest(content_type=art.content_type):
                name = art.content_type.replace("/", "-")
                key = self.shown_key(self.track(art=art, name=name))
                answer = self.read(f"/art/{key}")
                self.assertEqual(answer.status, 200)
                self.assertEqual(answer.body, art.data)
                self.assertEqual(answer.headers["content-type"], art.content_type)
                self.assertEqual(
                    answer.headers["cache-control"], "private, max-age=86400"
                )

    def test_no_art_is_404(self) -> None:
        self.assertEqual(self.read(f"/art/{self.shown_key(self.track())}").status, 404)


class ArtistTest(fx.ServerCase):
    def hold_artist(self, *, photo: bytes | None = None, **fields: object) -> None:
        if photo is not None:
            self.paths.photos.mkdir(parents=True, exist_ok=True)
            (self.paths.photos / "lanterns.img").write_bytes(photo)
            fields.update(photo_file="lanterns.img")
        conn = ln_cache.open_cache(self.paths.cache_db)
        try:
            ln_cache.put_artist(
                conn, key=ln_names.artist_key(fx.ARTIST), name=fx.ARTIST,
                state="sure", now=1793000000, **fields,
            )  # fmt: skip
        finally:
            conn.close()

    def test_the_panel_is_the_summary_page_and_credit(self) -> None:
        self.hold_artist(
            photo=JPEG.data, summary=SUMMARY, page_url=PAGE, photo_author=AUTHOR,
            photo_license="CC BY-SA 4.0", photo_source=SOURCE,
        )  # fmt: skip
        key = self.shown_key(self.track(lrc=False))
        answer = self.read(f"/artist/{key}")
        self.assertEqual(answer.status, 200)
        self.assertEqual(
            answer.json(),
            {"name": fx.ARTIST, "summary": SUMMARY, "page_url": PAGE, "photo": True,
             "credit": {"author": AUTHOR, "license": "CC BY-SA 4.0",
                        "source_url": SOURCE}},
        )  # fmt: skip
        photo = self.read(f"/artist-photo/{key}")
        self.assertEqual((photo.status, photo.body), (200, JPEG.data))
        self.assertEqual(photo.headers["content-type"], "image/jpeg")
        self.assertEqual(photo.headers["cache-control"], "private, max-age=86400")

    def test_a_summary_alone_has_no_photo_or_credit(self) -> None:
        self.hold_artist(summary=SUMMARY)
        key = self.shown_key(self.track(lrc=False))
        self.assertEqual(
            self.read(f"/artist/{key}").json(),
            {"name": fx.ARTIST, "summary": SUMMARY, "page_url": None, "photo": False,
             "credit": None},
        )  # fmt: skip
        self.assertEqual(self.read(f"/artist-photo/{key}").status, 404)

    def test_a_photo_that_is_not_an_image_is_404(self) -> None:
        self.hold_artist(photo=b"invented, not an image")
        key = self.shown_key(self.track(lrc=False))
        self.assertEqual(self.read(f"/artist-photo/{key}").status, 404)

    def test_a_track_with_lyrics_or_no_panel_has_no_artist(self) -> None:
        self.hold_artist(summary=SUMMARY)
        key = self.shown_key(self.track())
        self.assertEqual(self.read(f"/artist/{key}").status, 404)


class NoLeakTest(StreamCase):
    def test_no_log_line_holds_a_name_path_token_or_key(self) -> None:
        audio = self.track(art=JPEG)
        key = self.shown_key(audio)
        response = self.open_stream()
        self.next_frame(response)
        for target in (f"/lyrics/{key}", f"/art/{key}", f"/artist/{key}",
                       "/live/" + quote(fx.TITLE), "/?q=" + quote(fx.ARTIST)):  # fmt: skip
            self.read(target)
        self.submit(b'{"track_name": "Harbor Lights at Noon"}')
        self.submit(self.body(audio), token="wrong")
        log = self.log.getvalue()
        self.assertTrue(log)
        for leak in (fx.ARTIST, fx.TITLE, fx.ALBUM, str(self.home), "Harbor",
                     "Lanterns", self.token, key, "wrong"):  # fmt: skip
            with self.subTest(leak=leak):
                self.assertNotIn(leak, log)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
