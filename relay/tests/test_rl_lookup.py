"""Tests for rl_lookup_prefs, rl_lyrics_cache, and /1/lookup-prefs + /1/lyrics-never-search."""

from __future__ import annotations

import http.client
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import relay  # noqa: E402, F401 - puts relay/src and siblings on sys.path
import _rl_server_fixtures as fx  # noqa: E402
import atomic_write  # noqa: E402
import ln_read  # noqa: E402
import ln_types  # noqa: E402
import rl_lookup_prefs  # noqa: E402
import rl_lyrics_cache  # noqa: E402
import rl_net  # noqa: E402
import rl_relay  # noqa: E402
import rl_routes  # noqa: E402
import rl_tracks  # noqa: E402
from rl_types import NowRecord, PlayerKey, UntimedLyrics  # noqa: E402


def _mk_rec(
    artist: str, title: str, album: str, catalog_id: str, play_id: str
) -> NowRecord:
    return NowRecord(
        player=PlayerKey("mac", "music"),
        state="playing",
        measured_at=100.0,
        position_s=10.0,
        rate=1.0,
        artist=artist,
        title=title,
        album=album,
        duration_s=180.0,
        year=2026,
        favorited=False,
        media_type="music",
        file_path=None,
        catalog_id=catalog_id,
        play_id=play_id,
    )


