"""Tests for rc_stats: identity matching, streaks, Wrapped/Recap cards, personas, and multi-year."""

from __future__ import annotations

import datetime
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import recap  # noqa: E402, F401 - puts recap/src and shared modules on sys.path
import rc_stats  # noqa: E402
from rc_read import Listen  # noqa: E402


def ts(year: int, month: int, day: int, hour: int = 14, minute: int = 0) -> int:
    """UTC unix timestamp for a deterministic test date/time."""
    return int(
        datetime.datetime(
            year, month, day, hour, minute, tzinfo=datetime.UTC
        ).timestamp()
    )


def play(
    artist: str,
    track: str,
    at: int | None,
    *,
    album: str | None = "Album A",
    duration: int = 200,
    path: str | None = None,
    catalog_id: str | None = None,
    catalog_provider: str | None = None,
    mbid: str | None = None,
    source: str = "scrobbler",
    timed: bool = True,
    window_start: int | None = None,
    window_end: int | None = None,
) -> Listen:
    """One invented Listen record for pure stats tests."""
    return Listen(
        listened_at=at,
        artist=artist,
        track=track,
        album=album,
        duration_seconds=duration,
        file_path=path,
        catalog_id=catalog_id,
        recording_mbid=mbid,
        catalog_provider=catalog_provider,
        source=source,
        timed=timed,
        window_start=window_start,
        window_end=window_end,
    )


