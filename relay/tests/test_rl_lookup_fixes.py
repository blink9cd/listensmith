"""Regression tests for relay audit fixes M5, M6, M8, L17, and L23."""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import relay  # noqa: E402, F401 - puts relay/src and siblings on sys.path
import _rl_fixtures  # noqa: E402
import _rl_server_fixtures as fx  # noqa: E402
import atomic_write  # noqa: E402
import rl_health  # noqa: E402
import rl_lookup_prefs  # noqa: E402
import rl_lyrics_cache  # noqa: E402
import rl_tracks  # noqa: E402
import rl_types  # noqa: E402
from rl_types import NowRecord, PlayerKey  # noqa: E402


def _stream_rec(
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


class LyricsFetchCliFixesTest(unittest.TestCase):
    """M8 (--flag=value) and L17 (output cap aligned with TreeRunner)."""

    def test_fetch_lyrics_via_cli_uses_equals_flag_syntax_for_leading_dash_values(
        self,
    ) -> None:
        seen_argv: list[list[str]] = []

        def _fake_run(argv: object, _timeout: float) -> tuple[int, str]:
            assert isinstance(argv, list)
            seen_argv.append(list(argv))
            return 0, '{"kind":"untimed","text":"Hello"}'

        res = rl_lyrics_cache.fetch_lyrics_via_cli(
            ("lyricsmith",),
            artist="-DashArtist",
            title="--help",
            album="-DashAlbum",
            duration_s=180.0,
            run=_fake_run,
        )
        self.assertEqual(res, ("untimed", "Hello"))
        self.assertEqual(
            seen_argv[0],
            [
                "lyricsmith",
                "fetch",
                "--artist=-DashArtist",
                "--title=--help",
                "--album=-DashAlbum",
                "--duration=180.0",
            ],
        )

    def test_cache_and_tree_runner_output_caps_agree(self) -> None:
        self.assertEqual(
            rl_lyrics_cache.MAX_FETCH_OUTPUT_BYTES, rl_health.MAX_ANSWER_BYTES
        )
        self.assertEqual(
            rl_lyrics_cache._MAX_CACHED_BYTES, rl_lyrics_cache.MAX_FETCH_OUTPUT_BYTES
        )
        runner = rl_health.real_runner(max_bytes=128)
        self.assertEqual(runner.max_bytes, 128)

    def test_json_parsers_handle_recursion_error_and_safe_file_reads(self) -> None:
        deep_json = "[" * 1500 + "]" * 1500

        # fetch_lyrics_via_cli catches RecursionError on deeply nested JSON.
        res = rl_lyrics_cache.fetch_lyrics_via_cli(
            ("lyricsmith",),
            artist="Artist",
            title="Song",
            run=lambda _argv, _timeout: (0, deep_json),
        )
        self.assertIsNone(res)

        # rl_health.piece_of catches RecursionError on deeply nested JSON.
        piece = rl_health.piece_of("store", 0, deep_json)
        self.assertEqual(piece["verdict"], "cannot judge")

        # rl_lookup_prefs._load_prefs refuses symlinks, oversized files, and deep JSON.
        root = _rl_fixtures.temp_home(self)
        prefs_path = root / "lookup-prefs.json"
        prefs_path.write_text(deep_json, encoding="utf-8", newline="\n")
        self.assertEqual(
            rl_lookup_prefs._load_prefs(prefs_path), rl_lookup_prefs.LookupPrefs()
        )
        real_prefs = root / "real-prefs.json"
        real_prefs.write_text(
            '{"auto_fetch_lyrics": true}', encoding="utf-8", newline="\n"
        )
        link_prefs = root / "link-prefs.json"
        link_prefs.symlink_to(real_prefs)
        self.assertEqual(
            rl_lookup_prefs._load_prefs(link_prefs), rl_lookup_prefs.LookupPrefs()
        )

        # rl_lyrics_cache._load_never_search refuses symlinks and deep JSON.
        never_path = root / "never-search.json"
        never_path.write_text(deep_json, encoding="utf-8", newline="\n")
        self.assertEqual(rl_lyrics_cache._load_never_search(never_path), set())
        real_never = root / "real-never.json"
        real_never.write_text('["abc"]', encoding="utf-8", newline="\n")
        link_never = root / "link-never.json"
        link_never.symlink_to(real_never)
        self.assertEqual(rl_lyrics_cache._load_never_search(link_never), set())

        # LyricsCache._read_text refuses symlinks and oversized files.
        real_lrc = root / "real.lrc"
        real_lrc.write_text("[00:01.00] Line\n", encoding="utf-8", newline="\n")
        link_lrc = root / "link.lrc"
        link_lrc.symlink_to(real_lrc)
        self.assertIsNone(rl_lyrics_cache.LyricsCache._read_text(link_lrc))
        oversized = root / "big.txt"
        oversized.write_bytes(b"a" * (rl_lyrics_cache._MAX_CACHED_BYTES + 1))
        self.assertIsNone(rl_lyrics_cache.LyricsCache._read_text(oversized))

        # rl_config.read_document maps non-FileNotFoundError lstat OSError to RelayConfigError.
        import rl_config

        with (
            mock.patch.object(
                rl_config.rl_files, "read_text_capped", return_value=None
            ),
            mock.patch.object(Path, "lstat", side_effect=PermissionError("denied")),
            self.assertRaisesRegex(rl_config.RelayConfigError, "PermissionError"),
        ):
            rl_config.read_document(root / "relay.toml")


class RelayLookupFixesTest(fx.ServerCase):
    """M5 (never-search preserves local lyrics & closes race), M6 (hide_credits), L23."""

    def test_mark_never_search_preserves_local_lyrics_and_clears_cached_lyrics(
        self,
    ) -> None:
        # Local file track with sidecar .lrc: lyrics_cached is False and preserved.
        self.tracks.roots[0].mkdir(parents=True, exist_ok=True)
        audio = self.tracks.roots[0] / "local_song.m4a"
        atomic_write.replace_bytes(audio, b"")
        atomic_write.replace_text(
            self.tracks.roots[0] / "local_song.lrc", "[00:01.00] Local line\n"
        )
        local_rec = _rl_fixtures.now_record(file_path=str(audio))
        self.relay.submit(local_rec)
        local_view = self.relay.current_view()
        assert local_view.track is not None
        self.assertFalse(local_view.track.lyrics_cached)
        self.assertNotIn("lyrics_cached", rl_types.view_json(local_view))

        self.assertTrue(self.relay.mark_never_search(local_view.track.key))
        after_local = self.tracks.get(local_view.track.key)
        assert after_local is not None
        self.assertIsNotNone(after_local.lyrics)
        self.assertFalse(after_local.lyrics_cached)

        # Auto-fetched stream track: lyrics_cached is True and cleared on never-search.
        stream_rec = _stream_rec("Band", "StreamSong", "LP", "42", "p-stream")
        ident = rl_tracks.track_identity(stream_rec)
        self.tracks.lyrics_cache.write(ident, kind="untimed", text="Cached line")
        self.relay.submit(stream_rec)
        stream_view = self.relay.current_view()
        assert stream_view.track is not None
        self.assertTrue(stream_view.track.lyrics_cached)
        self.assertIs(rl_types.view_json(stream_view)["lyrics_cached"], True)

        self.assertTrue(self.relay.mark_never_search(stream_view.track.key))
        after_stream = self.tracks.get(stream_view.track.key)
        assert after_stream is not None
        self.assertIsNone(after_stream.lyrics)
        self.assertFalse(after_stream.lyrics_cached)

    def test_fetch_lyrics_bg_applies_hide_credits_and_rechecks_never_search(
        self,
    ) -> None:
        # M6: credits are stripped on first play when fetched in the background.
        rec = _stream_rec("BandC", "CreditSong", "LP", "101", "p-cred")
        ident = rl_tracks.track_identity(rec)
        resolved = self.tracks.resolve(rec)
        with mock.patch.object(
            rl_lyrics_cache,
            "fetch_lyrics_via_cli",
            return_value=(
                "timed",
                "[00:01.00] Written by: Some Author\n[00:02.00] Real verse\n",
            ),
        ):
            self.relay._fetch_lyrics_bg(("lyricsmith",), rec, ident)
        updated = self.tracks.get(resolved.key)
        assert updated is not None
        assert isinstance(updated.lyrics, rl_types.TimedLyrics)
        self.assertEqual([line.text for line in updated.lyrics.lines], ["Real verse"])
        self.assertTrue(updated.lyrics_cached)

        # M6: if every fetched line is a credit line, nothing is patched.
        rec_only = _stream_rec("BandC2", "OnlyCredits", "LP", "102", "p-cred2")
        ident_only = rl_tracks.track_identity(rec_only)
        res_only = self.tracks.resolve(rec_only)
        with mock.patch.object(
            rl_lyrics_cache,
            "fetch_lyrics_via_cli",
            return_value=("timed", "[00:01.00] Written by: Some Author\n"),
        ):
            self.relay._fetch_lyrics_bg(("lyricsmith",), rec_only, ident_only)
        after_only = self.tracks.get(res_only.key)
        assert after_only is not None
        self.assertIsNone(after_only.lyrics)

        # M5 race: mark_never_search invoked between cache.read() and patch_track().
        rec_race = _stream_rec("BandR", "RaceSong", "LP", "103", "p-race")
        ident_race = rl_tracks.track_identity(rec_race)
        res_race = self.tracks.resolve(rec_race)
        orig_read = self.tracks.lyrics_cache.read

        def _racy_read(target: tuple[str, ...]) -> rl_types.Lyrics:
            out = orig_read(target)
            self.tracks.lyrics_cache.mark_never_search(target)
            return out

        with (
            mock.patch.object(
                rl_lyrics_cache,
                "fetch_lyrics_via_cli",
                return_value=("untimed", "Late verse"),
            ),
            mock.patch.object(self.tracks.lyrics_cache, "read", side_effect=_racy_read),
        ):
            self.relay._fetch_lyrics_bg(("lyricsmith",), rec_race, ident_race)
        after_race = self.tracks.get(res_race.key)
        assert after_race is not None
        self.assertIsNone(after_race.lyrics)
        self.assertFalse(after_race.lyrics_cached)

    def test_album_dedup_key_does_not_collide_on_colons(self) -> None:
        """L23: (artist='A:B', album='C') and (artist='A', album='B:C') get distinct keys."""
        queued: list[str] = []

        def _submit(key: str, _fn: object) -> bool:
            queued.append(key)
            return True

        dummy_worker = types.SimpleNamespace(
            _home=self.home,
            _fetch=lambda _u, _t: b"{}",
            submit_task=_submit,
        )
        self.relay._worker = dummy_worker  # type: ignore[assignment]
        self.addCleanup(setattr, self.relay, "_worker", None)

        prefs = rl_lookup_prefs.LookupPrefs(
            auto_fetch_lyrics=False, online_lookup_notes=True
        )
        rec1 = _stream_rec("A:B", "T1", "C", "201", "p201")
        rec2 = _stream_rec("A", "T2", "B:C", "202", "p202")
        self.relay._submit_extra_lookups(
            rec1, self.tracks.resolve(rec1), rl_tracks.track_identity(rec1), prefs
        )
        self.relay._submit_extra_lookups(
            rec2, self.tracks.resolve(rec2), rl_tracks.track_identity(rec2), prefs
        )
        self.assertEqual(len(queued), 2)
        self.assertNotEqual(queued[0], queued[1])


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
