"""Unit tests for `ins_discover`: deep-cut and rediscovery analytics."""

from __future__ import annotations

import datetime
import json
import sys
import unittest
from pathlib import Path

_SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import ins_discover  # noqa: E402
import ins_read  # noqa: E402


def _ts(year: int, month: int, day: int, hour: int = 12, minute: int = 0) -> int:
    """Build a UTC Unix timestamp for test fixtures."""
    dt = datetime.datetime(year, month, day, hour, minute, tzinfo=datetime.timezone.utc)
    return int(dt.timestamp())


def _play(
    listened_at: int,
    artist: str = "Glass Harbor",
    track: str = "Harbor Lights",
    album: str | None = "Tidepool",
    *,
    heard_ms: int | None = None,
    length_ms: int | None = 200_000,
    counted: bool = True,
) -> ins_read.PlayRecord:
    """Create a synthetic `PlayRecord` with sensible defaults."""
    return ins_read.PlayRecord(
        submission_client="scrobbler",
        play_id="p1",
        listened_at=listened_at,
        artist=artist,
        track=track,
        album=album,
        heard_ms=heard_ms,
        length_ms=length_ms,
        counted=counted,
    )


class TestOnThisDay(unittest.TestCase):
    """Tests for `on_this_day` historical anniversaries."""

    def test_prior_years_only_by_default_sorted_newest_first(self) -> None:
        plays = [
            _play(_ts(2026, 4, 10), "Glass Harbor", "Harbor Lights"),
            _play(_ts(2025, 4, 10, 10), "Glass Harbor", "Harbor Lights"),
            _play(_ts(2025, 4, 10, 11), "Glass Harbor", "Foghorn"),
            _play(_ts(2025, 4, 10, 12), "Velvet Signal", "Static"),
            _play(_ts(2025, 4, 10, 13), "Amber Compass", "North"),
            # Uncounted play on matching date must be ignored.
            _play(_ts(2025, 4, 10, 14), "Amber Compass", "Skipped", counted=False),
            # Different day must be ignored.
            _play(_ts(2025, 4, 11, 10), "Glass Harbor", "Other"),
            _play(_ts(2023, 4, 10, 9), "Cedar Drift", "Pine"),
        ]
        report = ins_discover.on_this_day(
            plays, target_date=datetime.date(2026, 4, 10), top=2
        )

        self.assertEqual((report.month, report.day, report.target_year), (4, 10, 2026))
        self.assertEqual([y.year for y in report.years], [2025, 2023])

        y2025 = report.years[0]
        self.assertEqual(y2025.total_plays, 4)
        self.assertEqual(
            y2025.top_artists,
            (
                ins_discover.RankedCount("Glass Harbor", 2),
                ins_discover.RankedCount("Amber Compass", 1),
            ),
        )
        self.assertEqual(len(y2025.top_tracks), 2)
        self.assertEqual(
            y2025.top_tracks[0],
            ins_discover.RankedTrack("Amber Compass", "North", 1),
        )

        data = json.loads(json.dumps(report.to_dict()))
        self.assertEqual(data["target_year"], 2026)
        self.assertEqual(len(data["years"]), 2)

    def test_include_target_year_includes_current_but_excludes_future(self) -> None:
        plays = [
            _play(_ts(2027, 4, 10), "Future Band", "Tomorrow"),
            _play(_ts(2026, 4, 10), "Glass Harbor", "Today"),
            _play(_ts(2024, 4, 10), "Glass Harbor", "Past"),
        ]
        report = ins_discover.on_this_day(
            plays, target_date=datetime.date(2026, 4, 10), include_target_year=True
        )
        self.assertEqual([y.year for y in report.years], [2026, 2024])

    def test_normalization_merges_variants_and_picks_canonical_spelling(self) -> None:
        plays = [
            _play(_ts(2024, 6, 1, 10), "glass harbor", "harbor lights"),
            _play(_ts(2024, 6, 1, 11), "Glass Harbor", "Harbor Lights"),
            _play(_ts(2024, 6, 1, 12), "  Glass   Harbor ", "Harbor Lights"),
        ]
        report = ins_discover.on_this_day(plays, target_date=datetime.date(2025, 6, 1))
        self.assertEqual(report.years[0].top_artists[0].name, "Glass Harbor")
        self.assertEqual(report.years[0].top_artists[0].plays, 3)
        self.assertEqual(report.years[0].top_tracks[0].track, "Harbor Lights")

    def test_empty_input_and_invalid_top(self) -> None:
        empty = ins_discover.on_this_day([], target_date=datetime.date(2026, 1, 1))
        self.assertEqual(empty.years, ())
        with self.assertRaises(ValueError):
            ins_discover.on_this_day([], target_date=datetime.date(2026, 1, 1), top=0)


