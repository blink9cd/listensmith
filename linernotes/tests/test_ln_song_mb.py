"""Tests for the song side of the MusicBrainz client: recordings, their credits and works."""

from __future__ import annotations

import json
from collections.abc import Iterator
import unittest
import urllib.parse

import _linernotes_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import _ln_fixtures
import _ln_mb_docs
import ln_musicbrainz
import ln_song_mb
from _ln_fixtures import MBID_1, MBID_2, MBID_3, MBID_4, FakeFetch
from hypothesis import given
from ln_names import NAME_MAX_CHARS
from ln_types import ReleaseTrack

#: A relationship `type` of each unhashable JSON shape, where a string belongs.
UNHASHABLE_TYPES: tuple[object, ...] = ([], ["producer"], {}, {"writer": 1})
WIKIDATA = "https://www.wikidata.org/wiki/Q90000003"


def body(document: object) -> bytes:
    return json.dumps(document).encode("utf-8")


def credit(mbid: object, name: object, credited: object = None) -> dict[str, object]:
    entry: dict[str, object] = {"artist": {"id": mbid, "name": name}}
    if credited is not None:
        entry["name"] = credited
    return entry


def relation(kind: str, **target: object) -> dict[str, object]:
    return {"type": kind, **target}


class ReleaseRecordingsTest(unittest.TestCase):
    def test_each_track_keeps_its_recording_id(self) -> None:
        doc = {
            "media": [
                {
                    "tracks": [
                        {"title": "One", "recording": {"id": MBID_1}},
                        {"title": "Two", "recording": {"id": "BAD"}},
                        {"title": "Three"},
                        {"title": " "},
                    ]
                }
            ]
        }
        self.assertEqual(
            ln_musicbrainz.parse_release(doc),
            (
                ReleaseTrack("One", MBID_1),
                ReleaseTrack("Two", None),
                ReleaseTrack("Three", None),
            ),
        )
        self.assertEqual(ln_musicbrainz.parse_tracks(doc), ("One", "Two", "Three"))

    def test_release_recordings_fetches_the_release(self) -> None:
        url = ln_musicbrainz.release_url(MBID_2)
        fake = FakeFetch({url: body({"media": [{"tracks": [{"title": "A"}]}]})})
        fetch = _ln_fixtures.as_fetcher(fake)
        self.assertEqual(
            ln_musicbrainz.release_recordings(fetch, MBID_2), (ReleaseTrack("A", None),)
        )

    @given(doc=_ln_mb_docs.mb_docs(_ln_mb_docs.RELEASE_KEYS, depth=4))
    def test_fuzz_parse_release(self, doc: object) -> None:
        tracks = ln_musicbrainz.parse_release(doc)
        self.assertLessEqual(len(tracks), ln_musicbrainz.TRACKS_MAX)
        for track in tracks:
            self.assertTrue(track.title)
            if track.recording is not None:
                self.assertTrue(ln_musicbrainz.valid_mbid(track.recording))


