"""Tests for rl_types: the view JSON each sample under live/fixtures/views/ holds."""

from __future__ import annotations

import dataclasses
import json
import unittest

import _rl_fixtures
import rl_types


class ViewJsonSamplesTest(unittest.TestCase):
    def test_each_sample_file_is_the_json_of_its_view(self) -> None:
        views = _rl_fixtures.fixture_views()
        files = sorted(path.stem for path in _rl_fixtures.VIEWS_DIR.glob("*.json"))
        self.assertEqual(files, sorted(views))
        for name, view in views.items():
            with self.subTest(view=name):
                path = _rl_fixtures.VIEWS_DIR / f"{name}.json"
                expected = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(rl_types.view_json(view), expected)

    def test_the_playing_sample_holds_the_expected_view(self) -> None:
        view = _rl_fixtures.fixture_views()["playing-timed"]
        self.assertEqual(
            rl_types.view_json(view),
            {
                "state": "playing",
                "position_seconds": 61.25,
                "rate": 1.0,
                "track": {
                    "artist": "The Paper Lanterns",
                    "title": "Harbor Lights at Noon",
                    "album": "Saltwater Almanac",
                    "duration_seconds": 214.0,
                    "media_type": "music",
                    "year": 2019,
                    "favorited": True,
                },
                "key": "k_3f2b8c1e9a4d",
                "lyrics": "timed",
                "art": True,
                "artist_panel": False,
                "artist": False,
                "ended": False,
            },
        )


class ViewJsonShapeTest(unittest.TestCase):
    def test_idle_carries_only_its_state_and_ended(self) -> None:
        view = rl_types.View("idle", 30.0, 1.0, _rl_fixtures.now_record(), None, False)
        self.assertEqual(rl_types.view_json(view), {"state": "idle", "ended": False})

    def test_none_values_are_omitted_from_the_track(self) -> None:
        record = _rl_fixtures.now_record(album=None, duration_s=None)
        info = rl_types.TrackInfo("k_000000000001", "none", False, False, False)
        track = rl_types.view_json(
            rl_types.View("paused", 1.0, 1.0, record, info, False)
        )["track"]
        self.assertEqual(
            track,
            {
                "artist": "The Paper Lanterns",
                "title": "Harbor Lights at Noon",
                "media_type": "music",
            },
        )

    def test_the_year_and_favorited_flag_are_carried(self) -> None:
        record = _rl_fixtures.now_record(year=2021, favorited=True)
        track = rl_types.track_json(record)
        self.assertEqual((track["year"], track["favorited"]), (2021, True))

    def test_a_false_favorited_flag_is_sent(self) -> None:
        track = rl_types.track_json(_rl_fixtures.now_record(favorited=False))
        self.assertIs(track["favorited"], False)
        self.assertNotIn("year", track)

    def test_a_year_alone_is_sent_without_a_favorited_flag(self) -> None:
        track = rl_types.track_json(_rl_fixtures.now_record(year=1999))
        self.assertEqual(track["year"], 1999)
        self.assertNotIn("favorited", track)

    def test_neither_key_is_sent_when_the_record_has_neither(self) -> None:
        track = rl_types.track_json(_rl_fixtures.now_record())
        self.assertNotIn("year", track)
        self.assertNotIn("favorited", track)

    def test_a_view_without_track_info_carries_no_key(self) -> None:
        view = rl_types.View("stale", 5.0, 1.0, _rl_fixtures.now_record(), None, False)
        self.assertEqual(
            set(rl_types.view_json(view)),
            {"state", "position_seconds", "rate", "track", "ended"},
        )

    def test_a_view_without_a_record_carries_no_track(self) -> None:
        view = rl_types.View("stale", 5.0, 1.0, None, None, False)
        self.assertEqual(
            rl_types.view_json(view),
            {"state": "stale", "position_seconds": 5.0, "rate": 1.0, "ended": False},
        )

    def test_a_saved_nudge_is_carried_and_zero_is_left_out(self) -> None:
        record = _rl_fixtures.now_record()
        nudged = rl_types.TrackInfo("k_01", "timed", False, False, False, -250)
        view = rl_types.View("playing", 1.0, 1.0, record, nudged, False)
        self.assertEqual(rl_types.view_json(view)["lyrics_offset_ms"], -250)
        plain = rl_types.TrackInfo("k_01", "timed", False, False, False)
        view = rl_types.View("playing", 1.0, 1.0, record, plain, False)
        self.assertNotIn("lyrics_offset_ms", rl_types.view_json(view))

    def test_an_offset_is_clamped_to_the_limit(self) -> None:
        limit = rl_types.OFFSET_LIMIT_MS
        self.assertEqual(limit, 60_000)
        self.assertEqual(rl_types.clamp_offset_ms(limit + 1), limit)
        self.assertEqual(rl_types.clamp_offset_ms(-limit - 1), -limit)
        self.assertEqual(rl_types.clamp_offset_ms(-5), -5)

    def test_the_rate_is_the_views(self) -> None:
        record = _rl_fixtures.now_record(rate=2.0)
        view = rl_types.View("playing", 3.0, 2.0, record, None, False)
        self.assertEqual(rl_types.view_json(view)["rate"], 2.0)


class ValueTypesTest(unittest.TestCase):
    def test_every_value_type_is_frozen(self) -> None:
        word = rl_types.Word(1200, "harbor")
        with self.assertRaises(dataclasses.FrozenInstanceError):
            word.ms = 0  # type: ignore[misc]  # the assignment is the assertion

    def test_lyrics_and_art_build(self) -> None:
        line = rl_types.Line(1200, "harbor lights", (rl_types.Word(1200, "harbor"),))
        timed = rl_types.TimedLyrics((line,))
        self.assertEqual(timed.lines[0].words[0].text, "harbor")
        self.assertEqual(rl_types.UntimedLyrics("tide").text, "tide")
        art = rl_types.Art(_rl_fixtures.tiny_png(), "image/png")
        self.assertEqual(art.content_type, "image/png")


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