class TestForgottenFavorites(unittest.TestCase):
    """Tests for `forgotten_favorites` artist and album rediscovery."""

    def test_filters_and_ranks_artists_and_albums(self) -> None:
        ref = datetime.date(2026, 6, 1)
        old_a = _ts(2024, 1, 1)  # 882 days before ref
        old_b = _ts(2024, 6, 1)  # 730 days before ref
        boundary = _ts(2025, 6, 1)  # exactly 365 days before ref (included)
        recent = _ts(2025, 6, 2)  # 364 days before ref (excluded)
        future = _ts(2026, 7, 1)  # after ref (ignored)

        plays: list[ins_read.PlayRecord] = [
            *[_play(old_b + i * 60, "Glass Harbor", "T", "Tidepool") for i in range(4)],
            *[
                _play(old_a + i * 60, "Velvet Signal", "T", "Night Ferry")
                for i in range(3)
            ],
            *[_play(boundary + i * 60, "Copper Lantern", "T", None) for i in range(3)],
            *[
                _play(old_a + i * 60, "Amber Compass", "T", "Paper Horizon")
                for i in range(2)
            ],
            _play(recent, "Amber Compass", "T", "Paper Horizon"),
            # Cedar Drift: 2 counted + 5 uncounted + 2 future -> below min_plays=3
            *[_play(old_a + i * 60, "Cedar Drift", "T", "Pine") for i in range(2)],
            *[
                _play(old_a + i * 60, "Cedar Drift", "T", "Pine", counted=False)
                for i in range(5)
            ],
            *[_play(future + i * 60, "Cedar Drift", "T", "Pine") for i in range(2)],
        ]

        report = ins_discover.forgotten_favorites(
            plays, reference_date=ref, quiet_days=365, min_plays=3, top=2
        )
        self.assertEqual(
            [a.artist for a in report.artists], ["Glass Harbor", "Velvet Signal"]
        )
        self.assertEqual(report.artists[0].lifetime_plays, 4)
        self.assertEqual(report.artists[0].last_played_date, datetime.date(2024, 6, 1))
        self.assertEqual(report.artists[0].days_since, 730)

        full = ins_discover.forgotten_favorites(
            plays, reference_date=ref, quiet_days=365, min_plays=3, top=5
        )
        self.assertEqual(
            [a.artist for a in full.artists],
            ["Glass Harbor", "Velvet Signal", "Copper Lantern"],
        )
        self.assertEqual(
            [(a.artist, a.album) for a in full.albums],
            [("Glass Harbor", "Tidepool"), ("Velvet Signal", "Night Ferry")],
        )

        data = json.loads(json.dumps(report.to_dict()))
        self.assertEqual(data["reference_date"], "2026-06-01")
        self.assertEqual(data["artists"][0]["last_played_date"], "2024-06-01")

    def test_invalid_parameters_raise(self) -> None:
        ref = datetime.date(2026, 6, 1)
        with self.assertRaises(ValueError):
            ins_discover.forgotten_favorites([], reference_date=ref, quiet_days=0)
        with self.assertRaises(ValueError):
            ins_discover.forgotten_favorites([], reference_date=ref, min_plays=0)
        with self.assertRaises(ValueError):
            ins_discover.forgotten_favorites([], reference_date=ref, top=0)