class LookupPrefsAndDiscoveryTest(unittest.TestCase):
    def test_store_defaults_persists_and_handles_corrupt_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "lookup-prefs.json"
            store = rl_lookup_prefs.LookupPrefsStore(path)
            self.assertEqual(store.get(), rl_lookup_prefs.LookupPrefs(False, False))

            updated = store.update(auto_fetch_lyrics=True)
            self.assertEqual(updated, rl_lookup_prefs.LookupPrefs(True, False))
            self.assertEqual(
                rl_lookup_prefs.LookupPrefsStore(path).get(),
                rl_lookup_prefs.LookupPrefs(True, False),
            )
            updated2 = store.update(online_lookup_notes=True)
            self.assertEqual(updated2, rl_lookup_prefs.LookupPrefs(True, True))

            atomic_write.replace_text(path, "not json")
            self.assertEqual(
                rl_lookup_prefs.LookupPrefsStore(path).get(),
                rl_lookup_prefs.LookupPrefs(False, False),
            )
            atomic_write.replace_text(path, "[]")
            self.assertEqual(
                rl_lookup_prefs.LookupPrefsStore(path).get(),
                rl_lookup_prefs.LookupPrefs(False, False),
            )

    def test_discover_lyricsmith_follows_configured_path_brew_sibling_order(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            py_tool = root / "lyricsmith.py"
            atomic_write.replace_text(py_tool, "#!/usr/bin/env python3\n")
            bin_tool = root / "lyricsmith-bin"
            atomic_write.replace_text(bin_tool, "#!/bin/sh\n")

            self.assertEqual(
                rl_lookup_prefs.discover_lyricsmith(py_tool, python_exe="/py"),
                ("/py", str(py_tool)),
            )
            self.assertEqual(
                rl_lookup_prefs.discover_lyricsmith(bin_tool, python_exe="/py"),
                (str(bin_tool),),
            )
            self.assertIsNone(rl_lookup_prefs.discover_lyricsmith(root / "missing.py"))

            self.assertEqual(
                rl_lookup_prefs.discover_lyricsmith(
                    which=lambda _n: "/opt/bin/lyricsmith",
                    brew_paths=(),
                ),
                ("/opt/bin/lyricsmith",),
            )
            self.assertEqual(
                rl_lookup_prefs.discover_lyricsmith(
                    which=lambda _n: None,
                    brew_paths=(bin_tool,),
                ),
                (str(bin_tool),),
            )
            self.assertIsNone(
                rl_lookup_prefs.discover_lyricsmith(
                    which=lambda _n: None,
                    brew_paths=(root / "nope",),
                )
            )

    def test_parse_prefs_update_validates_types_and_keys(self) -> None:
        self.assertEqual(
            rl_lookup_prefs.parse_prefs_update(b'{"auto_fetch_lyrics":true}'),
            (True, None),
        )
        for bad in (
            b"\xff",
            b"[]",
            b"{}",
            b'{"extra":true}',
            b'{"auto_fetch_lyrics":"yes"}',
            b'{"online_lookup_notes":1}',
        ):
            self.assertIsNone(rl_lookup_prefs.parse_prefs_update(bad), bad)


class LyricsCacheTest(unittest.TestCase):
    def test_cache_reads_writes_timed_untimed_and_never_search(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = rl_lyrics_cache.LyricsCache(Path(tmp) / "lyrics-cache")
            ident = ("stream", "123", "Band", "LP", "Song")
            self.assertIsNone(cache.read(ident))
            self.assertFalse(cache.write(ident, kind="timed", text="   "))
            self.assertFalse(cache.write(ident, kind="bogus", text="hi"))

            self.assertTrue(
                cache.write(ident, kind="timed", text="[00:01.00] Hello world")
            )
            self.assertIsNotNone(cache.read(ident))

            self.assertTrue(cache.write(ident, kind="untimed", text="Plain verse"))
            self.assertEqual(cache.read(ident), UntimedLyrics("Plain verse"))

            cache.mark_never_search(ident)
            self.assertTrue(cache.is_never_search(ident))
            self.assertIsNone(cache.read(ident))
            self.assertFalse(cache.write(ident, kind="untimed", text="Again"))

            never_file = Path(tmp) / "lyrics-cache" / rl_lyrics_cache.NEVER_SEARCH_FILE
            atomic_write.replace_text(never_file, "{}")
            self.assertFalse(
                rl_lyrics_cache.LyricsCache(Path(tmp) / "lyrics-cache").is_never_search(
                    ident
                )
            )
            atomic_write.replace_text(never_file, "not json")
            self.assertFalse(
                rl_lyrics_cache.LyricsCache(Path(tmp) / "lyrics-cache").is_never_search(
                    ident
                )
            )

    def test_read_text_rejects_symlink_oversized_empty_and_oserror(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            empty = root / "empty.txt"
            atomic_write.replace_bytes(empty, b"")
            self.assertIsNone(rl_lyrics_cache.LyricsCache._read_text(empty))
            big = root / "big.txt"
            atomic_write.replace_bytes(
                big, b"a" * (rl_lyrics_cache._MAX_CACHED_BYTES + 2)
            )
            self.assertIsNone(rl_lyrics_cache.LyricsCache._read_text(big))
            ok = root / "ok.txt"
            atomic_write.replace_text(ok, "hi")
            link = root / "link.txt"
            try:
                os.symlink(ok, link)
            except OSError:  # pragma: no cover - Windows without symlink privilege
                pass
            else:
                self.assertIsNone(rl_lyrics_cache.LyricsCache._read_text(link))
            with mock.patch("os.open", side_effect=OSError("boom")):
                self.assertIsNone(rl_lyrics_cache.LyricsCache._read_text(ok))

    def test_fetch_lyrics_via_cli_handles_ok_errors_and_timeouts(self) -> None:
        ok = rl_lyrics_cache.fetch_lyrics_via_cli(
            ("lyricsmith",),
            artist="Band",
            title="Song",
            album="LP",
            duration_s=180.0,
            run=lambda _a, _t: (0, '{"kind":"timed","text":"[00:01.00] Hi"}'),
        )
        self.assertEqual(ok, ("timed", "[00:01.00] Hi"))

        for reply in (
            (1, '{"kind":"none","text":null}'),
            (0, "not json"),
            (0, "[]"),
            (0, '{"kind":"none","text":null}'),
        ):

            def _reply(
                _a: object, _t: float, out: tuple[int, str] = reply
            ) -> tuple[int, str]:
                return out

            self.assertIsNone(
                rl_lyrics_cache.fetch_lyrics_via_cli(
                    ("lyricsmith",),
                    artist="Band",
                    title="Song",
                    run=_reply,
                )
            )

        def _timeout(_a: object, _t: float) -> tuple[int, str]:
            raise subprocess.TimeoutExpired(["lyricsmith"], 1.0)

        self.assertIsNone(
            rl_lyrics_cache.fetch_lyrics_via_cli(
                ("lyricsmith",), artist="Band", title="Song", run=_timeout
            )
        )
        self.assertIsNone(rl_lyrics_cache.parse_never_search_key(b"\xff"))
        self.assertIsNone(rl_lyrics_cache.parse_never_search_key(b'{"key":""}'))
        self.assertEqual(
            rl_lyrics_cache.parse_never_search_key(b'{"key":"k_1"}'), "k_1"
        )


class LookupRoutesAndRelayTest(fx.ServerCase):
    def _req(
        self,
        method: str,
        path: str,
        body: bytes = b"",
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, object]]:
        conn = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=5.0)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            resp = conn.getresponse()
            return resp.status, json.loads(resp.read().decode("utf-8"))
        finally:
            conn.close()

    def test_lookup_prefs_routes_and_guards(self) -> None:
        self.assertEqual(
            rl_routes.route_class(rl_routes.LOOKUP_PREFS_PATH), "lookup-prefs"
        )
        self.assertEqual(
            rl_routes.route_class(rl_routes.LYRICS_NEVER_SEARCH_PATH),
            "lyrics-never-search",
        )
        host = f"127.0.0.1:{self.server.port}"
        token = self.server.token.decode("ascii")
        auth = {"Host": host, "Authorization": f"Token {token}"}

        self.assertEqual(
            self._req("GET", rl_routes.LOOKUP_PREFS_PATH, headers={"Host": "bad:1"})[0],
            403,
        )
        with mock.patch.object(rl_net, "peer_is_loopback", return_value=False):
            self.assertEqual(
                self._req("GET", rl_routes.LOOKUP_PREFS_PATH, headers=auth)[0], 403
            )
        status, data = self._req(
            "GET", rl_routes.LOOKUP_PREFS_PATH, headers={"Host": host}
        )
        self.assertEqual(status, 200)
        self.assertEqual(data["auto_fetch_lyrics"], False)

        status, data = self._req(
            "POST",
            rl_routes.LOOKUP_PREFS_PATH,
            b'{"auto_fetch_lyrics":true,"online_lookup_notes":true}',
            auth,
        )
        self.assertEqual(status, 200)
        self.assertEqual(data["auto_fetch_lyrics"], True)
        self.assertEqual(data["online_lookup_notes"], True)
        self.assertEqual(
            self._req("POST", rl_routes.LOOKUP_PREFS_PATH, b"{}", auth)[0], 400
        )

    def test_never_search_route_and_background_fetches(self) -> None:
        host = f"127.0.0.1:{self.server.port}"
        token = self.server.token.decode("ascii")
        auth = {"Host": host, "Authorization": f"Token {token}"}

        self.assertEqual(
            self._req("POST", rl_routes.LYRICS_NEVER_SEARCH_PATH, b"{}", auth)[0], 400
        )
        self.assertEqual(
            self._req(
                "POST",
                rl_routes.LYRICS_NEVER_SEARCH_PATH,
                b'{"key":"k_missing"}',
                auth,
            )[0],
            404,
        )

        key = self.shown_key(self.track())
        self.assertEqual(
            self._req(
                "POST",
                rl_routes.LYRICS_NEVER_SEARCH_PATH,
                json.dumps({"key": key}).encode("utf-8"),
                auth,
            )[0],
            200,
        )

        rec = _mk_rec("Band", "Song", "LP", "99", "p1")
        resolved = self.tracks.resolve(rec)
        self.assertTrue(rl_relay.wants_fetch(rec, resolved, online_lookup_notes=True))
        ident = rl_tracks.track_identity(rec)
        with mock.patch.object(
            rl_lyrics_cache, "fetch_lyrics_via_cli", return_value=None
        ):
            self.relay._fetch_lyrics_bg(("lyricsmith",), rec, ident)
        with mock.patch.object(
            rl_lyrics_cache,
            "fetch_lyrics_via_cli",
            return_value=("untimed", "Found line"),
        ):
            self.relay._fetch_lyrics_bg(("lyricsmith",), rec, ident)

        dummy_worker = types.SimpleNamespace(
            _home=self.home, _fetch=lambda _u, _t: b"{}"
        )
        self.relay._worker = dummy_worker  # type: ignore[assignment]
        with mock.patch.object(
            ln_read,
            "fetch_album_now",
            return_value=ln_types.Outcome("k", "Band — LP", "failed", "err"),
        ):
            self.relay._fetch_album_bg("Band", "LP", ident)
        self.relay._worker = None

    def test_extra_lookup_branches_and_worker_error_handling(self) -> None:
        import rl_fetch

        host = f"127.0.0.1:{self.server.port}"
        for path, body in (
            (rl_routes.LOOKUP_PREFS_PATH, b"{}"),
            (rl_routes.LYRICS_NEVER_SEARCH_PATH, b'{"key":"k"}'),
        ):
            self.assertEqual(self._req("POST", path, body, {"Host": host})[0], 401)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "lc"
            cache = rl_lyrics_cache.LyricsCache(root)
            c_ident = ("stream", "55", "A", "B", "C")
            cache.mark_never_search(c_ident)
            reloaded = rl_lyrics_cache.LyricsCache(root)
            self.assertTrue(reloaded.is_never_search(c_ident))
            c_ident2 = ("stream", "56", "A", "B", "D")
            atomic_write.replace_text(
                root / f"{rl_lyrics_cache.identity_hash(c_ident2)}.lrc",
                "plain line with no stamps\n",
            )
            self.assertIsNone(reloaded.read(c_ident2))

        problems: list[str] = []
        done = __import__("threading").Event()

        def _boom() -> None:
            try:
                raise RuntimeError("boom")
            finally:
                done.set()

        worker = rl_fetch.FetchWorker(
            self.home,
            lambda _u, _t: b"{}",
            lambda _a: None,
            on_problem=problems.append,
        )
        try:
            self.assertTrue(worker.submit_task("boom", _boom))
            done.wait(timeout=2.0)
        finally:
            worker.stop()
        self.assertIn("RuntimeError", problems)

        rec = _mk_rec("BandX", "SongX", "LPX", "777", "px")
        resolved = self.tracks.resolve(rec)
        rec_ident = rl_tracks.track_identity(rec)
        self.relay._resolved = resolved
        queued: list[str] = []

        def _submit(key: str, _fn: object) -> bool:
            queued.append(key)
            return True

        dummy_worker = types.SimpleNamespace(
            _home=self.home, _fetch=lambda _u, _t: b"{}", submit_task=_submit
        )
        self.relay._worker = dummy_worker  # type: ignore[assignment]
        self.relay.lyricsmith_cmd = ("lyricsmith",)
        self.relay._submit_extra_lookups(
            rec,
            resolved,
            rec_ident,
            rl_lookup_prefs.LookupPrefs(True, True),
        )
        self.assertEqual(len(queued), 2)

        with mock.patch.object(
            rl_lyrics_cache,
            "fetch_lyrics_via_cli",
            return_value=("untimed", "Live verse"),
        ):
            self.relay._fetch_lyrics_bg(("lyricsmith",), rec, rec_ident)
            self.relay._fetch_lyrics_bg(("lyricsmith",), rec, ("stream", "missing"))
        with mock.patch.object(
            rl_lyrics_cache,
            "fetch_lyrics_via_cli",
            return_value=("timed", "not timed lrc"),
        ):
            self.relay._fetch_lyrics_bg(("lyricsmith",), rec, rec_ident)

        ok_out = ln_types.Outcome("k", "BandX — LPX", "sure", "ok")
        with (
            mock.patch.object(ln_read, "fetch_album_now", return_value=ok_out),
            mock.patch.object(ln_read, "album_info", return_value=None),
        ):
            self.relay._fetch_album_bg("BandX", "LPX", rec_ident)
        info = ln_read.AlbumInfo("BandX", "LPX", "sure", "m", 2020, "Notes", None, ())
        with (
            mock.patch.object(ln_read, "fetch_album_now", return_value=ok_out),
            mock.patch.object(ln_read, "album_info", return_value=info),
        ):
            self.relay._fetch_album_bg("BandX", "LPX", rec_ident)
            self.relay._fetch_album_bg("BandX", "LPX", ("stream", "missing"))
            self.relay._resolved = None
            self.relay._fetch_album_bg("BandX", "LPX", rec_ident)

        self.assertTrue(self.relay.mark_never_search(resolved.key))
        with mock.patch.object(
            rl_lyrics_cache,
            "fetch_lyrics_via_cli",
            return_value=("untimed", "Blocked"),
        ):
            self.relay._fetch_lyrics_bg(("lyricsmith",), rec, rec_ident)
        self.relay._worker = None
