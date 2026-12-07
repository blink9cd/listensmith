"""Tests for ln_song: one song's notes end to end, over a fake fetch holding an invented chain."""

from __future__ import annotations

import json
import sqlite3
import unittest
import urllib.error
from collections.abc import Callable
from email.message import Message

import _ln_fixtures
import ln_album
import ln_album_cache
import ln_cache
import ln_paths
import ln_song
import ln_song_cache
import ln_song_mb
import ln_wiki
from _ln_fixtures import ARTIST, MBID_1, MBID_2, MBID_3, MBID_4, FakeFetch
from ln_names import artist_key
from ln_types import Context, Outcome, Overrides, ReleaseTrack, SongRequest

NOW = 1_800_000_000
ALBUM = "Harbor Lights"
TITLE = "Low Water"
#: The artist's MBID, the recording's, its work's, and another recording's.
ARTIST_MBID, RECORDING, WORK, OTHER = MBID_1, MBID_2, MBID_3, MBID_4
WORK_QID, RECORDING_QID = "Q90000004", "Q90000005"
PAGE_TITLE = "Low Water (song)"
PAGE_URL = "https://en.wikipedia.org/wiki/Low_Water_(song)"
REQUEST = ln_song.song_request(ARTIST, TITLE, ALBUM)
NO_ALBUM = ln_song.song_request(ARTIST, TITLE, None)
ALBUM_REQUEST = ln_album.album_request(ARTIST, ALBUM)


def js(value: object) -> bytes:
    return json.dumps(value).encode("utf-8")


def wikidata(qid: str) -> dict[str, object]:
    return {
        "type": "wikidata",
        "url": {"resource": f"https://www.wikidata.org/wiki/{qid}"},
    }


def recording_doc(*, work: bool = True, qid: bool = True) -> bytes:
    relations: list[dict[str, object]] = [
        {"type": "producer", "artist": {"name": "Jun Okafor"}}
    ]
    if work:
        relations.append({"type": "performance", "work": {"id": WORK}})
    if qid:
        relations.append(wikidata(RECORDING_QID))
    credits = [
        {"name": ARTIST, "artist": {"id": ARTIST_MBID, "name": ARTIST}},
        {"name": "Lise Brandt", "artist": {"id": OTHER, "name": "Lise Brandt"}},
    ]
    return js({"artist-credit": credits, "relations": relations})


def work_doc(*, qid: bool = True) -> bytes:
    relations: list[dict[str, object]] = [
        {"type": "writer", "artist": {"name": "Ana Vale"}},
        {"type": "lyricist", "artist": {"name": "Theo Marsh"}},
    ]
    if qid:
        relations.append(wikidata(WORK_QID))
    return js({"relations": relations})


def title_doc(qid: str) -> bytes:
    return js({"entities": {qid: {"sitelinks": {"enwiki": {"title": PAGE_TITLE}}}}})


PAGE_DOC = js(
    {
        "query": {
            "pages": [
                {
                    "title": PAGE_TITLE,
                    "extract": "An invented song.",
                    "fullurl": PAGE_URL,
                }
            ]
        }
    }
)


def detail_chain(
    *, work: bool = True, work_qid: bool = True
) -> dict[str, bytes | Exception]:
    """The answers after a recording is chosen: its lookup, its work's, the summary."""
    chain: dict[str, bytes | Exception] = {
        ln_song_mb.recording_url(RECORDING): recording_doc(work=work),
        ln_song_mb.work_url(WORK): work_doc(qid=work_qid),
        ln_wiki.title_url(WORK_QID): title_doc(WORK_QID),
        ln_wiki.title_url(RECORDING_QID): title_doc(RECORDING_QID),
        ln_wiki.page_url(PAGE_TITLE): PAGE_DOC,
    }
    return chain


def search_doc(*hits: tuple[str, str]) -> bytes:
    return js({"recordings": [{"id": mbid, "title": title} for title, mbid in hits]})


class SongCase(unittest.TestCase):
    def setUp(self) -> None:
        home = _ln_fixtures.temp_home(self)
        self.paths = ln_paths.paths_for(home)
        self.cache = ln_cache.open_cache(self.paths.cache_db)
        self.addCleanup(self.cache.close)
        self.fake = FakeFetch({})

    def ctx(self) -> Context:
        return Context(
            fetch=_ln_fixtures.as_fetcher(self.fake),
            cache=self.cache,
            paths=self.paths,
            overrides=Overrides(artists={}, covers={}),
            now=lambda: NOW,
        )

    def artist(self, mbid: str = ARTIST_MBID) -> None:
        ln_cache.put_artist(
            self.cache, key=artist_key(ARTIST), name=ARTIST, state="sure", now=NOW,
            mbid=mbid,
        )  # fmt: skip

    def album(self, state: str = "sure", *tracks: ReleaseTrack) -> None:
        request = ln_album.album_request(ARTIST, ALBUM)
        fields: dict[str, object] = {}
        if state == "sure":
            fields["recordings"] = ln_album_cache.recordings_text(tracks)
        ln_album_cache.put_album(
            self.cache, key=request.key, artist=ARTIST, album=ALBUM, state=state,
            now=NOW, artist_mbid=ARTIST_MBID, **fields,
        )  # fmt: skip

    def fail_album(self) -> None:
        request = ln_album.album_request(ARTIST, ALBUM)
        ln_album_cache.mark_album_failed(
            self.cache, key=request.key, artist=ARTIST, album=ALBUM, reason="x", now=NOW
        )

    def fetch(self, request: SongRequest = REQUEST, **options: bool) -> Outcome:
        return ln_song.fetch_song(self.ctx(), request, **options)

    def row(self, request: SongRequest = REQUEST) -> sqlite3.Row:
        row = ln_song_cache.song_row(self.cache, request.key)
        assert row is not None
        return row

    def search(self, *hits: tuple[str, str]) -> None:
        url = ln_song_mb.recording_search_url(TITLE, ARTIST_MBID)
        self.fake.responses[url] = search_doc(*hits)


