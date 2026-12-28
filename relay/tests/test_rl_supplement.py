"""Tests for rl_supplement and POST /1/now-playing-supplement."""

from __future__ import annotations

import email.message
import io
import json
import secrets
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import relay  # noqa: E402, F401 - puts relay/src and siblings on sys.path
import _relay_fuzz_profile  # noqa: E402, F401 - deterministic profile before @given
import _rl_fixtures  # noqa: E402
from hypothesis import given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402
import ln_paths  # noqa: E402
import ln_read  # noqa: E402
import ln_song_read  # noqa: E402
import rl_events  # noqa: E402
import rl_feed  # noqa: E402
import rl_relay  # noqa: E402
import rl_routes  # noqa: E402
import rl_server  # noqa: E402
import rl_supplement  # noqa: E402
import rl_tracks  # noqa: E402
from rl_types import (  # noqa: E402
    Line,
    NowRecord,
    PlayerKey,
    TimedLyrics,
    UntimedLyrics,
    Word,
)

P1 = "b7e6d5c4-3b2a-4190-8f7e-6d5c4b3a2918"
P2 = "a1b2c3d4-e5f6-4789-8abc-def012345678"
P3 = "11111111-2222-4333-8444-555555555555"
P4 = "22222222-3333-4444-8555-666666666666"


def _podcast(
    *,
    play_id: str | None = P1,
    state: str = "playing",
    title: str = "Episode 42: Tides",
    catalog_id: str | None = None,
    measured_at: float = 100.0,
) -> NowRecord:
    return replace(
        _rl_fixtures.now_record(),
        player=PlayerKey("listensmith-podcasts", "Apple Podcasts"),
        play_id=play_id,
        state=state,
        measured_at=measured_at,
        artist="Harbor Radio",
        title=title,
        album="Harbor Radio",
        media_type="podcast",
        file_path=None,
        catalog_id=catalog_id or f"ep-{play_id or 'none'}",
        catalog_provider="apple_podcasts",
    )


def _jb(obj: object) -> bytes:
    return json.dumps(obj).encode("utf-8")


def _sse(frame: bytes | None) -> Any:
    assert frame is not None
    return json.loads(frame.decode("utf-8").split("data: ", 1)[1])


class _StubServer:
    """Minimal RelayServer stand-in so RelayHandler runs in-memory without sockets."""

    def __init__(self, *, relay_obj: rl_relay.Relay, token: str) -> None:
        self.relay, self.token, self.port = relay_obj, token.encode("ascii"), 47832
        self.local_name: str | None = "harbor-mac.local"
        self.static: dict[str, tuple[bytes, str]] = {}
        self.build_frame, self.log = b"", io.StringIO()


def _req(
    server: _StubServer,
    method: str,
    path: str,
    *,
    body: bytes = b"",
    headers: dict[str, str] | None = None,
    peer: str = "127.0.0.1",
) -> tuple[int, Any]:
    """Run one request directly through RelayHandler using BytesIO streams."""
    h = rl_server.RelayHandler.__new__(rl_server.RelayHandler)
    h.server, h.client_address, h.command = cast(Any, server), (peer, 0), method
    h.path, h.requestline = path, f"{method} {path} HTTP/1.1"
    h.request_version, h.close_connection = "HTTP/1.1", True
    msg = email.message.Message()
    for name, value in (headers or {}).items():
        msg[name] = value
    h.headers, h.rfile, h.wfile = cast(Any, msg), io.BytesIO(body), io.BytesIO()
    getattr(h, f"do_{method}")()
    head, _, payload = h.wfile.getvalue().partition(b"\r\n\r\n")
    status = int(head.decode("iso-8859-1").split("\r\n")[0].split()[1])
    return status, json.loads(payload.decode("utf-8")) if payload else None


