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
import rl_feed
import rl_net
import rl_recent
import rl_relay
import rl_resources
import store_db
from ln_store_read import RecentAlbum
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
        response = connection.getresponse()
        if response.status == 200:
            # Every stream opens with the build id, before the current view.
            self.assertEqual(self.next_frame(response), self.build_frame())
        return response

    def build_frame(self) -> bytes:
        """The `build` frame this server's page files give, without its blank line."""
        build = rl_resources.build_id(self.static)
        return f'event: build\ndata: {{"id":"{build}"}}\n'.encode("ascii")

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
        self.assertEqual(
            self.view_of(self.next_frame(response)), {"state": "idle", "ended": False}
        )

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
        # Every test connection comes from 127.0.0.1, which no per-peer cap holds.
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

    def test_a_track_with_lyrics_still_has_its_artist(self) -> None:
        self.hold_artist(photo=JPEG.data, summary=SUMMARY)
        key = self.shown_key(self.track())
        track = self.relay.current_view().track
        assert track is not None
        self.assertEqual((track.artist, track.artist_panel), (True, False))
        self.assertEqual(self.read(f"/artist/{key}").json()["summary"], SUMMARY)
        photo = self.read(f"/artist-photo/{key}")
        self.assertEqual((photo.status, photo.body), (200, JPEG.data))

    def test_a_track_with_no_artist_record_has_no_artist(self) -> None:
        key = self.shown_key(self.track())
        track = self.relay.current_view().track
        assert track is not None
        self.assertFalse(track.artist)
        self.assertEqual(self.read(f"/artist/{key}").status, 404)
        self.assertEqual(self.read(f"/artist-photo/{key}").status, 404)


def recent(index: int, **changes: object) -> RecentAlbum:
    """An invented recent album, distinct per `index`, heard 720 seconds before the clock."""
    fields: dict[str, Any] = {
        "artist": fx.ARTIST,
        "album": f"{fx.ALBUM} {index}",
        "catalog_id": None,
        "file_path": None,
        "last_listened_at": int(_rl_fixtures.CLOCK_START) - 720 - index,
        "last_title": f"{fx.TITLE} {index}",
        **changes,
    }
    return RecentAlbum(**fields)


