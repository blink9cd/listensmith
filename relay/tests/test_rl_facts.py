"""Tests for rl_facts and `/track-facts/<key>`: counted plays of a shown track, album, artist.

The pure tally runs on hand-built `store_count.Play`s; the store read runs on a real store
in a temporary home, filled through the store's own ingest. Every artist, album, title,
and play ID is invented.
"""

from __future__ import annotations

from datetime import datetime, timezone
import itertools
import json
import sqlite3
import unittest
from typing import Any
from unittest import mock

import _rl_fixtures
import _rl_server_fixtures as fx
import contract
import ln_names
import ln_paths
import rl_answers
import rl_facts
import store_db
import store_ingest
from rl_facts import Facts
from rl_types import TrackNames
from store_count import Play
from store_db import StoreError

ARTIST, TITLE, ALBUM = _rl_fixtures.ARTIST, _rl_fixtures.TITLE, _rl_fixtures.ALBUM
NAMES = TrackNames(ARTIST, ALBUM, TITLE)
T0 = 1_793_000_000
_SERIAL = itertools.count(1)


def _utc(year: int, month: int, day: int = 15, hour: int = 12) -> int:
    """UTC epoch seconds for a calendar date in tests."""
    return int(datetime(year, month, day, hour, tzinfo=timezone.utc).timestamp())


def play(at: int = T0, *, counted: bool = True, **track: Any) -> Play:
    """One invented play heard at `at`, of the fixtures' track unless `track` changes it."""
    metadata: dict[str, object] = {
        "artist_name": ARTIST, "track_name": TITLE, "release_name": ALBUM, **track,
    }  # fmt: skip
    metadata = {key: value for key, value in metadata.items() if value is not None}
    return Play("scrobbler", f"play-{next(_SERIAL)}", at, 1, 200_000, 300_000,
                metadata, counted)  # fmt: skip


class TallyTest(unittest.TestCase):
    def test_counted_plays_of_the_track_album_and_artist(self) -> None:
        tally = rl_facts.tally_plays([
            play(T0 + 50), play(T0 + 10), play(T0 + 5, counted=False),
            play(track_name="Tidewater"),
            play(release_name="Another Almanac", track_name="Tidewater"),
            play(artist_name="An Invented Other Band"),
        ])  # fmt: skip
        expected_tracks = {
            ln_names.name_key(TITLE): 2,
            ln_names.name_key("Tidewater"): 1,
        }
        self.assertEqual(
            tally.facts(NAMES, now=T0 + 50),
            Facts(2, 3, 4, T0 + 10, (0,) * 11 + (2,), expected_tracks),
        )

    def test_names_match_by_the_store_s_name_key(self) -> None:
        tally = rl_facts.tally_plays([
            play(artist_name="the paper lanterns", release_name="SALTWATER ALMANAC",
                 track_name="Harbor  Lights at Noon"),
        ])  # fmt: skip
        self.assertEqual(
            tally.facts(NAMES, now=T0),
            Facts(1, 1, 1, T0, (0,) * 11 + (1,), {ln_names.name_key(TITLE): 1}),
        )

    def test_a_track_with_no_album_has_no_album_count(self) -> None:
        tally = rl_facts.tally_plays([play(release_name=None), play()])
        alone = TrackNames(ARTIST, None, TITLE)
        self.assertEqual(
            tally.facts(alone, now=T0), Facts(1, None, 2, T0, (0,) * 11 + (1,), {})
        )
        blank = tally.facts(TrackNames(ARTIST, "", TITLE), now=T0)
        self.assertIsNone(blank.album)
        self.assertEqual(blank.album_tracks, {})

    def test_a_track_never_counted_has_no_first_play(self) -> None:
        tally = rl_facts.tally_plays([play(counted=False)])
        self.assertEqual(
            tally.facts(NAMES, now=T0), Facts(0, 0, 0, None, (0,) * 12, {})
        )

    def test_a_play_whose_names_are_not_text_reads_as_blank(self) -> None:
        tally = rl_facts.tally_plays([play(artist_name=7, track_name=["x"])])
        self.assertEqual(
            tally.facts(TrackNames("", ALBUM, ""), now=T0),
            Facts(1, 1, 1, T0, (0,) * 11 + (1,), {"": 1}),
        )

    def test_monthly_buckets_span_trailing_twelve_utc_months_across_year_boundary(
        self,
    ) -> None:
        now = _utc(2026, 3, 20)
        plays = [
            play(_utc(2025, 3, 31, 23)),  # 12 months ago -> excluded
            play(_utc(2025, 4, 1, 0)),  # 11 months ago -> index 0
            play(_utc(2025, 12, 31, 23)),  # Dec 2025 -> index 8
            play(_utc(2026, 1, 1, 0)),  # Jan 2026 -> index 9
            play(_utc(2026, 1, 10)),  # Jan 2026 -> index 9
            play(_utc(2026, 3, 1)),  # Mar 2026 -> index 11
            play(_utc(2026, 3, 15), counted=False),  # uncounted -> excluded
            play(_utc(2026, 3, 15), track_name="Tidewater"),  # other track -> excluded
            play(_utc(2026, 4, 1)),  # future month -> excluded
        ]
        table = rl_facts.FactsTable(read=lambda: plays, signature=lambda: ("m",))
        facts = table.answer(NAMES, now=now)
        assert facts is not None
        self.assertEqual(facts.monthly, (1, 0, 0, 0, 0, 0, 0, 0, 1, 2, 0, 1))
        self.assertEqual(
            facts.album_tracks,
            {ln_names.name_key(TITLE): 7, ln_names.name_key("Tidewater"): 1},
        )

    def test_monthly_is_all_zeros_and_album_tracks_empty_when_unplayed(self) -> None:
        table = rl_facts.FactsTable(read=lambda: [], signature=lambda: ("empty",))
        facts = table.answer(NAMES, now=_utc(2026, 3, 20))
        assert facts is not None
        self.assertEqual(facts.monthly, (0,) * 12)
        self.assertEqual(facts.album_tracks, {})