class RecordingSearchTest(unittest.TestCase):
    def test_the_url_names_the_title_and_the_artist_id(self) -> None:
        url = ln_song_mb.recording_search_url('Low "Water"', MBID_1)
        query = urllib.parse.unquote(url.split("query=")[1].split("&")[0])
        self.assertEqual(query, f'recording:"Low \\"Water\\"" AND arid:{MBID_1}')
        self.assertTrue(url.startswith(f"{ln_musicbrainz.BASE}/recording?query="))
        self.assertTrue(url.endswith(f"&fmt=json&limit={ln_song_mb.RECORDING_LIMIT}"))

    def test_the_title_sent_is_cut_to_the_name_cap(self) -> None:
        url = ln_song_mb.recording_search_url("t" * (NAME_MAX_CHARS + 40), MBID_1)
        query = urllib.parse.unquote(url.split("query=")[1].split("&")[0])
        self.assertEqual(query, f'recording:"{"t" * NAME_MAX_CHARS}" AND arid:{MBID_1}')

    def test_a_bad_artist_id_never_enters_a_url(self) -> None:
        fetch = _ln_fixtures.as_fetcher(FakeFetch({}))
        with self.assertRaises(ValueError):
            ln_song_mb.search_recordings(fetch, "T", "x/../y")
        with self.assertRaises(ValueError):
            ln_song_mb.recording_detail(fetch, "x/../y", MBID_1)
        with self.assertRaises(ValueError):
            ln_song_mb.work_detail(fetch, "x/../y")

    def test_parses_the_well_formed_hits(self) -> None:
        doc = {
            "recordings": [
                {"id": MBID_1, "title": "Low Water"},
                {"id": "BAD", "title": "X"},
                {"id": MBID_2, "title": 3},
                {"id": MBID_3, "title": "\u200b"},
                4,
            ]
        }
        self.assertEqual(
            ln_song_mb.parse_recording_search(doc), [ReleaseTrack("Low Water", MBID_1)]
        )

    def test_search_recordings_fetches_the_search(self) -> None:
        url = ln_song_mb.recording_search_url("T", MBID_1)
        fake = FakeFetch({url: body({"recordings": [{"id": MBID_2, "title": "T"}]})})
        hits = ln_song_mb.search_recordings(_ln_fixtures.as_fetcher(fake), "T", MBID_1)
        self.assertEqual(hits, [ReleaseTrack("T", MBID_2)])

    @given(doc=_ln_mb_docs.mb_docs(_ln_mb_docs.SEARCH_KEYS, depth=2))
    def test_fuzz_parse_recording_search(self, doc: object) -> None:
        for hit in ln_song_mb.parse_recording_search(doc):
            self.assertTrue(hit.title)
            self.assertTrue(ln_musicbrainz.valid_mbid(hit.recording or ""))


class ParseRecordingTest(unittest.TestCase):
    def test_reads_featuring_producers_the_work_and_wikidata(self) -> None:
        doc = {
            "artist-credit": [
                credit(MBID_1, "The Paper Lanterns"),
                credit(MBID_2, "Lise Brandt", "Lise B."),
                credit(MBID_2, "Lise Brandt", "Lise B."),
                credit(MBID_3, "Jun Okafor"),
                "odd",
            ],
            "relations": [
                relation("producer", artist={"name": "Jun Okafor"}),
                relation("producer", artist={"name": 5}),
                relation("engineer", artist={"name": "Nobody Here"}),
                relation("performance", work="not an object"),
                relation("performance", work={"id": "BAD"}),
                relation("performance", work={"id": MBID_4}),
                relation("wikidata", url={"resource": WIKIDATA}),
            ],
        }
        self.assertEqual(
            ln_song_mb.parse_recording(doc, MBID_1),
            ln_song_mb.RecordingDetail(
                featuring=("Lise B.", "Jun Okafor"),
                producers=("Jun Okafor",),
                work=MBID_4,
                wikidata="Q90000003",
            ),
        )

    def test_survives_odd_documents(self) -> None:
        empty = ln_song_mb.RecordingDetail((), (), None, None)
        docs: tuple[object, ...] = (None, [], {}, {"artist-credit": 3, "relations": {}})
        for doc in docs:
            with self.subTest(doc=doc):
                self.assertEqual(ln_song_mb.parse_recording(doc, MBID_1), empty)

    def test_names_are_cleaned_cut_and_capped(self) -> None:
        long_name = "N" * (ln_song_mb.CREDIT_NAME_MAX + 9)
        many = [
            relation("producer", artist={"name": f"P{n}"})
            for n in range(ln_song_mb.CREDITS_MAX + 4)
        ]
        doc: dict[str, object] = {
            "relations": [relation("producer", artist={"name": long_name}), *many]
        }
        producers = ln_song_mb.parse_recording(doc, MBID_1).producers
        self.assertEqual(len(producers), ln_song_mb.CREDITS_MAX)
        self.assertEqual(len(producers[0]), ln_song_mb.CREDIT_NAME_MAX)

    def test_names_stop_being_read_at_the_cap(self) -> None:
        def names() -> Iterator[object]:
            yield from (f"P{n}" for n in range(ln_song_mb.CREDITS_MAX))
            raise AssertionError("a name past the cap was read")

        shown = ln_song_mb._shown_names(names())
        self.assertEqual(len(shown), ln_song_mb.CREDITS_MAX)

    def test_an_unhashable_relationship_type_is_no_relationship(self) -> None:
        for kind in UNHASHABLE_TYPES:
            doc = {
                "relations": [
                    {"type": kind, "artist": {"name": "Nobody Here"}},
                    {"type": kind, "work": {"id": MBID_4}},
                    relation("producer", artist={"name": "Jun Okafor"}),
                ]
            }
            with self.subTest(kind=kind):
                self.assertEqual(
                    ln_song_mb.parse_recording(doc, MBID_1),
                    ln_song_mb.RecordingDetail((), ("Jun Okafor",), None, None),
                )

    @given(doc=_ln_mb_docs.mb_docs(_ln_mb_docs.RECORDING_KEYS, depth=3))
    def test_fuzz_parse_recording(self, doc: object) -> None:
        detail = ln_song_mb.parse_recording(doc, MBID_1)
        for names in (detail.featuring, detail.producers):
            self.assertLessEqual(len(names), ln_song_mb.CREDITS_MAX)
            self.assertEqual(len(set(names)), len(names))
        if detail.work is not None:
            self.assertTrue(ln_musicbrainz.valid_mbid(detail.work))