class GateTest(SongCase):
    def test_an_unidentified_artist_skips_with_no_fetch_or_row(self) -> None:
        outcome = self.fetch()
        self.assertEqual(
            (outcome.state, outcome.label), ("skipped", f"{ARTIST} / {TITLE}")
        )
        self.assertEqual(self.fake.calls, [])
        self.assertIsNone(ln_song_cache.song_row(self.cache, REQUEST.key))

    def test_an_album_not_yet_settled_skips(self) -> None:
        self.artist()
        self.assertEqual(self.fetch().detail, ln_song.ALBUM_UNSETTLED)
        self.fail_album()
        self.assertEqual(self.fetch().state, "skipped")
        self.assertEqual(self.fake.calls, [])


class ReleasePathTest(SongCase):
    def test_the_recording_on_the_album_is_held_with_its_credits(self) -> None:
        self.artist()
        self.album(
            "sure", ReleaseTrack(TITLE, RECORDING), ReleaseTrack("Lamplight", OTHER)
        )
        self.fake.responses.update(detail_chain())
        outcome = self.fetch()
        self.assertEqual(
            (outcome.state, outcome.detail), ("sure", "sure, 4 credits and a summary")
        )
        row = self.row()
        names = ln_song_cache.names_of
        self.assertEqual(names(row["writers"]), ("Ana Vale", "Theo Marsh"))
        self.assertEqual(names(row["producers"]), ("Jun Okafor",))
        self.assertEqual(names(row["featuring"]), ("Lise Brandt",))
        self.assertEqual((row["mbid"], row["work"]), (RECORDING, WORK))
        self.assertEqual(
            (row["summary"], row["page_url"]), ("An invented song.", PAGE_URL)
        )
        self.assertEqual(row["wikidata"], WORK_QID)
        self.assertNotIn(
            ln_song_mb.recording_search_url(TITLE, ARTIST_MBID), self.fake.calls
        )

    def test_a_work_without_a_link_takes_the_recording_s(self) -> None:
        self.artist()
        self.album("sure", ReleaseTrack(TITLE, RECORDING))
        self.fake.responses.update(detail_chain(work_qid=False))
        self.fetch()
        self.assertEqual(self.row()["wikidata"], RECORDING_QID)

    def test_no_work_means_no_writers(self) -> None:
        self.artist()
        self.album("sure", ReleaseTrack(TITLE, RECORDING))
        self.fake.responses.update(detail_chain(work=False))
        self.fetch()
        self.assertEqual(self.row()["writers"], "[]")
        self.assertNotIn(ln_song_mb.work_url(WORK), self.fake.calls)

    def test_no_wikidata_link_at_all_is_no_summary(self) -> None:
        self.artist()
        self.album("sure", ReleaseTrack(TITLE, RECORDING))
        self.fake.responses.update(detail_chain(work=False))
        url = ln_song_mb.recording_url(RECORDING)
        self.fake.responses[url] = js({"relations": []})
        outcome = self.fetch()
        self.assertEqual(outcome.detail, "sure, 0 credits and no Wikipedia summary")

    def test_one_credit_reads_in_the_singular(self) -> None:
        self.artist()
        self.album("sure", ReleaseTrack(TITLE, RECORDING))
        self.fake.responses.update(detail_chain(work=False))
        url = ln_song_mb.recording_url(RECORDING)
        self.fake.responses[url] = js(
            {
                "relations": [wikidata(RECORDING_QID)],
                "artist-credit": [{"name": "Lise Brandt", "artist": {"id": OTHER}}],
            }
        )
        self.assertEqual(self.fetch().detail, "sure, 1 credit and a summary")

    def test_the_same_recording_twice_on_the_release_is_one_match(self) -> None:
        self.artist()
        self.album(
            "sure", ReleaseTrack(TITLE, RECORDING), ReleaseTrack(TITLE, RECORDING)
        )
        self.fake.responses.update(detail_chain())
        self.assertEqual(self.fetch().state, "sure")

    def test_two_recordings_of_the_title_go_to_review(self) -> None:
        self.artist()
        self.album("sure", ReleaseTrack(TITLE, RECORDING), ReleaseTrack(TITLE, OTHER))
        outcome = self.fetch()
        self.assertEqual(
            (outcome.state, outcome.detail), ("review", "2 recordings match")
        )
        self.assertEqual(self.fake.calls, [])