class FactsJsonTest(unittest.TestCase):
    def test_the_answer_carries_every_count(self) -> None:
        monthly = (1, 0, 2, 0, 0, 0, 0, 0, 3, 0, 0, 6)
        album_tracks = {"harbor lights at noon": 12, "tidewater": 4}
        self.assertEqual(
            rl_answers.facts_json(Facts(12, 48, 130, T0, monthly, album_tracks)),
            {
                "format": 1,
                "track": 12,
                "album": 48,
                "artist": 130,
                "first_played": T0,
                "monthly": list(monthly),
                "album_tracks": album_tracks,
            },
        )

    def test_defaults_serialize_to_zero_monthly_and_empty_album_tracks(self) -> None:
        self.assertEqual(
            rl_answers.facts_json(Facts(12, 48, 130, T0)),
            {
                "format": 1,
                "track": 12,
                "album": 48,
                "artist": 130,
                "first_played": T0,
                "monthly": [0] * 12,
                "album_tracks": {},
            },
        )

    def test_none_is_sent_as_null(self) -> None:
        answer = rl_answers.facts_json(Facts(0, None, 0, None))
        self.assertIsNone(answer["album"])
        self.assertIsNone(answer["first_played"])
        self.assertEqual(answer["monthly"], [0] * 12)
        self.assertEqual(answer["album_tracks"], {})


class TableTest(unittest.TestCase):
    def setUp(self) -> None:
        self.plays: list[Play] | Exception = [play()]
        self.signature: object = ("a",)
        self.reads = 0
        self.problems: list[str] = []
        self.table = rl_facts.FactsTable(
            read=self.read, signature=lambda: self.signature,
            on_problem=self.problems.append,
        )  # fmt: skip

    def read(self) -> list[Play]:
        self.reads += 1
        if isinstance(self.plays, Exception):
            raise self.plays
        return self.plays

    def track_count(self) -> int:
        facts = self.table.answer(NAMES)
        assert facts is not None, "the store was never read"
        return facts.track

    def test_an_unchanged_store_is_read_once(self) -> None:
        for _ in range(3):
            self.assertEqual(self.track_count(), 1)
        self.assertEqual(self.reads, 1)

    def test_a_changed_store_is_read_again(self) -> None:
        self.table.answer(NAMES)
        self.plays, self.signature = [play(), play()], ("b",)
        self.assertEqual(self.track_count(), 2)
        self.assertEqual(self.reads, 2)

    def test_a_refused_read_keeps_the_last_counts_named_by_class(self) -> None:
        self.table.answer(NAMES)
        for error in (sqlite3.OperationalError("locked"), StoreError("schema"),
                      OSError("gone")):  # fmt: skip
            with self.subTest(error=type(error).__name__):
                self.plays, self.signature = error, (type(error).__name__,)
                self.assertEqual(self.track_count(), 1)
        self.assertEqual(self.problems, ["OperationalError", "StoreError", "OSError"])
        self.table.answer(NAMES)  # the refusal is not tried again until a change
        self.assertEqual(self.reads, 4)

    def test_a_store_never_read_is_unknown_not_zero(self) -> None:
        self.plays = sqlite3.OperationalError("locked")
        self.assertIsNone(self.table.answer(NAMES))
        self.assertIsNone(self.table.answer(NAMES))  # not tried again until a change
        self.assertEqual((self.reads, self.problems), (1, ["OperationalError"]))
        self.plays, self.signature = [play()], ("b",)
        self.assertEqual(
            self.table.answer(NAMES, now=T0),
            Facts(1, 1, 1, T0, (0,) * 11 + (1,), {ln_names.name_key(TITLE): 1}),
        )


