"""Tests for rl_offsets: the saved lyrics nudges, how a nudge shifts stamps, the request.

Every path is invented under a temporary home; no real config folder is read or written.
"""

from __future__ import annotations

import json
import os
import stat
import unittest
from unittest import mock

import _relay_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import _rl_fixtures
import rl_offsets
import store_config
from hypothesis import given
from hypothesis import strategies as st
from rl_types import Line, TimedLyrics, UntimedLyrics, Word


SONG = "/Music/The Paper Lanterns/Saltwater Almanac/03 Harbor Lights at Noon.mp3"
OTHER = "/Music/The Paper Lanterns/Saltwater Almanac/04 Tidewater.mp3"


def timed(tag_ms: int = 0) -> TimedLyrics:
    """Invented timed lyrics: a worded line at 1 s and a plain one at 5 s."""
    words = (Word(1000, "Harbor"), Word(1400, "lights"))
    lines = (Line(1000, "Harbor lights", words), Line(5000, "Lanterns low", ()))
    return TimedLyrics(lines, tag_ms=tag_ms)


class ShiftLyricsTest(unittest.TestCase):
    def test_a_positive_total_shows_lyrics_sooner(self) -> None:
        shifted = rl_offsets.shift_lyrics(timed(tag_ms=200), 300)
        assert isinstance(shifted, TimedLyrics)
        self.assertEqual([line.ms for line in shifted.lines], [500, 4500])
        self.assertEqual([word.ms for word in shifted.lines[0].words], [500, 900])
        self.assertEqual(shifted.tag_ms, 0)

    def test_a_negative_total_shows_lyrics_later(self) -> None:
        shifted = rl_offsets.shift_lyrics(timed(), -250)
        assert isinstance(shifted, TimedLyrics)
        self.assertEqual([line.ms for line in shifted.lines], [1250, 5250])

    def test_a_stamp_shifted_below_zero_is_zero(self) -> None:
        shifted = rl_offsets.shift_lyrics(timed(), 1200)
        assert isinstance(shifted, TimedLyrics)
        self.assertEqual([line.ms for line in shifted.lines], [0, 3800])
        self.assertEqual([word.ms for word in shifted.lines[0].words], [0, 200])

    def test_the_tag_and_the_nudge_are_each_clamped(self) -> None:
        shifted = rl_offsets.shift_lyrics(timed(tag_ms=-900_000), -900_000)
        assert isinstance(shifted, TimedLyrics)
        self.assertEqual(shifted.lines[0].ms, 1000 + 2 * rl_offsets.LIMIT_MS)

    def test_a_zero_total_and_untimed_or_no_lyrics_are_unchanged(self) -> None:
        lyrics = timed(tag_ms=250)
        self.assertIs(rl_offsets.shift_lyrics(lyrics, -250), lyrics)
        untimed = UntimedLyrics("Harbor lights")
        self.assertIs(rl_offsets.shift_lyrics(untimed, 500), untimed)
        self.assertIsNone(rl_offsets.shift_lyrics(None, 500))

    @given(
        st.lists(st.integers(0, 10**7), min_size=1, max_size=20),
        st.integers(-(10**6), 10**6),
        st.integers(-(10**6), 10**6),
    )
    def test_any_shift_keeps_the_stamps_in_order(
        self, stamps: list[int], tag: int, nudge: int
    ) -> None:
        stamps.sort()
        words = tuple(Word(ms, "w") for ms in stamps)
        lyrics = TimedLyrics(tuple(Line(ms, "w", words) for ms in stamps), tag_ms=tag)
        shifted = rl_offsets.shift_lyrics(lyrics, nudge)
        assert isinstance(shifted, TimedLyrics)
        times = [line.ms for line in shifted.lines]
        self.assertEqual(times, sorted(times))
        self.assertTrue(all(ms >= 0 for ms in times))
        for line in shifted.lines:
            word_times = [word.ms for word in line.words]
            self.assertEqual(word_times, sorted(word_times))


class NextNudgeTest(unittest.TestCase):
    def test_each_step(self) -> None:
        self.assertEqual(rl_offsets.next_nudge(0, "earlier"), rl_offsets.STEP_MS)
        self.assertEqual(rl_offsets.next_nudge(0, "later"), -rl_offsets.STEP_MS)
        self.assertEqual(rl_offsets.next_nudge(750, "reset"), 0)

    def test_a_step_never_passes_the_limit(self) -> None:
        limit = rl_offsets.LIMIT_MS
        self.assertEqual(rl_offsets.next_nudge(limit, "earlier"), limit)
        self.assertEqual(rl_offsets.next_nudge(-limit, "later"), -limit)