class TestAlbumSessions(unittest.TestCase):
    """Tests for `album_sessions` listener style and album session detection."""

    def test_sessions_handle_gaps_none_albums_repeats_and_unsorted_input(self) -> None:
        base = _ts(2026, 5, 1, 10, 0)
        plays = [
            # Unsorted Session 1: 4 distinct tracks + 1 repeat = 5 plays on Tidepool
            _play(base + 600, "Glass Harbor", "Salt", "Tidepool"),
            _play(base + 0, "Glass Harbor", "Harbor", "Tidepool"),
            _play(base + 300, "Glass Harbor", "Foghorn", "Tidepool"),
            _play(base + 900, "Glass Harbor", "Beacon", "Tidepool"),
            _play(base + 1200, "Glass Harbor", "Beacon", "Tidepool"),
            # 20-minute gap (> 15) breaks session; only 2 distinct tracks next
            _play(base + 2400, "Glass Harbor", "Harbor", "Tidepool"),
            _play(base + 2600, "Glass Harbor", "Harbor", "Tidepool"),
            _play(base + 2800, "Glass Harbor", "Harbor", "Tidepool"),
            _play(base + 3000, "Glass Harbor", "Foghorn", "Tidepool"),
            # album=None closes session
            _play(base + 3100, "Glass Harbor", "Single", None),
            # Uncounted play ignored
            _play(base + 3150, "Velvet Signal", "Skip", "Night Ferry", counted=False),
            # Session 2: 4 distinct tracks right at the 15-minute gap boundary
            _play(base + 4000, "Velvet Signal", "T1", "Night Ferry"),
            _play(base + 4900, "Velvet Signal", "T2", "Night Ferry"),
            _play(base + 5200, "Velvet Signal", "T3", "Night Ferry"),
            _play(base + 5500, "Velvet Signal", "T4", "Night Ferry"),
            # Switching album closes Session 2 and starts a non-qualifying 1-track run
            _play(base + 5600, "Cedar Drift", "Solo", "Pine"),
        ]

        report = ins_discover.album_sessions(
            plays, min_tracks=4, max_gap_minutes=15, top=1
        )
        self.assertEqual(report.total_counted_plays, 15)
        self.assertEqual(report.session_plays, 9)
        self.assertAlmostEqual(report.session_share, 9 / 15)
        self.assertEqual(report.session_count, 2)
        self.assertEqual(report.style_label, "Album Listener")
        self.assertEqual(
            report.top_albums,
            (ins_discover.AlbumSessionSummary("Glass Harbor", "Tidepool", 1, 5),),
        )

        data = json.loads(json.dumps(report.to_dict()))
        self.assertEqual(data["style_label"], "Album Listener")
        self.assertEqual(len(data["top_albums"]), 1)

    def test_style_labels_cover_all_tiers(self) -> None:
        base = _ts(2026, 5, 2, 10, 0)
        none_rep = ins_discover.album_sessions([])
        self.assertEqual(none_rep.style_label, "No Plays")
        self.assertEqual(none_rep.session_share, 0.0)

        hopper = [
            _play(base + i * 60, f"Artist {i}", "T1", f"Alb {i}") for i in range(5)
        ]
        hopper_rep = ins_discover.album_sessions(hopper)
        self.assertEqual(hopper_rep.style_label, "Track Hopper")
        self.assertEqual(hopper_rep.session_count, 0)

        balanced = [
            _play(base, "Glass Harbor", "T1", "Tidepool"),
            _play(base + 60, "Glass Harbor", "T2", "Tidepool"),
            *[_play(base + 2000 + i * 60, f"Solo {i}", "S", None) for i in range(6)],
        ]
        balanced_rep = ins_discover.album_sessions(balanced, min_tracks=2)
        self.assertEqual(balanced_rep.style_label, "Balanced Listener")
        self.assertAlmostEqual(balanced_rep.session_share, 0.25)

    def test_long_track_length_subtracted_from_inter_track_gap(self) -> None:
        base = _ts(2026, 5, 2, 12, 0)
        # 20-minute epic track followed 1220s later -> gap is 20s (<= 900s), stays in session.
        plays = [
            _play(base, "Glass Harbor", "Epic", "Tidepool", length_ms=1_200_000),
            _play(base + 1220, "Glass Harbor", "Finale", "Tidepool", length_ms=200_000),
        ]
        rep = ins_discover.album_sessions(plays, min_tracks=2, max_gap_minutes=15)
        self.assertEqual(rep.session_count, 1)
        self.assertEqual(rep.session_plays, 2)

    def test_invalid_parameters_raise(self) -> None:
        with self.assertRaises(ValueError):
            ins_discover.album_sessions([], min_tracks=1)
        with self.assertRaises(ValueError):
            ins_discover.album_sessions([], max_gap_minutes=0)
        with self.assertRaises(ValueError):
            ins_discover.album_sessions([], top=0)