class StoreReadTest(unittest.TestCase):
    def setUp(self) -> None:
        self.home = _rl_fixtures.temp_home(self)
        self.paths = ln_paths.paths_for(self.home)

    def ingest(self, *listens: dict[str, object]) -> None:
        conn = store_db.open_store(self.paths.store_db)
        try:
            body = json.dumps({"listen_type": "import", "payload": list(listens)})
            result = store_ingest.ingest(
                conn, body.encode(), now=T0 + 1000, registry=contract.load_registry()
            )
            self.assertEqual(result.findings, (), result.findings)
        finally:
            conn.close()

    def listen(self, at: int, played_s: int) -> dict[str, object]:
        serial = next(_SERIAL)
        return {"listened_at": at, "track_metadata": {
            "artist_name": ARTIST, "track_name": TITLE, "release_name": ALBUM,
            "additional_info": {
                "submission_client": "scrobbler", "submission_client_version": "0.1.0",
                "duration_played": played_s, "duration": 300,
                "ls_play_id": f"{serial:08x}-0000-4000-8000-000000000000",
                "ls_piece": 1,
            }}}  # fmt: skip

    def test_no_store_is_no_plays_and_no_signature(self) -> None:
        self.assertEqual(rl_facts.store_plays(self.paths)(), [])
        self.assertEqual(rl_facts.store_signature(self.paths)(), (None, None))

    def test_the_store_s_counted_plays_are_read(self) -> None:
        self.ingest(self.listen(T0, 200), self.listen(T0 + 600, 20))
        table = rl_facts.FactsTable.for_store(self.paths, on_problem=self.fail)
        self.assertEqual(
            table.answer(NAMES, now=T0),
            Facts(1, 1, 1, T0, (0,) * 11 + (1,), {ln_names.name_key(TITLE): 1}),
        )
        before = rl_facts.store_signature(self.paths)()
        self.assertIsNotNone(before[0])
        self.ingest(self.listen(T0 + 1200, 250))
        self.assertNotEqual(rl_facts.store_signature(self.paths)(), before)
        self.assertEqual(
            table.answer(NAMES, now=T0 + 1200),
            Facts(2, 2, 2, T0, (0,) * 11 + (2,), {ln_names.name_key(TITLE): 2}),
        )

    def test_a_store_of_another_schema_is_refused(self) -> None:
        self.ingest(self.listen(T0, 200))
        conn = sqlite3.connect(self.paths.store_db)
        conn.execute(f"PRAGMA user_version = {store_db.SCHEMA_VERSION + 1}")
        conn.close()
        with self.assertRaises(StoreError):
            rl_facts.store_plays(self.paths)()

    def test_the_read_waits_only_linernotes_read_timeout(self) -> None:
        self.ingest(self.listen(T0, 200))
        with mock.patch.object(
            rl_facts.store_db, "open_readonly", wraps=store_db.open_readonly
        ) as opened:
            rl_facts.store_plays(self.paths)()
        self.assertEqual(opened.call_args.kwargs, {"timeout": rl_facts.READ_TIMEOUT_S})

    def test_a_stat_that_fails_is_no_signature(self) -> None:
        with mock.patch.object(rl_facts.os, "stat", side_effect=PermissionError):
            self.assertEqual(rl_facts.store_signature(self.paths)(), (None, None))


class FactsRouteTest(fx.ServerCase):
    def test_a_shown_track_s_facts_are_answered(self) -> None:
        key = self.shown_key(self.track())
        with mock.patch.object(
            self.server.facts, "answer", return_value=Facts(12, 48, 130, T0)
        ) as answer:
            response = self.read(f"/track-facts/{key}")
        answer.assert_called_once_with(NAMES)
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.json(), rl_answers.facts_json(Facts(12, 48, 130, T0)))
        self.assertEqual(self.log.getvalue().splitlines()[-1], "GET track-facts 200")

    def test_a_home_with_no_store_answers_zero(self) -> None:
        key = self.shown_key(self.track())
        self.assertEqual(
            self.read(f"/track-facts/{key}").json(),
            {
                "format": 1,
                "track": 0,
                "album": 0,
                "artist": 0,
                "first_played": None,
                "monthly": [0] * 12,
                "album_tracks": {},
            },
        )

    def test_a_store_never_read_is_503_not_zero_plays(self) -> None:
        key = self.shown_key(self.track())
        with mock.patch.object(self.server.facts, "answer", return_value=None):
            response = self.read(f"/track-facts/{key}")
        self.assertEqual(response.status, 503)
        self.assertEqual(response.json(), {"code": 503, "error": "store unreadable"})
        self.assertEqual(self.log.getvalue().splitlines()[-1], "GET track-facts 503")

    def test_an_unknown_key_is_404(self) -> None:
        self.assertEqual(self.read("/track-facts/k_0000000000000099").status, 404)

    def test_a_track_dropped_between_lookups_is_404(self) -> None:
        key = self.shown_key(self.track())
        with mock.patch.object(self.tracks, "names", return_value=None):
            self.assertEqual(self.read(f"/track-facts/{key}").status, 404)

    def test_facts_are_refused_off_the_home_network(self) -> None:
        key = self.shown_key(self.track())
        response = self.read(f"/track-facts/{key}", peer=fx.OUTSIDE_PEER)
        self.assertEqual(response.status, 403)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