class SearchPathTest(SongCase):
    def test_an_unknown_album_searches_the_artist_s_recordings(self) -> None:
        self.artist()
        self.search((TITLE, RECORDING), ("Lamplight", OTHER))
        self.fake.responses.update(detail_chain())
        self.assertEqual(self.fetch(NO_ALBUM).state, "sure")
        self.assertIsNone(self.row(NO_ALBUM)["album"])

    def test_an_unsure_album_or_one_without_recordings_searches_too(self) -> None:
        self.artist()
        self.search((TITLE, RECORDING))
        self.fake.responses.update(detail_chain())
        for state in ("review", "no_match", "sure"):
            with self.subTest(state=state):
                self.album(state)
                ln_song_cache.clear_song(self.cache, REQUEST.key)
                self.assertEqual(self.fetch().state, "sure")

    def test_the_exact_title_beats_a_qualified_version(self) -> None:
        self.artist()
        self.search((f"{TITLE} (Live)", OTHER), (TITLE, RECORDING))
        self.fake.responses.update(detail_chain())
        self.assertEqual(self.fetch(NO_ALBUM).state, "sure")
        self.assertEqual(self.row(NO_ALBUM)["mbid"], RECORDING)

    def test_no_matching_recording_is_no_match(self) -> None:
        self.artist()
        self.search(("Lamplight", OTHER))
        outcome = self.fetch(NO_ALBUM)
        self.assertEqual(outcome.state, "no_match")
        self.assertEqual(self.row(NO_ALBUM)["reason"], outcome.detail)


class RetryTest(SongCase):
    def test_a_failed_request_is_held_with_a_retry_time_until_forced(self) -> None:
        self.artist()
        url = ln_song_mb.recording_search_url(TITLE, ARTIST_MBID)
        self.fake.responses[url] = urllib.error.HTTPError(
            url, 503, "x", Message(), None
        )
        outcome = self.fetch(NO_ALBUM)
        self.assertEqual(outcome.state, "failed")
        row = self.row(NO_ALBUM)
        self.assertEqual(
            (row["attempts"], row["retry_at"]), (1, ln_cache.retry_at(NOW, 1))
        )
        self.assertEqual(self.fetch(NO_ALBUM).state, "skipped")
        self.search(("Lamplight", OTHER))
        self.assertEqual(self.fetch(NO_ALBUM, retry_failed=True).state, "no_match")

    def due_failure(self) -> None:
        """REQUEST failed two days ago, so its retry time has come."""
        ln_song_cache.mark_song_failed(
            self.cache, key=REQUEST.key, artist=ARTIST, title=TITLE, album=ALBUM,
            reason="x", now=NOW - 2 * ln_cache.RETRY_FIRST_S,
        )  # fmt: skip

    def test_a_due_failure_that_cannot_be_asked_yet_is_rearmed(self) -> None:
        def unsettled() -> None:
            self.artist()
            self.fail_album()

        cases: tuple[tuple[str, Callable[[], None]], ...] = (
            (ln_album.NOT_IDENTIFIED, lambda: None),
            (ln_song.ALBUM_UNSETTLED, self.artist),
            (ln_song.ALBUM_UNSETTLED, unsettled),
        )
        for reason, arrange in cases:
            with self.subTest(reason=reason):
                self.due_failure()
                arrange()
                outcome = self.fetch()
                self.assertEqual((outcome.state, outcome.detail), ("skipped", reason))
                row = self.row()
                self.assertEqual(
                    (row["reason"], row["attempts"], row["retry_at"]),
                    (reason, 2, ln_cache.retry_at(NOW, 2)),
                )
                self.assertEqual(ln_song_cache.due_failures(self.cache, NOW), [])
                ln_song_cache.clear_song(self.cache, REQUEST.key)
                ln_album_cache.clear_album(self.cache, ALBUM_REQUEST.key)
        self.assertEqual(self.fake.calls, [])

    def test_a_failure_not_yet_due_is_left_as_it_is(self) -> None:
        ln_song_cache.mark_song_failed(
            self.cache, key=REQUEST.key, artist=ARTIST, title=TITLE, album=ALBUM,
            reason="x", now=NOW,
        )  # fmt: skip
        self.assertEqual(self.fetch().detail, ln_album.NOT_IDENTIFIED)
        self.assertEqual((self.row()["reason"], self.row()["attempts"]), ("x", 1))

    def test_a_held_song_is_skipped_until_its_artist_s_identity_changes(self) -> None:
        self.artist()
        self.search(("Lamplight", OTHER))
        self.fetch(NO_ALBUM)
        self.assertEqual(self.fetch(NO_ALBUM).state, "skipped")
        self.artist(MBID_3)
        url = ln_song_mb.recording_search_url(TITLE, MBID_3)
        self.fake.responses[url] = search_doc()
        self.assertEqual(self.fetch(NO_ALBUM).state, "no_match")
        self.assertEqual(self.row(NO_ALBUM)["artist_mbid"], MBID_3)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