class ParseWorkTest(unittest.TestCase):
    def test_writers_composers_and_lyricists_in_order_once_each(self) -> None:
        doc = {
            "relations": [
                relation("composer", artist={"name": "Ana Vale"}),
                relation("lyricist", artist={"name": "Theo Marsh"}),
                relation("writer", artist={"name": "Ana Vale"}),
                relation("arranger", artist={"name": "Nobody Here"}),
                relation("wikidata", url={"resource": WIKIDATA}),
            ]
        }
        self.assertEqual(
            ln_song_mb.parse_work(doc),
            ln_song_mb.WorkDetail(("Ana Vale", "Theo Marsh"), "Q90000003"),
        )

    def test_survives_odd_documents(self) -> None:
        docs: tuple[object, ...] = (None, [], {}, {"relations": 3})
        for doc in docs:
            with self.subTest(doc=doc):
                self.assertEqual(
                    ln_song_mb.parse_work(doc), ln_song_mb.WorkDetail((), None)
                )

    def test_an_unhashable_relationship_type_is_no_relationship(self) -> None:
        for kind in UNHASHABLE_TYPES:
            doc = {
                "relations": [
                    {"type": kind, "artist": {"name": "Nobody Here"}},
                    relation("writer", artist={"name": "Ana Vale"}),
                ]
            }
            with self.subTest(kind=kind):
                self.assertEqual(
                    ln_song_mb.parse_work(doc),
                    ln_song_mb.WorkDetail(("Ana Vale",), None),
                )

    @given(doc=_ln_mb_docs.mb_docs(_ln_mb_docs.WORK_KEYS, depth=3))
    def test_fuzz_parse_work(self, doc: object) -> None:
        writers = ln_song_mb.parse_work(doc).writers
        self.assertLessEqual(len(writers), ln_song_mb.CREDITS_MAX)


class SongFetchTest(unittest.TestCase):
    def test_the_recording_and_work_lookups(self) -> None:
        recording = ln_song_mb.recording_url(MBID_2)
        work = ln_song_mb.work_url(MBID_3)
        self.assertEqual(
            recording,
            f"{ln_musicbrainz.BASE}/recording/{MBID_2}"
            "?inc=artist-credits+artist-rels+work-rels+url-rels&fmt=json",
        )
        self.assertEqual(
            work,
            f"{ln_musicbrainz.BASE}/work/{MBID_3}?inc=artist-rels+url-rels&fmt=json",
        )
        fake = FakeFetch({recording: body({}), work: body({})})
        fetch = _ln_fixtures.as_fetcher(fake)
        self.assertEqual(
            ln_song_mb.recording_detail(fetch, MBID_2, MBID_1),
            ln_song_mb.RecordingDetail((), (), None, None),
        )
        self.assertEqual(
            ln_song_mb.work_detail(fetch, MBID_3), ln_song_mb.WorkDetail((), None)
        )


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