class RecapStatsTest(unittest.TestCase):
    def test_empty_period_returns_none(self) -> None:
        self.assertIsNone(
            rc_stats.build_recap((), period_label="2026", tz=datetime.UTC)
        )

    def test_totals_intro_closing_and_streaks(self) -> None:
        listens = (
            play("Band A", "First Song", ts(2026, 1, 1, 9), duration=180),
            play("Band A", "Second Song", ts(2026, 1, 2, 10), duration=240),
            play("Band B", "Third Song", ts(2026, 1, 3, 11), duration=300),
            play("Band B", "Last Song", ts(2026, 1, 10, 22), duration=120),
        )
        report = rc_stats.build_recap(listens, period_label="2026", tz=datetime.UTC)
        assert report is not None
        self.assertEqual(report.total_listens, 4)
        self.assertEqual(report.total_seconds, 840)
        self.assertEqual(report.active_days, 4)
        self.assertEqual(report.longest_streak_days, 3)
        assert report.intro_track is not None and report.closing_track is not None
        self.assertEqual(report.intro_track.track, "First Song")
        self.assertEqual(report.closing_track.track, "Last Song")

    def test_d2_track_and_compilation_album_matching(self) -> None:
        listens = (
            play(
                "Band A", "Track 1", ts(2026, 3, 1), album="Comp", path="/m/comp/01.mp3"
            ),
            play(
                "Band B", "Track 2", ts(2026, 3, 2), album="Comp", path="/m/comp/02.mp3"
            ),
            play(
                "Band A", "Track 1", ts(2026, 3, 3), album="Comp", path="/m/comp/01.mp3"
            ),
            play(
                "Band C",
                "Solo",
                ts(2026, 3, 4),
                album="Stream",
                catalog_id="17001",
                mbid="mb-1",
            ),
            play(
                "Band C",
                "Solo (Live)",
                ts(2026, 3, 5),
                album="Stream",
                catalog_id="17001",
                mbid="mb-1",
            ),
        )
        report = rc_stats.build_recap(listens, period_label="2026", tz=datetime.UTC)
        assert report is not None
        # Comp collapses to 1 album despite two different artists in the same folder.
        self.assertEqual(report.distinct_albums, 2)
        self.assertEqual(report.top_albums[0].album, "Comp")
        self.assertEqual(report.top_albums[0].listens, 3)
        self.assertEqual(report.top_albums[0].distinct_tracks, 2)
        # MBID collapses the two Band C listens into one track identity.
        self.assertEqual(report.distinct_tracks, 3)

    def test_ranking_by_time_vs_count(self) -> None:
        listens = (
            play("Short Hits", "Quick", ts(2026, 4, 1), duration=60),
            play("Short Hits", "Quick", ts(2026, 4, 2), duration=60),
            play("Epic Band", "Long Suite", ts(2026, 4, 3), duration=900),
        )
        by_count = rc_stats.build_recap(
            listens, period_label="2026", rank_by="count", tz=datetime.UTC
        )
        by_time = rc_stats.build_recap(
            listens, period_label="2026", rank_by="time", tz=datetime.UTC
        )
        assert by_count is not None and by_time is not None
        self.assertEqual(by_count.top_artists[0].artist, "Short Hits")
        self.assertEqual(by_time.top_artists[0].artist, "Epic Band")

    def test_artist_trading_cards_and_monthly_eras(self) -> None:
        listens = (
            play("Winter Band", "Snow", ts(2026, 1, 5), duration=200),
            play("Winter Band", "Snow", ts(2026, 1, 6), duration=200),
            play("Summer Band", "Sun", ts(2026, 7, 10), duration=200),
        )
        report = rc_stats.build_recap(listens, period_label="2026", tz=datetime.UTC)
        assert report is not None
        card = report.top_artists[0]
        self.assertEqual(card.artist, "Winter Band")
        self.assertEqual(card.distinct_days, 2)
        self.assertEqual(card.first_heard_date, "2026-01-05")
        self.assertEqual(card.top_track, "Snow")
        self.assertEqual(
            [(m.month, m.top_artist) for m in report.monthly],
            [("2026-01", "Winter Band"), ("2026-07", "Summer Band")],
        )

    def test_listening_persona_archetypes(self) -> None:
        night = tuple(play("Owl", f"T{i}", ts(2026, 2, 1 + i, 23)) for i in range(6))
        night_r = rc_stats.build_recap(night, period_label="2026", tz=datetime.UTC)
        assert night_r is not None
        self.assertEqual(night_r.persona.name, "Night Owl")
        repeat = tuple(
            play("Loop", "Anthem", ts(2026, 2, 1 + i, 14)) for i in range(10)
        )
        repeat_r = rc_stats.build_recap(repeat, period_label="2026", tz=datetime.UTC)
        assert repeat_r is not None
        self.assertEqual(repeat_r.persona.name, "Repeat Devotee")
        album_fan = tuple(
            play("Albumist", f"Track {i}", ts(2026, 2, 1 + i, 14), album="Full LP")
            for i in range(8)
        )
        album_r = rc_stats.build_recap(album_fan, period_label="2026", tz=datetime.UTC)
        assert album_r is not None
        self.assertEqual(album_r.persona.name, "Album Listener")
        explorer = tuple(
            play(f"Artist {i}", f"Song {i}", ts(2026, 2, 1 + i, 14), album=f"LP {i}")
            for i in range(8)
        )
        explorer_r = rc_stats.build_recap(
            explorer, period_label="2026", tz=datetime.UTC
        )
        assert explorer_r is not None
        self.assertEqual(explorer_r.persona.name, "Explorer")

    def test_discoveries_and_multi_year_time_machine(self) -> None:
        all_listens = (
            play("Returning", "Old", ts(2025, 6, 1), album="Old LP"),
            play("Returning", "Again", ts(2026, 2, 1), album="Old LP"),
            play("Brand New", "Fresh", ts(2026, 3, 1), album="New LP"),
        )
        period = all_listens[1:]
        report = rc_stats.build_recap(
            period, all_listens=all_listens, period_label="2026", tz=datetime.UTC
        )
        assert report is not None
        self.assertEqual(report.new_artists, 1)
        self.assertEqual(report.returning_artists, 1)
        self.assertEqual([y.year for y in report.yearly_history], [2025, 2026])

    def test_filter_by_year_and_date_range(self) -> None:
        listens = (
            play("A", "2025", ts(2025, 12, 31, 23)),
            play("B", "2026-Jan", ts(2026, 1, 15, 12)),
            play("C", "2026-Jun", ts(2026, 6, 15, 12)),
        )
        only_2026 = rc_stats.filter_listens(
            listens,
            start=datetime.date(2026, 1, 1),
            end=datetime.date(2026, 12, 31),
            tz=datetime.UTC,
        )
        self.assertEqual([r.track for r in only_2026], ["2026-Jan", "2026-Jun"])
        only_jan = rc_stats.filter_listens(
            listens,
            start=datetime.date(2026, 1, 1),
            end=datetime.date(2026, 1, 31),
            tz=datetime.UTC,
        )
        self.assertEqual([r.track for r in only_jan], ["2026-Jan"])

    def test_album_identity_groups_by_catalog_only_for_apple_music(self) -> None:
        legacy = play(
            "Apple Band", "T1", ts(2026, 5, 1), album="LP", catalog_id="17001"
        )
        apple = play(
            "Apple Band",
            "T2",
            ts(2026, 5, 2),
            album="LP",
            catalog_id="17001",
            catalog_provider="apple_music",
        )
        sp1 = play(
            "Spotify Band",
            "Track 1",
            ts(2026, 5, 3),
            album="Night Drive",
            catalog_id="sp-track-1",
            catalog_provider="spotify",
        )
        sp2 = play(
            "Spotify Band",
            "Track 2",
            ts(2026, 5, 4),
            album="Night Drive",
            catalog_id="sp-track-2",
            catalog_provider="spotify",
        )
        yt1 = play(
            "YT Band",
            "Cut A",
            ts(2026, 5, 5),
            album="Live Session",
            catalog_id="yt-vid-1",
            catalog_provider="youtube_music",
        )
        yt2 = play(
            "YT Band",
            "Cut B",
            ts(2026, 5, 6),
            album="Live Session",
            catalog_id="yt-vid-2",
            catalog_provider="youtube_music",
        )
        self.assertEqual(rc_stats.album_identity(legacy), ("catalog", "17001"))
        self.assertEqual(rc_stats.album_identity(apple), ("catalog", "17001"))
        sp1_id = rc_stats.album_identity(sp1)
        yt1_id = rc_stats.album_identity(yt1)
        assert sp1_id is not None and yt1_id is not None
        self.assertEqual(sp1_id[0], "names")
        self.assertEqual(sp1_id, rc_stats.album_identity(sp2))
        self.assertEqual(yt1_id[0], "names")
        self.assertEqual(yt1_id, rc_stats.album_identity(yt2))

        report = rc_stats.build_recap(
            (legacy, apple, sp1, sp2, yt1, yt2), period_label="2026", tz=datetime.UTC
        )
        assert report is not None
        self.assertEqual(report.distinct_albums, 3)
        self.assertEqual(
            {a.album: a.distinct_tracks for a in report.top_albums},
            {"LP": 2, "Night Drive": 2, "Live Session": 2},
        )

    def test_sources_breakdown_and_untimed_exclusion_from_clock(self) -> None:
        listens = (
            play("Desk Band", "Morning", ts(2026, 2, 5, 10), duration=180),
            play("Desk Band", "Noon", ts(2026, 2, 6, 10), duration=180),
            play(
                "Stream Band",
                "Radio",
                ts(2026, 2, 7, 11),
                duration=240,
                source="spotify",
            ),
            play(
                "Pocket Band",
                "Commute",
                ts(2026, 2, 10, 14),
                duration=200,
                source="iphone_sync",
                timed=True,
                window_start=ts(2026, 2, 1, 0),
                window_end=ts(2026, 2, 15, 23),
            ),
            play(
                "Pocket Band",
                "Commute",
                None,
                duration=200,
                source="iphone_sync",
                timed=False,
                window_start=ts(2026, 2, 1, 0),
                window_end=ts(2026, 2, 15, 23),
            ),
            play(
                "Pocket Band",
                "Commute",
                None,
                duration=200,
                source="iphone_sync",
                timed=False,
                window_start=ts(2026, 2, 1, 0),
                window_end=ts(2026, 2, 15, 23),
            ),
        )
        report = rc_stats.build_recap(listens, period_label="2026", tz=datetime.UTC)
        assert report is not None
        self.assertEqual(report.total_listens, 6)
        self.assertEqual(report.total_seconds, 1200)
        self.assertEqual(
            report.sources,
            (
                rc_stats.SourceSummary("iphone_sync", "iPhone (Finder Sync)", 3, 600),
                rc_stats.SourceSummary("scrobbler", "Mac (Apple Music)", 2, 360),
                rc_stats.SourceSummary("spotify", "spotify", 1, 240),
            ),
        )
        self.assertEqual(report.top_tracks[0].track, "Commute")
        self.assertEqual(report.top_tracks[0].listens, 3)
        self.assertEqual(report.top_artists[0].artist, "Pocket Band")
        self.assertEqual(report.top_artists[0].listens, 3)
        self.assertEqual(report.top_artists[0].distinct_days, 1)
        self.assertEqual(report.top_artists[0].first_heard_date, "2026-02-10")
        self.assertEqual(report.monthly[0].listens, 6)
        # Untimed plays (window_end on 2026-02-15 23:00) must not enter clock/day stats.
        self.assertEqual(sum(c for _, c in report.by_hour), 4)
        self.assertEqual(dict(report.by_hour)[23], 0)
        self.assertEqual(sum(c for _, c in report.by_weekday), 4)
        self.assertEqual(report.active_days, 4)
        self.assertEqual(report.longest_streak_days, 3)
        self.assertEqual(report.busiest_day, ("2026-02-05", 1))
        assert report.intro_track is not None and report.closing_track is not None
        self.assertEqual(report.intro_track.date, "2026-02-05")
        self.assertEqual(report.closing_track.date, "2026-02-10")

    def test_untimed_only_period_produces_null_timed_fields(self) -> None:
        listens = (
            play(
                "Pocket Band",
                "Subway Loop",
                None,
                duration=210,
                source="iphone_sync",
                timed=False,
                window_start=ts(2026, 3, 1, 0),
                window_end=ts(2026, 3, 20, 23),
            ),
            play(
                "Pocket Band",
                "Subway Loop",
                None,
                duration=210,
                source="iphone_sync",
                timed=False,
                window_start=ts(2026, 3, 1, 0),
                window_end=ts(2026, 3, 20, 23),
            ),
        )
        report = rc_stats.build_recap(listens, period_label="2026", tz=datetime.UTC)
        assert report is not None
        self.assertEqual(report.total_listens, 2)
        self.assertEqual(report.total_seconds, 420)
        self.assertEqual(report.active_days, 0)
        self.assertEqual(report.longest_streak_days, 0)
        self.assertIsNone(report.busiest_day)
        self.assertIsNone(report.intro_track)
        self.assertIsNone(report.closing_track)
        self.assertEqual(report.top_artists[0].distinct_days, 0)
        self.assertIsNone(report.top_artists[0].first_heard_date)
        self.assertEqual(sum(c for _, c in report.by_hour), 0)
        self.assertEqual(sum(c for _, c in report.by_weekday), 0)
        self.assertEqual(
            report.sources,
            (rc_stats.SourceSummary("iphone_sync", "iPhone (Finder Sync)", 2, 420),),
        )