class TestSkipAnalytics(unittest.TestCase):
    """Tests for `skip_analytics` skip-rate computation and ranking."""

    def test_computes_overall_and_top_skipped_tracks_and_artists(self) -> None:
        base = _ts(2026, 5, 3, 12, 0)
        plays = [
            # Unmeasured play (heard_ms=None) must be excluded entirely.
            _play(base, "Glass Harbor", "Unmeasured", heard_ms=None),
            # Uncounted play without length_ms must be excluded (not a confirmed skip).
            _play(
                base,
                "Glass Harbor",
                "Unknown Length",
                heard_ms=180_000,
                length_ms=None,
                counted=False,
            ),
            # Glass Harbor - Quick Bail: 3 attempts, 2 skips (10s, 20s) -> avg 15.0s
            _play(
                base + 1, "Glass Harbor", "Quick Bail", heard_ms=10_000, counted=False
            ),
            _play(
                base + 2, "Glass Harbor", "Quick Bail", heard_ms=20_000, counted=False
            ),
            _play(
                base + 3, "Glass Harbor", "Quick Bail", heard_ms=180_000, counted=True
            ),
            # Velvet Signal - False Start: 3 attempts, 3 skips (6s each) -> rate 1.0
            *[
                _play(
                    base + 4 + i,
                    "Velvet Signal",
                    "False Start",
                    heard_ms=6_000,
                    counted=False,
                )
                for i in range(3)
            ],
            # Cedar Drift - Keeper: 3 attempts, 0 skips -> excluded from top skipped
            *[
                _play(
                    base + 7 + i,
                    "Cedar Drift",
                    "Keeper",
                    heard_ms=200_000,
                    counted=True,
                )
                for i in range(3)
            ],
            # Amber Compass - Brief: 2 attempts, 2 skips -> below min_attempts=3
            *[
                _play(
                    base + 10 + i,
                    "Amber Compass",
                    "Brief",
                    heard_ms=4_000,
                    counted=False,
                )
                for i in range(2)
            ],
        ]

        report = ins_discover.skip_analytics(plays, min_attempts=3, top=5)
        self.assertEqual(report.measured_plays, 11)
        self.assertEqual(report.skipped_plays, 7)
        self.assertAlmostEqual(report.overall_skip_rate, 7 / 11)
        self.assertAlmostEqual(report.avg_skip_seconds, 8.0)

        self.assertEqual(
            [(t.artist, t.track, t.skips) for t in report.top_skipped_tracks],
            [("Velvet Signal", "False Start", 3), ("Glass Harbor", "Quick Bail", 2)],
        )
        self.assertAlmostEqual(report.top_skipped_tracks[1].avg_skip_seconds, 15.0)
        self.assertEqual(
            [(a.artist, a.attempts, a.skips) for a in report.top_skipped_artists],
            [("Velvet Signal", 3, 3), ("Glass Harbor", 3, 2)],
        )

        data = json.loads(json.dumps(report.to_dict()))
        self.assertEqual(data["measured_plays"], 11)
        self.assertEqual(len(data["top_skipped_tracks"]), 2)

    def test_no_measured_plays_and_zero_skips(self) -> None:
        empty = ins_discover.skip_analytics([])
        self.assertEqual((empty.measured_plays, empty.overall_skip_rate), (0, 0.0))
        self.assertEqual(empty.avg_skip_seconds, 0.0)

        no_skips = ins_discover.skip_analytics(
            [_play(_ts(2026, 5, 3), heard_ms=190_000, counted=True)], min_attempts=1
        )
        self.assertEqual((no_skips.measured_plays, no_skips.skipped_plays), (1, 0))
        self.assertEqual(no_skips.avg_skip_seconds, 0.0)
        self.assertEqual(no_skips.top_skipped_tracks, ())
        self.assertEqual(no_skips.top_skipped_artists, ())

    def test_invalid_parameters_raise(self) -> None:
        with self.assertRaises(ValueError):
            ins_discover.skip_analytics([], min_attempts=0)
        with self.assertRaises(ValueError):
            ins_discover.skip_analytics([], top=0)

    def test_forgotten_favorites_returns_empty_when_quiet_days_exceeds_date_range(
        self,
    ) -> None:
        sample_plays = [_play(_ts(2020, 1, 1), "Glass Harbor", "T", "Tidepool")]
        report = ins_discover.forgotten_favorites(
            sample_plays,
            reference_date=datetime.date(1, 1, 5),
            quiet_days=100,
            min_plays=1,
        )
        self.assertEqual(
            report,
            ins_discover.ForgottenReport(datetime.date(1, 1, 5), 100, 1, (), ()),
        )
        huge_report = ins_discover.forgotten_favorites(
            sample_plays,
            reference_date=datetime.date(2026, 1, 1),
            quiet_days=10**9,
            min_plays=1,
        )
        self.assertEqual((huge_report.artists, huge_report.albums), ((), ()))

    def test_utc_date_handles_epoch_and_far_future_timestamp(self) -> None:
        self.assertEqual(ins_discover._utc_date(0), datetime.date(1970, 1, 1))
        self.assertEqual(
            ins_discover._utc_date(253402300799), datetime.date(9999, 12, 31)
        )


if __name__ == "__main__":  # pragma: no cover - direct unittest entry point
    unittest.main()