class ParseSupplementTest(unittest.TestCase):
    def test_valid_full_timed_supplement(self) -> None:
        w1 = {"ms": 1200, "end": 1600, "text": "Welcome"}
        w2 = {"ms": 1600, "text": "to", "space": False}
        lines = [
            {"ms": 1200, "end": 4500, "text": "Welcome.", "words": [w1, w2]},
            {"ms": 5000, "text": "Next."},
        ]
        doc = {"play_id": P1, "episode_notes": " Ep. ", "show_notes": " Show. "}
        supp = rl_supplement.parse_supplement(
            _jb({**doc, "lyrics": {"kind": "timed", "lines": lines}})
        )
        self.assertEqual(
            (supp.play_id, supp.episode_notes, supp.show_notes), (P1, "Ep.", "Show.")
        )
        words = (Word(1200, "Welcome", 1600, True), Word(1600, "to", None, False))
        expected = TimedLyrics(
            (Line(1200, "Welcome.", words, 4500), Line(5000, "Next.", ()))
        )
        self.assertEqual(supp.lyrics, expected)

    def test_valid_untimed_and_notes_only_variants(self) -> None:
        ps, eq, mk = (
            rl_supplement.parse_supplement,
            self.assertEqual,
            rl_supplement.Supplement,
        )
        doc = {
            "play_id": P1,
            "episode_notes": " ",
            "show_notes": None,
            "lyrics": {"kind": "untimed", "text": " Txt "},
        }
        eq(ps(_jb(doc)), mk(P1, None, None, UntimedLyrics("Txt")))
        eq(ps(_jb({"play_id": P1, "episode_notes": "Ep"})), mk(P1, "Ep"))
        eq(ps(_jb({"play_id": P1, "show_notes": "Show"})), mk(P1, None, "Show"))
        eq(
            ps(_jb({"play_id": P1, "lyrics": {"kind": "none"}})),
            mk(P1, clear_lyrics=True),
        )

    def test_rejects_bad_json_envelope_and_notes(self) -> None:
        over_ep = "é" * (rl_supplement.MAX_EPISODE_NOTES_BYTES // 2 + 1)
        over_show = "é" * (rl_supplement.MAX_SHOW_NOTES_BYTES // 2 + 1)
        bad_docs: list[object] = [
            {"play_id": P1, "episode_notes": "ok", "extra": 1},
            {"episode_notes": "ok"},
            {"play_id": P1},
            {"play_id": P1, "episode_notes": " ", "show_notes": "", "lyrics": None},
            *({"play_id": v, "episode_notes": "ok"} for v in (123, P1.upper(), "bad")),
            *({"play_id": P1, "episode_notes": v} for v in (42, "\ud800", over_ep)),
            *({"play_id": P1, "show_notes": v} for v in (["x"], over_show)),
        ]
        for raw in (
            b"\xff\xfe",
            b"{bad",
            b'{"play_id": NaN}',
            b"[]",
            b"null",
            *map(_jb, bad_docs),
        ):
            with self.subTest(raw=raw[:32]):
                with self.assertRaises(rl_supplement.SupplementError):
                    rl_supplement.parse_supplement(raw)

    def test_rejects_bad_lyrics_variants(self) -> None:
        over_txt = "a" * (rl_supplement.MAX_UNTIMED_BYTES + 1)
        over_ms = rl_supplement.MAX_TIMESTAMP_MS + 1
        many = [
            {"ms": i, "text": "x"} for i in range(rl_supplement.MAX_TIMED_LINES + 1)
        ]
        bad_lyrics: list[object] = [
            "str",
            {"kind": "other"},
            *({"kind": "untimed", "text": v} for v in (1, "  ", over_txt)),
            *({"kind": "timed", "lines": v} for v in ("bad", [], many)),
            {
                "kind": "timed",
                "lines": [{"ms": 200, "text": "a"}, {"ms": 100, "text": "b"}],
            },
        ]
        bad_lines: list[object] = [
            "bad",
            *({"ms": v, "text": "a"} for v in (True, -1, over_ms, 1.5)),
            *({"ms": 0, "text": v} for v in ("", 5, "\ud800")),
            {"ms": 100, "text": "a", "end": 50},
            *({"ms": 0, "text": "a", "end": v} for v in (-2, False)),
            {"ms": 0, "text": "a", "words": "bad"},
            {
                "ms": 0,
                "text": "a",
                "words": [{"ms": 50, "text": "x"}, {"ms": 10, "text": "y"}],
            },
        ]
        bad_words: list[object] = [
            "bad",
            *({"ms": v, "text": "w"} for v in (-1, over_ms)),
            *({"ms": 0, "text": v} for v in ("", "\ud800")),
            {"ms": 50, "text": "w", "end": 10},
            {"ms": 0, "text": "w", "end": -1},
            {"ms": 0, "text": "w", "space": 1},
        ]
        bad_lyrics.extend({"kind": "timed", "lines": [x]} for x in bad_lines)
        bad_lyrics.extend(
            {"kind": "timed", "lines": [{"ms": 0, "text": "a", "words": [w]}]}
            for w in bad_words
        )
        for lyrics in bad_lyrics:
            with self.subTest(lyrics=repr(lyrics)[:45]):
                with self.assertRaises(rl_supplement.SupplementError):
                    rl_supplement.parse_supplement(
                        _jb({"play_id": P1, "lyrics": lyrics})
                    )


class MergeSupplementTest(unittest.TestCase):
    def test_merge_fills_missing_and_preserves_existing(self) -> None:
        ms, mk = rl_supplement.merge_supplement, rl_supplement.Supplement
        base = rl_tracks.Resolved(
            "k_1", None, None, None, song=None, lyrics_cached=True
        )
        m = ms(
            base, mk(P1, "Ep summary", "Show desc", UntimedLyrics("Text")), "H", "E1"
        )
        assert m.artist is not None and m.song is not None
        self.assertEqual((m.artist.name, m.artist.summary), ("H", "Show desc"))
        self.assertEqual((m.song.title, m.song.summary), ("E1", "Ep summary"))
        self.assertEqual(
            (m.lyrics, m.lyrics_from_supplement, m.lyrics_cached, m.lyrics_rev),
            (UntimedLyrics("Text"), True, False, 1),
        )
        self.assertIs(ms(m, mk(P1, "X", "Y", UntimedLyrics("Text")), "H", "E1"), m)
        upd = ms(
            replace(m, lyrics_cached=True),
            mk(P1, "X", "Y", UntimedLyrics("Aligned")),
            "H",
            "E1",
        )
        self.assertEqual(
            (upd.lyrics, upd.lyrics_from_supplement, upd.lyrics_cached, upd.lyrics_rev),
            (UntimedLyrics("Aligned"), True, False, 2),
        )
        self.assertIs(upd.artist, m.artist)
        self.assertIs(upd.song, m.song)
        clr = ms(replace(m, lyrics_cached=True), mk(P1, clear_lyrics=True), "H", "E1")
        self.assertEqual(
            (clr.lyrics, clr.lyrics_from_supplement, clr.lyrics_cached, clr.lyrics_rev),
            (None, False, False, 2),
        )
        self.assertIs(ms(clr, mk(P1, clear_lyrics=True), "H", "E1"), clr)

    def test_merge_never_overwrites_non_supplement_lyrics(self) -> None:
        ms, mk = rl_supplement.merge_supplement, rl_supplement.Supplement
        music = rl_tracks.Resolved(
            "k_m", UntimedLyrics("Original"), None, None, lyrics_cached=True
        )
        self.assertIs(ms(music, mk(P1, lyrics=UntimedLyrics("Pod")), "A", "S"), music)
        self.assertIs(ms(music, mk(P1, clear_lyrics=True), "A", "S"), music)
        merged = ms(music, mk(P1, "Ep", None, UntimedLyrics("Pod")), "A", "S")
        assert merged.song is not None
        self.assertEqual(
            (merged.lyrics, merged.song.summary), (UntimedLyrics("Original"), "Ep")
        )
        self.assertEqual(
            (merged.lyrics_from_supplement, merged.lyrics_cached, merged.lyrics_rev),
            (False, True, 0),
        )

    def test_merge_replaces_empty_artist_and_song_shells(self) -> None:
        a = ln_read.ArtistInfo("H", "failed", None, None, None, None, None)
        s = ln_song_read.SongInfo(
            "H", "E1", None, "no_match", None, (), (), (), None, None
        )
        base = rl_tracks.Resolved("k_1", None, None, a, song=s)
        m = rl_supplement.merge_supplement(
            base, rl_supplement.Supplement(P1, "Ep", "Show"), "H", "E1"
        )
        assert m.artist is not None and m.song is not None
        self.assertEqual((m.artist.summary, m.song.summary), ("Show", "Ep"))


class RelayAndServerSupplementTest(unittest.TestCase):
    def setUp(self) -> None:
        self.home = _rl_fixtures.temp_home(self)
        self.counter = 0
        self.clock = _rl_fixtures.FakeClock()
        self.hub = rl_events.Hub()
        self.tracks = rl_tracks.Tracks(
            roots=[self.home / "Music"],
            ln_paths=ln_paths.paths_for(self.home),
            mint=self._mint,
        )
        self.relay = rl_relay.Relay(
            feed=rl_feed.Feed(stale_after_s=75.0, idle_after_s=300.0),
            tracks=self.tracks,
            hub=self.hub,
            worker=None,
            clock=self.clock,
            end_tolerance_s=1.0,
        )
        self.token = secrets.token_hex(16)
        self.server = _StubServer(relay_obj=self.relay, token=self.token)
        self.addCleanup(self.hub.close)

    def _mint(self) -> str:
        self.counter += 1
        return f"k_{self.counter:016x}"

    def _post(
        self, body: bytes, *, token: str | None = None, peer: str = "127.0.0.1"
    ) -> tuple[int, Any]:
        hdrs = {
            "Host": f"127.0.0.1:{self.server.port}",
            "Content-Length": str(len(body)),
        }
        tok = self.token if token is None else token
        if tok:
            hdrs["Authorization"] = f"Token {tok}"
        path = rl_routes.SUPPLEMENT_PATH
        return _req(self.server, "POST", path, body=body, headers=hdrs, peer=peer)

    def _get(self, path: str) -> tuple[int, Any]:
        return _req(
            self.server, "GET", path, headers={"Host": f"127.0.0.1:{self.server.port}"}
        )

    def test_route_class_and_http_guards(self) -> None:
        path = rl_routes.SUPPLEMENT_PATH
        self.assertEqual(rl_routes.route_class(path), "supplement")
        self.assertIn(path, rl_routes.WRITE_PATHS)
        self.assertEqual(self._get(path)[0], 405)

        body = _jb({"play_id": P1, "episode_notes": "Notes"})
        self.assertEqual(self._post(body, peer="203.0.113.9")[0], 403)
        for bad_tok in ("", "wrong-token"):
            self.assertEqual(self._post(body, token=bad_tok)[0], 401)
        for length in (rl_supplement.MAX_SUPPLEMENT_BYTES + 1, 99_999_999_999):
            h = {
                "Host": f"127.0.0.1:{self.server.port}",
                "Authorization": f"Token {self.token}",
                "Content-Length": str(length),
            }
            self.assertEqual(_req(self.server, "POST", path, headers=h)[0], 413)
        for bad_body in (
            _jb({"play_id": P1}),
            _jb({"play_id": P1, "episode_notes": "\ud800"}),
        ):
            st, doc = self._post(bad_body)
            self.assertEqual((st, doc["code"]), (400, 400))

    def test_large_supplement_over_listen_limit_accepted(self) -> None:
        st, doc = self._post(_jb({"play_id": P1, "episode_notes": "a" * 20_000}))
        self.assertEqual((st, doc), (200, {"status": "ok"}))
        self.assertIn("POST supplement 200", self.server.log.getvalue())

    def test_supplement_after_playing_now_broadcasts_and_reads_back(self) -> None:
        sub = self.hub.subscribe()
        assert sub is not None
        self.addCleanup(sub.close)

        self.relay.submit(_podcast(play_id=P1))
        v1 = _sse(sub.next_frame(0.1))
        self.assertEqual(
            (v1["artist"], "song" in v1, v1["lyrics"]), (False, False, "none")
        )
        self.assertNotIn("lyrics_rev", v1)
        key = v1["key"]

        post, get = self._post, self._get
        notes = _jb(
            {"play_id": P1, "episode_notes": "Ep tides.", "show_notes": "Maritime."}
        )
        self.assertEqual(post(notes)[0], 200)
        v2 = _sse(sub.next_frame(0.1))
        self.assertEqual(
            (v2["artist"], v2["artist_panel"], v2["song"], v2["lyrics"]),
            (True, True, True, "none"),
        )
        self.assertNotIn("lyrics_rev", v2)

        w1 = [
            {"ms": 1000, "end": 1500, "text": "Hi"},
            {"ms": 1500, "end": 3000, "text": "all."},
        ]
        l1 = {
            "kind": "timed",
            "lines": [{"ms": 1000, "end": 3000, "text": "Hi all.", "words": w1}],
        }
        self.assertEqual(post(_jb({"play_id": P1, "lyrics": l1}))[0], 200)
        v3 = _sse(sub.next_frame(0.1))
        self.assertEqual(
            (v3["artist_panel"], v3["lyrics"], v3["lyrics_rev"]), (False, "timed", 1)
        )
        self.assertEqual(get(f"/artist/{key}")[1]["summary"], "Maritime.")
        self.assertEqual(get(f"/song/{key}")[1]["summary"], "Ep tides.")
        st, lyr = get(f"/lyrics/{key}")
        self.assertEqual(
            (st, lyr["kind"], len(lyr["lines"][0]["words"])), (200, "timed", 2)
        )

        self.assertEqual(post(_jb({"play_id": P1, "lyrics": {"kind": "none"}}))[0], 200)
        v4 = _sse(sub.next_frame(0.1))
        self.assertEqual((v4["lyrics"], v4["lyrics_rev"]), ("none", 2))
        self.assertEqual(get(f"/lyrics/{key}"), (200, {"kind": "none"}))

        l2 = {
            "kind": "timed",
            "lines": [{"ms": 1250, "end": 3250, "text": "Realigned."}],
        }
        self.assertEqual(post(_jb({"play_id": P1, "lyrics": l2}))[0], 200)
        v5 = _sse(sub.next_frame(0.1))
        self.assertEqual(
            (v5["lyrics"], v5["lyrics_rev"], "lyrics_cached" in v5), ("timed", 3, False)
        )
        st2, lyr2 = get(f"/lyrics/{key}")
        self.assertEqual(
            (st2, lyr2["lines"][0]["text"], lyr2["lines"][0]["ms"]),
            (200, "Realigned.", 1250),
        )

    def test_supplement_before_playing_now_and_eviction(self) -> None:
        sub = self.hub.subscribe()
        assert sub is not None
        self.addCleanup(sub.close)
        mk = rl_supplement.Supplement
        self.relay.accept_supplement(mk(P2, episode_notes="Old"))
        self.relay.accept_supplement(mk(P1, "Pre ep", "Pre show", UntimedLyrics("Pre")))
        self.relay.tick()
        self.assertIsNone(sub.next_frame(0.01))

        def step(dt: float, **kw: Any) -> Any:
            self.clock.advance(dt)
            self.relay.submit(_podcast(**kw))
            return _sse(sub.next_frame(0.1))

        eq = self.assertEqual
        v1 = step(0.0, play_id=P1, catalog_id="ep-shared")
        eq((v1["artist"], v1["song"], v1["lyrics"]), (True, True, "untimed"))
        self.relay.accept_supplement(mk(P4, episode_notes="No-op"))
        self.assertTrue(
            step(2.0, play_id=P4, catalog_id="ep-shared", measured_at=102.0)["song"]
        )
        v2 = step(5.0, play_id=P2, title="Ep 43", measured_at=107.0)
        eq((v2["artist"], "song" in v2, v2["lyrics"]), (False, False, "none"))
        self.relay.accept_supplement(mk(P3, episode_notes="Pending"))
        eq(step(5.0, play_id=P2, state="stopped", measured_at=112.0)["state"], "idle")
        self.assertNotIn(
            "song", step(5.0, play_id=P3, title="Ep 44", measured_at=117.0)
        )
        eq(
            step(5.0, play_id=None, title="Ep 45", measured_at=122.0)["track"]["title"],
            "Ep 45",
        )


_JSON_LEAF = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(),
    st.floats(allow_nan=False, allow_infinity=False),
    st.text(max_size=12),
)
_JSON_VAL = st.recursive(
    _JSON_LEAF,
    lambda c: (
        st.lists(c, max_size=3) | st.dictionaries(st.text(max_size=8), c, max_size=4)
    ),
    max_leaves=12,
)
_FUZZ_BODY = st.one_of(
    st.binary(max_size=256),
    st.dictionaries(
        st.sampled_from(["play_id", "episode_notes", "show_notes", "lyrics"]),
        _JSON_VAL,
        max_size=4,
    ).map(_jb),
)


class ParseSupplementPropertyTest(unittest.TestCase):
    @settings(max_examples=60, deadline=None)
    @given(_FUZZ_BODY)
    def test_fuzz_parse_supplement(self, raw: bytes) -> None:
        try:
            result = rl_supplement.parse_supplement(raw)
        except rl_supplement.SupplementError:
            return
        self.assertIsInstance(result, rl_supplement.Supplement)
