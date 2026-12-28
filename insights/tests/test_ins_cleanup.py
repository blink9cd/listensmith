"""Unit and property tests for `ins_cleanup`: smart metadata cleanup engine."""

from __future__ import annotations

import contextlib
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

settings.register_profile(
    "insights_ci",
    derandomize=True,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile("insights_ci")

_SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import ins_libs  # noqa: E402, F401 - bootstraps store, contract, and shared utilities
import contract  # noqa: E402
import ins_cleanup  # noqa: E402
import ins_read  # noqa: E402
import store_correct  # noqa: E402
import store_db  # noqa: E402
import store_ingest  # noqa: E402


def _play(
    *,
    client: str = "scrobbler",
    play_id: str = "11111111-2222-4333-8444-555555555555",
    listened_at: int = 1742041800,
    artist: str = "Glass Harbor",
    track: str = "Harbor Lights",
    album: str | None = "Tidepool",
    counted: bool = True,
) -> ins_read.PlayRecord:
    return ins_read.PlayRecord(
        submission_client=client,
        play_id=play_id,
        listened_at=listened_at,
        artist=artist,
        track=track,
        album=album,
        heard_ms=180000 if counted else 10000,
        length_ms=200000,
        counted=counted,
    )


class StripEditionSuffixTest(unittest.TestCase):
    """`strip_edition_suffix` strips remaster/edition suffixes and preserves base titles."""

    def test_strips_common_edition_and_remaster_tags(self) -> None:
        cases = [
            ("Harbor Lights (2011 Remaster)", "Harbor Lights"),
            ("Harbor Lights (Remastered 2020)", "Harbor Lights"),
            ("Tidepool [Deluxe Edition]", "Tidepool"),
            ("Tidepool (Super Deluxe)", "Tidepool"),
            ("Tidepool (Bonus Track Version)", "Tidepool"),
            ("Tidepool (Expanded Edition)", "Tidepool"),
            ("Tidepool (Anniversary Edition)", "Tidepool"),
            ("Harbor Lights - 2015 Remaster", "Harbor Lights"),
            ("Harbor Lights - Remastered", "Harbor Lights"),
            ("Harbor Lights (20th ANNIVERSARY REMASTER)", "Harbor Lights"),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(ins_cleanup.strip_edition_suffix(raw), expected)

    def test_strips_stacked_trailing_tags(self) -> None:
        raw = "Harbor Lights (2011 Remaster) [Deluxe Edition]"
        self.assertEqual(ins_cleanup.strip_edition_suffix(raw), "Harbor Lights")

    def test_preserves_non_edition_suffixes(self) -> None:
        for title in (
            "Harbor Lights (Acoustic)",
            "Harbor Lights (Live)",
            "Harbor Lights (2020)",
            "Harbor Lights",
            "Harbor Lights)",
            "Harbor Lights (foo) bar)",
            "Harbor Lights]",
        ):
            with self.subTest(title=title):
                self.assertEqual(ins_cleanup.strip_edition_suffix(title), title)

    def test_linear_time_on_long_whitespace_runs(self) -> None:
        spaces = " " * 5000
        start = time.perf_counter()
        self.assertEqual(ins_cleanup.strip_edition_suffix(f"a{spaces}x"), f"a{spaces}x")
        self.assertEqual(
            ins_cleanup.strip_edition_suffix(f"a{spaces}- x"), f"a{spaces}- x"
        )
        self.assertEqual(
            ins_cleanup.strip_edition_suffix(f"a{spaces}(2011 Remaster)"), "a"
        )
        self.assertEqual(
            ins_cleanup.strip_featured_artist(f"a{spaces}x"), f"a{spaces}x"
        )
        self.assertEqual(
            ins_cleanup.strip_featured_artist(f"a{spaces}feat. Guest"), "a"
        )
        self.assertLess(time.perf_counter() - start, 0.25)

    def test_returns_original_trimmed_when_stripping_empties_title(self) -> None:
        self.assertEqual(
            ins_cleanup.strip_edition_suffix("  (2011 Remaster)  "),
            "(2011 Remaster)",
        )
        self.assertEqual(
            ins_cleanup.strip_edition_suffix("(2011 Remaster) [Deluxe Edition]"),
            "(2011 Remaster) [Deluxe Edition]",
        )
        self.assertEqual(ins_cleanup.strip_edition_suffix("   "), "")

    @given(st.text(max_size=120))
    def test_fuzz_strip_edition_suffix(self, title: str) -> None:
        cleaned = ins_cleanup.strip_edition_suffix(title)
        self.assertIsInstance(cleaned, str)
        self.assertEqual(ins_cleanup.strip_edition_suffix(cleaned), cleaned)
        self.assertLessEqual(len(cleaned), len(title.strip()))
        if title.strip():
            self.assertTrue(cleaned)


class StripFeaturedArtistTest(unittest.TestCase):
    """`strip_featured_artist` strips trailing featured-artist clauses safely."""

    def test_strips_bare_and_bracketed_featured_clauses(self) -> None:
        cases = [
            ("Glass Harbor feat. Mira Sol", "Glass Harbor"),
            ("Glass Harbor ft. Mira Sol", "Glass Harbor"),
            ("Glass Harbor featuring Mira Sol", "Glass Harbor"),
            ("Glass Harbor FEAT. Mira Sol", "Glass Harbor"),
            ("Glass Harbor (feat. Mira Sol)", "Glass Harbor"),
            ("Glass Harbor [ft. Mira Sol]", "Glass Harbor"),
            ("Glass Harbor (Featuring Mira Sol)", "Glass Harbor"),
            ("Glass Harbor (feat. Mira Sol) [ft. Echo]", "Glass Harbor"),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(ins_cleanup.strip_featured_artist(raw), expected)

    def test_preserves_ordinary_artist_names(self) -> None:
        for artist in ("Daft Punk", "Leftfield", "Glass Harbor", "Soft Machine"):
            with self.subTest(artist=artist):
                self.assertEqual(ins_cleanup.strip_featured_artist(artist), artist)

    def test_returns_original_trimmed_when_stripping_empties_artist(self) -> None:
        self.assertEqual(
            ins_cleanup.strip_featured_artist("  (feat. Mira Sol)  "),
            "(feat. Mira Sol)",
        )
        self.assertEqual(ins_cleanup.strip_featured_artist("   "), "")

    @given(st.text(max_size=120))
    def test_fuzz_strip_featured_artist(self, artist: str) -> None:
        cleaned = ins_cleanup.strip_featured_artist(artist)
        self.assertIsInstance(cleaned, str)
        self.assertEqual(ins_cleanup.strip_featured_artist(cleaned), cleaned)
        self.assertLessEqual(len(cleaned), len(artist.strip()))
        if artist.strip():
            self.assertTrue(cleaned)


class SuggestCleanupsTest(unittest.TestCase):
    """`suggest_cleanups` detects cross-player duplicates and metadata amends."""

    def test_negative_window_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            ins_cleanup.suggest_cleanups((), window_seconds=-1)

    def test_ignores_uncounted_plays(self) -> None:
        plays = (
            _play(track="Harbor Lights (2011 Remaster)", counted=False),
            _play(play_id="22222222-2222-4333-8444-555555555555", counted=True),
        )
        report = ins_cleanup.suggest_cleanups(plays)
        self.assertEqual(report.total_plays, 1)
        self.assertEqual(report.suggestions, ())
        self.assertEqual(report.counts_by_rule, {})

    def test_cross_player_duplicate_prefers_non_import_and_skips_amend_on_ignored(
        self,
    ) -> None:
        import_play = _play(
            client=f"{ins_cleanup.IMPORT_CLIENT_PREFIX}lastfm",
            play_id="11111111-2222-4333-8444-555555555555",
            listened_at=1000,
            track="Harbor Lights (2011 Remaster)",
        )
        live_play = _play(
            client="scrobbler",
            play_id="22222222-2222-4333-8444-555555555555",
            listened_at=1045,
            track="Harbor Lights",
        )
        report = ins_cleanup.suggest_cleanups((import_play, live_play))
        self.assertEqual(report.total_plays, 2)
        self.assertEqual(len(report.suggestions), 1)
        suggestion = report.suggestions[0]
        self.assertEqual(suggestion.rule, "cross_player_duplicate")
        self.assertEqual(suggestion.kind, "ignore")
        self.assertEqual(suggestion.submission_client, import_play.submission_client)
        self.assertEqual(suggestion.play_id, import_play.play_id)
        self.assertIsNone(suggestion.amend)
        self.assertEqual(report.counts_by_rule, {"cross_player_duplicate": 1})

    def test_cross_player_duplicate_tiebreaks_and_boundaries(self) -> None:
        # Equal timestamp -> lexicographical (client, play_id) wins.
        alpha = _play(client="alpha", play_id="p1", listened_at=1000)
        beta = _play(client="beta", play_id="p0", listened_at=1000)
        # Same client within window -> not a duplicate.
        alpha_repeat = _play(client="alpha", play_id="p2", listened_at=1010)
        # Different client 1s outside window of alpha_repeat (1010 + 121) -> not a duplicate.
        gamma_later = _play(client="gamma", play_id="p3", listened_at=1131)
        # Exact window boundary (120s from alpha_repeat at 1010 -> 1130) -> duplicate.
        delta_edge = _play(client="delta", play_id="p4", listened_at=1130)

        report = ins_cleanup.suggest_cleanups(
            (beta, alpha, alpha_repeat, gamma_later, delta_edge),
            window_seconds=120,
        )
        ignored_ids = {s.play_id for s in report.suggestions}
        self.assertEqual(ignored_ids, {"p0", "p4"})

    def test_remaster_track_and_album_and_featured_artist_rules(self) -> None:
        base = _play(
            play_id="p0",
            listened_at=1000,
            artist="Glass Harbor",
            track="Harbor Lights",
            album="Tidepool",
        )
        track_only = _play(
            play_id="p1",
            listened_at=2000,
            artist="Glass Harbor",
            track="Harbor Lights (2011 Remaster)",
            album=None,
        )
        album_only = _play(
            play_id="p2",
            listened_at=3000,
            artist="Glass Harbor",
            track="Night Ferry",
            album="Tidepool [Deluxe Edition]",
        )
        both_track_and_album = _play(
            play_id="p3",
            listened_at=4000,
            artist="Glass Harbor",
            track="Night Ferry - Remastered",
            album="Tidepool (Expanded Edition)",
        )
        featured_known = _play(
            play_id="p4",
            listened_at=5000,
            artist="Glass Harbor feat. Mira Sol",
            track="Lanterns (2015 Remaster)",
            album="Tidepool (Super Deluxe)",
        )
        featured_unknown = _play(
            play_id="p5",
            listened_at=6000,
            artist="Solo Project feat. Guest",
            track="Drift",
            album="Coast",
        )
        trailing_ws = _play(
            play_id="p6",
            listened_at=7000,
            artist="Glass Harbor",
            track="Harbor Lights  ",
            album="Tidepool  ",
        )

        report = ins_cleanup.suggest_cleanups(
            (
                base,
                track_only,
                album_only,
                both_track_and_album,
                featured_known,
                featured_unknown,
                trailing_ws,
            )
        )
        by_id = {s.play_id: s for s in report.suggestions}
        self.assertEqual(set(by_id), {"p1", "p2", "p3", "p4"})

        self.assertEqual(by_id["p1"].rule, "remaster_track")
        self.assertEqual(by_id["p1"].amend, {"track_name": "Harbor Lights"})

        self.assertEqual(by_id["p2"].rule, "remaster_album")
        self.assertEqual(by_id["p2"].amend, {"release_name": "Tidepool"})

        self.assertEqual(by_id["p3"].rule, "remaster_track")
        self.assertEqual(
            by_id["p3"].amend,
            {"track_name": "Night Ferry", "release_name": "Tidepool"},
        )

        self.assertEqual(by_id["p4"].rule, "featured_artist")
        self.assertEqual(
            by_id["p4"].amend,
            {
                "artist_name": "Glass Harbor",
                "track_name": "Lanterns",
                "release_name": "Tidepool",
            },
        )
        self.assertEqual(
            report.counts_by_rule,
            {"remaster_track": 2, "remaster_album": 1, "featured_artist": 1},
        )


class ApplySuggestionsTest(unittest.TestCase):
    """`apply_suggestions` persists corrections and continues on per-item errors."""

    def test_apply_suggestions_applies_valid_and_records_failures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            record: dict[str, object] = {
                "listen_type": "import",
                "payload": [
                    {
                        "listened_at": 1742041800,
                        "track_metadata": {
                            "artist_name": "Glass Harbor",
                            "track_name": "Harbor Lights (2011 Remaster)",
                            "release_name": "Tidepool [Deluxe Edition]",
                            "additional_info": {
                                "submission_client": "scrobbler",
                                "submission_client_version": "0.1.0",
                                "ls_play_id": "11111111-2222-4333-8444-555555555555",
                                "duration_ms": 200000,
                                "duration_played_ms": 180000,
                            },
                        },
                    },
                    {
                        "listened_at": 1742041830,
                        "track_metadata": {
                            "artist_name": "Glass Harbor",
                            "track_name": "Harbor Lights",
                            "release_name": "Tidepool",
                            "additional_info": {
                                "submission_client": "listensmith_import_lastfm",
                                "submission_client_version": "0.1.0",
                                "ls_play_id": "22222222-2222-4333-8444-555555555555",
                                "duration_ms": 200000,
                                "duration_played_ms": 180000,
                            },
                        },
                    },
                ],
            }
            body = json.dumps(record).encode("utf-8")
            with contextlib.closing(store_db.open_store(db_path)) as conn:
                res = store_ingest.ingest_decoded(
                    conn,
                    body,
                    record,
                    now=1742050000,
                    registry=contract.load_registry(),
                )
                self.assertEqual(res.accepted, 2)

            plays = ins_read.load_plays(db_path)
            report = ins_cleanup.suggest_cleanups(plays)
            self.assertEqual(len(report.suggestions), 2)

            missing = ins_cleanup.CleanupSuggestion(
                rule="remaster_track",
                kind="amend",
                submission_client="scrobbler",
                play_id="99999999-2222-4333-8444-555555555555",
                listened_at=1742041900,
                artist="Ghost",
                track="Missing (2011 Remaster)",
                album=None,
                amend={"track_name": "Missing"},
                reason="missing play test",
            )
            applied = ins_cleanup.apply_suggestions(
                db_path,
                (*report.suggestions, missing),
                now=1742050100,
            )
            self.assertEqual(applied.applied, 2)
            self.assertEqual(len(applied.applied_ids), 2)
            for cid in applied.applied_ids:
                self.assertIsNotNone(store_correct.ID_PATTERN.fullmatch(cid))
            self.assertEqual(len(applied.failed), 1)
            self.assertIn("99999999-2222-4333-8444-555555555555", applied.failed[0])

            updated = ins_read.load_plays(db_path)
            self.assertEqual(len(updated), 1)
            self.assertEqual(updated[0].track, "Harbor Lights")
            self.assertEqual(updated[0].album, "Tidepool")

            # Applying a non-empty sequence with default now=None uses current time.
            default_now_res = ins_cleanup.apply_suggestions(db_path, (missing,))
            self.assertEqual(default_now_res.applied, 0)
            self.assertEqual(len(default_now_res.failed), 1)

    def test_apply_suggestions_empty_short_circuits_without_opening_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing_db = Path(tmp) / "does_not_exist.sqlite3"
            noop = ins_cleanup.apply_suggestions(missing_db, ())
            self.assertEqual(noop, ins_cleanup.ApplyResult(0, (), ()))
            self.assertFalse(missing_db.exists())


if __name__ == "__main__":  # pragma: no cover - direct unittest entry point
    unittest.main()