class ParseRequestTest(unittest.TestCase):
    def test_a_well_formed_request(self) -> None:
        for step in ("earlier", "later", "reset"):
            body = json.dumps({"key": "k_01", "step": step}).encode()
            self.assertEqual(rl_offsets.parse_request(body), ("k_01", step))

    def test_a_malformed_request_is_none(self) -> None:
        bodies = (
            b"\xff",
            b"not json",
            b"[1]",
            json.dumps({"key": "k_01"}).encode(),
            json.dumps({"key": "k_01", "step": "sooner"}).encode(),
            json.dumps({"key": 1, "step": "later"}).encode(),
            json.dumps({"key": "k_01", "step": 250}).encode(),
            json.dumps({"key": "k_01", "step": "later", "ms": 250}).encode(),
            b"[" * 400 + b"]" * 400,
        )
        for body in bodies:
            with self.subTest(body=body[:40]):
                self.assertIsNone(rl_offsets.parse_request(body))


class ParsePropertyTest(unittest.TestCase):
    @given(st.binary(max_size=rl_offsets.MAX_REQUEST_BYTES))
    def test_fuzz_parse_request(self, body: bytes) -> None:
        parsed = rl_offsets.parse_request(body)
        if parsed is not None:
            key, step = parsed
            self.assertIsInstance(key, str)
            self.assertIn(step, ("earlier", "later", "reset"))

    @given(st.recursive(st.none() | st.booleans() | st.integers() | st.text(),
                        lambda inner: st.lists(inner) | st.dictionaries(st.text(), inner),
                        max_leaves=20))  # fmt: skip
    def test_fuzz_offsets_of(self, document: object) -> None:
        offsets = rl_offsets.offsets_of(document)
        if offsets is not None:
            self.assertTrue(all(ms != 0 for ms in offsets.values()))
            self.assertTrue(
                all(abs(ms) <= rl_offsets.LIMIT_MS for ms in offsets.values())
            )

    @given(
        st.dictionaries(st.text(min_size=1), st.integers(-60_000, 60_000), max_size=20)
    )
    def test_any_saved_table_reads_back(self, offsets: dict[str, int]) -> None:
        document = json.loads(rl_offsets.table_bytes(offsets))
        expected = {path: ms for path, ms in offsets.items() if ms != 0}
        self.assertEqual(rl_offsets.offsets_of(document), expected)


class TableCase(unittest.TestCase):
    def setUp(self) -> None:
        self.home = _rl_fixtures.temp_home(self)
        self.path = rl_offsets.table_path(self.home)
        self.problems: list[str] = []

    def load(self) -> rl_offsets.OffsetTable:
        return rl_offsets.OffsetTable(self.path, on_problem=self.problems.append)

    def write(self, document: object) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(document), encoding="utf-8", newline="\n")

    def saved(self) -> object:
        return json.loads(self.path.read_text(encoding="utf-8"))