class RecentTest(fx.ServerCase):
    def test_recent_is_keys_newest_first_and_the_last_listen(self) -> None:
        self.recent_albums = (recent(0), recent(1))
        answer = self.read("/recent")
        self.assertEqual(answer.status, 200)
        self.assertEqual(answer.headers["content-type"], "application/json")
        self.assertEqual(answer.headers["cache-control"], "no-store")
        self.assertEqual(
            answer.json(),
            {"albums": [{"key": "k_0000000000000002"}, {"key": "k_0000000000000001"}],
             "last": {"title": f"{fx.TITLE} 0", "artist": fx.ARTIST,
                      "ago_seconds": 720}},
        )  # fmt: skip
        self.assertEqual(self.read("/recent").json(), answer.json())

    def test_no_path_or_catalog_id_leaves_in_recent(self) -> None:
        audio = self.track(art=PNG)
        catalog_id = "1700000123"
        self.recent_albums = (recent(0, file_path=str(audio), catalog_id=catalog_id),)
        answer = self.read("/recent")
        self.assertEqual(
            answer.json(),
            {"albums": [{"key": "k_0000000000000001"}],
             "last": {"title": f"{fx.TITLE} 0", "artist": fx.ARTIST,
                      "ago_seconds": 720}},
        )  # fmt: skip
        for leak in (str(audio), str(self.home), catalog_id):
            with self.subTest(leak=leak):
                self.assertNotIn(leak.encode("utf-8"), answer.body)

    def test_a_refusing_store_is_no_albums(self) -> None:
        self.recent_albums = store_db.StoreError("invented")
        answer = self.read("/recent")
        self.assertEqual((answer.status, answer.json()), (200, {"albums": []}))

    def test_a_cover_is_its_bytes_type_and_cache(self) -> None:
        self.recent_albums = (recent(0, file_path=str(self.track(art=PNG))),)
        (entry,) = self.read("/recent").json()["albums"]
        answer = self.read(f"/cover/{entry['key']}")
        self.assertEqual((answer.status, answer.body), (200, PNG.data))
        self.assertEqual(answer.headers["content-type"], "image/png")
        self.assertEqual(answer.headers["cache-control"], "private, max-age=86400")

    def test_an_unknown_key_or_no_cover_is_404(self) -> None:
        self.recent_albums = (recent(0, file_path=str(self.track())),)
        (entry,) = self.read("/recent").json()["albums"]
        for target in (
            f"/cover/{entry['key']}",
            "/cover/k_ffffffffffffffff",
            "/cover/",
        ):
            with self.subTest(target=target):
                self.assertEqual(self.read(target).status, 404)

    def test_a_cover_with_no_free_read_slot_is_503(self) -> None:
        # The relay sheds load as it does for one live page too many: 503, try later.
        self.recent_albums = (recent(0, file_path=str(self.track(art=PNG))),)
        (entry,) = self.read("/recent").json()["albums"]
        with mock.patch.object(
            self.recent, "cover", side_effect=rl_recent.CoversBusy()
        ):
            answer = self.read(f"/cover/{entry['key']}")
        self.assertEqual(answer.status, 503)

    def test_recent_within_the_ttl_shares_one_store_read(self) -> None:
        self.recent_albums = (recent(0),)
        with mock.patch.object(
            self, "read_recent", wraps=self.read_recent
        ) as read_recent:
            self.recent.read = read_recent
            first = self.read("/recent").json()
            self.assertEqual(self.read("/recent").json(), first)
        read_recent.assert_called_once()

    def test_a_cover_read_is_charged_to_the_request_s_peer(self) -> None:
        self.recent_albums = (recent(0, file_path=str(self.track(art=PNG))),)
        (entry,) = self.read("/recent").json()["albums"]
        with mock.patch.object(self.recent, "cover", return_value=PNG) as cover:
            self.read(f"/cover/{entry['key']}")
        cover.assert_called_once_with(entry["key"], peer=fx.HOME_PEER)

    def test_a_relay_given_no_table_reads_its_home_s_store(self) -> None:
        self.relay = rl_relay.Relay(
            feed=rl_feed.Feed(stale_after_s=75.0, idle_after_s=300.0),
            tracks=self.tracks, hub=self.hub, worker=None, clock=self.clock,
            end_tolerance_s=1.0,
        )  # fmt: skip
        self.server = self.start()
        answer = self.read("/recent")  # the temporary home holds no store yet
        self.assertEqual((answer.status, answer.json()), (200, {"albums": []}))
        self.assertEqual(self.read("/cover/k_0000000000000001").status, 404)

    def test_recent_is_refused_off_the_home_network(self) -> None:
        for target in ("/recent", "/cover/k_0000000000000001"):
            with self.subTest(target=target):
                self.assertEqual(self.read(target, peer=fx.OUTSIDE_PEER).status, 403)


class RetiredLayoutsTest(fx.ServerCase):
    def test_layouts_answers_404_like_any_unknown_path(self) -> None:
        answer = self.read("/layouts")
        self.assertEqual(answer.status, 404)
        self.assertEqual(self.log.getvalue().splitlines(), ["GET <other> 404"])


class NoLeakTest(StreamCase):
    def test_no_log_line_holds_a_name_path_token_or_key(self) -> None:
        audio = self.track(art=JPEG)
        key = self.shown_key(audio)
        response = self.open_stream()
        self.next_frame(response)
        self.recent_albums = (recent(0, file_path=str(audio)),)
        (entry,) = self.read("/recent").json()["albums"]
        for target in (f"/lyrics/{key}", f"/art/{key}", f"/artist/{key}",
                       f"/cover/{entry['key']}", "/live/" + quote(fx.TITLE),
                       "/?q=" + quote(fx.ARTIST)):  # fmt: skip
            self.read(target)
        self.submit(b'{"track_name": "Harbor Lights at Noon"}')
        self.submit(self.body(audio), token="wrong")
        log = self.log.getvalue()
        self.assertTrue(log)
        for leak in (fx.ARTIST, fx.TITLE, fx.ALBUM, str(self.home), "Harbor",
                     "Lanterns", self.token, key, entry["key"], "wrong"):  # fmt: skip
            with self.subTest(leak=leak):
                self.assertNotIn(leak, log)
        self.assertIn("GET recent 200", log)
        self.assertIn("GET cover 200", log)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
