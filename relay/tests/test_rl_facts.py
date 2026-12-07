"""Tests for rl_facts and `/track-facts/<key>`: counted plays of a shown track, album, artist.

The pure tally runs on hand-built `store_count.Play`s; the store read runs on a real store
in a temporary home, filled through the store's own ingest. Every artist, album, title,
and play ID is invented.
"""

from __future__ import annotations

import itertools
import json
import sqlite3
import unittest
from typing import Any
from unittest import mock

import _rl_fixtures
import _rl_server_fixtures as fx
import contract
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
        self.assertEqual(tally.facts(NAMES), Facts(2, 3, 4, T0 + 10))

    def test_names_match_by_the_store_s_name_key(self) -> None:
        tally = rl_facts.tally_plays([
            play(artist_name="the paper lanterns", release_name="SALTWATER ALMANAC",
                 track_name="Harbor  Lights at Noon"),
        ])  # fmt: skip
        self.assertEqual(tally.facts(NAMES), Facts(1, 1, 1, T0))

    def test_a_track_with_no_album_has_no_album_count(self) -> None:
        tally = rl_facts.tally_plays([play(release_name=None), play()])
        alone = TrackNames(ARTIST, None, TITLE)
        self.assertEqual(tally.facts(alone), Facts(1, None, 2, T0))
        self.assertEqual(tally.facts(TrackNames(ARTIST, "", TITLE)).album, None)

    def test_a_track_never_counted_has_no_first_play(self) -> None:
        tally = rl_facts.tally_plays([play(counted=False)])
        self.assertEqual(tally.facts(NAMES), Facts(0, 0, 0, None))

    def test_a_play_whose_names_are_not_text_reads_as_blank(self) -> None:
        tally = rl_facts.tally_plays([play(artist_name=7, track_name=["x"])])
        self.assertEqual(tally.facts(TrackNames("", ALBUM, "")), Facts(1, 1, 1, T0))


class FactsJsonTest(unittest.TestCase):
    def test_the_answer_carries_every_count(self) -> None:
        self.assertEqual(
            rl_answers.facts_json(Facts(12, 48, 130, T0)),
            {"format": 1, "track": 12, "album": 48, "artist": 130,
             "first_played": T0},
        )  # fmt: skip

    def test_none_is_sent_as_null(self) -> None:
        answer = rl_answers.facts_json(Facts(0, None, 0, None))
        self.assertIsNone(answer["album"])
        self.assertIsNone(answer["first_played"])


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
        self.assertEqual(self.table.answer(NAMES), Facts(1, 1, 1, T0))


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
        self.assertEqual(table.answer(NAMES), Facts(1, 1, 1, T0))
        before = rl_facts.store_signature(self.paths)()
        self.assertIsNotNone(before[0])
        self.ingest(self.listen(T0 + 1200, 250))
        self.assertNotEqual(rl_facts.store_signature(self.paths)(), before)
        self.assertEqual(table.answer(NAMES), Facts(2, 2, 2, T0))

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
            {"format": 1, "track": 0, "album": 0, "artist": 0, "first_played": None},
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