class TableLoadTest(TableCase):
    def test_the_table_lives_beside_the_relay_s_config(self) -> None:
        self.assertEqual(self.path.parent, store_config.config_dir(self.home))
        self.assertEqual(self.path.name, "lyric_offsets.json")

    def test_a_missing_file_is_an_empty_table_and_no_problem(self) -> None:
        self.assertEqual(self.load().get(SONG), 0)
        self.assertEqual(self.problems, [])

    def test_a_saved_table_is_read_once_at_start(self) -> None:
        self.write({"version": 1, "offsets": {SONG: 500, OTHER: 0}})
        table = self.load()
        self.path.unlink()
        self.assertEqual(table.get(SONG), 500)
        self.assertEqual(table.get(OTHER), 0)
        self.assertEqual(self.problems, [])

    def test_a_wrongly_shaped_table_is_empty_and_named_by_class(self) -> None:
        documents: tuple[object, ...] = (
            [],
            {"version": 2, "offsets": {}},
            {"version": True, "offsets": {}},
            {"version": 1, "offsets": []},
            {"version": 1, "offsets": {SONG: "500"}},
            {"version": 1, "offsets": {SONG: True}},
            {"version": 1, "offsets": {SONG: 60_001}},
            {"version": 1, "offsets": {"": 500}},
            {"version": 1, "offsets": {SONG: 500}, "extra": 1},
        )
        for document in documents:
            with self.subTest(document=document):
                self.problems.clear()
                self.write(document)
                self.assertEqual(self.load().get(SONG), 0)
                self.assertEqual(self.problems, [rl_offsets.OFFSETS_MALFORMED])

    def test_non_json_and_too_deep_are_malformed(self) -> None:
        for text in ("{not json", "[" * 100_000 + "]" * 100_000):
            with self.subTest(text=text[:10]):
                self.problems.clear()
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(text, encoding="utf-8", newline="\n")
                self.assertEqual(self.load().get(SONG), 0)
                self.assertEqual(self.problems, [rl_offsets.OFFSETS_MALFORMED])

    def test_too_many_entries_is_malformed(self) -> None:
        count = rl_offsets.MAX_ENTRIES + 1
        self.write(
            {"version": 1, "offsets": {f"/m/{n}.mp3": 250 for n in range(count)}}
        )
        self.assertEqual(self.load().get("/m/0.mp3"), 0)
        self.assertEqual(self.problems, [rl_offsets.OFFSETS_MALFORMED])

    def test_an_over_cap_or_unreadable_file_is_empty_and_named(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_bytes(b" " * (rl_offsets.MAX_TABLE_BYTES + 1))
        self.assertEqual(self.load().get(SONG), 0)
        self.path.unlink()
        self.path.symlink_to(self.home / "elsewhere.json")
        self.assertEqual(self.load().get(SONG), 0)
        self.assertEqual(self.problems, [rl_offsets.OFFSETS_UNREADABLE] * 2)


class TableStepTest(TableCase):
    def test_a_step_saves_the_table_owner_only(self) -> None:
        table = self.load()
        self.assertEqual(table.step(SONG, "earlier"), 250)
        self.assertEqual(table.step(SONG, "earlier"), 500)
        self.assertEqual(table.get(SONG), 500)
        self.assertEqual(self.saved(), {"version": 1, "offsets": {SONG: 500}})
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
            folder_mode = stat.S_IMODE(self.path.parent.stat().st_mode)
            self.assertEqual(folder_mode, store_config.FOLDER_MODE)
        self.assertEqual(self.load().get(SONG), 500)

    def test_an_entry_back_at_zero_is_removed(self) -> None:
        table = self.load()
        table.step(SONG, "later")
        table.step(OTHER, "earlier")
        self.assertEqual(table.step(SONG, "reset"), 0)
        self.assertEqual(self.saved(), {"version": 1, "offsets": {OTHER: 250}})

    def test_a_reset_of_an_unsaved_track_writes_nothing(self) -> None:
        self.assertEqual(self.load().step(SONG, "reset"), 0)
        self.assertFalse(self.path.exists())

    def test_a_bad_table_is_replaced_on_the_next_change(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("{not json", encoding="utf-8", newline="\n")
        self.load().step(SONG, "later")
        self.assertEqual(self.saved(), {"version": 1, "offsets": {SONG: -250}})

    def test_a_save_that_fails_changes_nothing_held(self) -> None:
        table = self.load()
        with mock.patch.object(
            rl_offsets.atomic_write, "replace_bytes", side_effect=OSError("disk")
        ):
            with self.assertRaises(OSError):
                table.step(SONG, "earlier")
        self.assertEqual(table.get(SONG), 0)

    def test_a_memory_table_saves_nothing(self) -> None:
        table = rl_offsets.OffsetTable(None)
        self.assertEqual(table.step(SONG, "earlier"), 250)
        self.assertEqual(table.get(SONG), 250)
        self.assertFalse(os.path.lexists(self.path))


class TableFullTest(TableCase):
    def test_a_new_track_past_the_cap_is_refused_existing_ones_still_change(
        self,
    ) -> None:
        with mock.patch.object(rl_offsets, "MAX_ENTRIES", 2):
            table = self.load()
            table.step(SONG, "earlier")
            table.step(OTHER, "earlier")
            with self.assertRaises(rl_offsets.TableFull):
                table.step("/m/new.mp3", "earlier")
            self.assertEqual(table.step(SONG, "earlier"), 500)
            self.assertEqual(table.step("/m/new.mp3", "reset"), 0)
            self.assertEqual(table.step(OTHER, "reset"), 0)
            self.assertEqual(table.step("/m/new.mp3", "later"), -250)

    def test_a_table_that_would_pass_the_byte_cap_is_refused(self) -> None:
        with mock.patch.object(rl_offsets, "MAX_TABLE_BYTES", 80):
            table = self.load()
            with self.assertRaises(rl_offsets.TableFull):
                table.step(SONG, "earlier")
            self.assertEqual(table.get(SONG), 0)
            self.assertFalse(self.path.exists())

    def test_a_saved_path_never_fails_to_encode(self) -> None:
        odd = "/m/\udcff lone surrogate.mp3"
        table = self.load()
        self.assertEqual(table.step(odd, "earlier"), 250)
        self.assertEqual(self.load().get(odd), 250)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
