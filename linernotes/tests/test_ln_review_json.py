"""Tests for `linernotes review --json` structured output."""

from __future__ import annotations

import json
import unittest

import _ln_fixtures  # noqa: F401 - puts linernotes src/ on sys.path
import ln_album_cache
import ln_cache
import ln_names
import ln_overrides
import ln_song_cache
from _ln_cases import ARTIST, CliCase
from _ln_fixtures import MBID_1, MBID_2
from _ln_host_fixtures import NOW_EPOCH
from ln_types import (
    AlbumOverride,
    ArtistOverride,
    Candidate,
    Overrides,
    SongOverride,
    Verdict,
)

ALBUM = "Harbor Lights"
TITLE = "Low Water"
REC_1 = "00000000-0000-4000-8000-000000000011"


class ReviewJsonTest(CliCase):
    """`review --json` emits one JSON object with artists, covers, albums, and songs."""

    def test_empty_cache_returns_empty_lists(self) -> None:
        code = self.main("review", "--json")
        self.assertEqual(code, 0)
        payload = json.loads(self.kit.out.getvalue())
        self.assertEqual(
            payload,
            {"format": 1, "artists": [], "covers": [], "albums": [], "songs": []},
        )

    def test_populated_cache_emits_all_four_categories_and_skips_answered(self) -> None:
        conn = self.cache()
        akey = ln_names.artist_key(ARTIST)
        ln_cache.put_artist(
            conn,
            key=akey,
            name=ARTIST,
            state="review",
            now=NOW_EPOCH,
            reason="2 candidates match",
        )
        ln_cache.put_candidates(
            conn,
            akey,
            [
                Verdict(
                    Candidate(MBID_1, ARTIST, "US indie"),
                    (ALBUM,),
                ),
            ],
        )
        ln_cache.put_cover(
            conn,
            key="catalog-1700000001",
            artist=ARTIST,
            album=ALBUM,
            state="review",
            now=NOW_EPOCH,
            reason="no cover found",
        )
        album_key = ln_names.album_cover_key(ARTIST, ALBUM)
        ln_album_cache.put_album(
            conn,
            key=album_key,
            artist=ARTIST,
            album=ALBUM,
            state="review",
            now=NOW_EPOCH,
            reason="2 release groups match",
            candidates=json.dumps([[MBID_2, f"{ALBUM} (2021)"]]),
        )
        song_key = ln_names.song_key(ARTIST, TITLE, ALBUM)
        ln_song_cache.put_song(
            conn,
            key=song_key,
            artist=ARTIST,
            title=TITLE,
            album=ALBUM,
            state="review",
            now=NOW_EPOCH,
            reason="2 recordings match",
            candidates=json.dumps([[REC_1, f"{TITLE} (3:12)"]]),
        )

        code = self.main("review", "--json")
        self.assertEqual(code, 0)
        payload = json.loads(self.kit.out.getvalue())
        self.assertEqual(payload["format"], 1)
        self.assertEqual(
            payload["artists"],
            [
                {
                    "key": akey,
                    "name": ARTIST,
                    "reason": "2 candidates match",
                    "candidates": [
                        {
                            "mbid": MBID_1,
                            "name": ARTIST,
                            "disambiguation": "US indie",
                            "matched_albums": [ALBUM],
                        }
                    ],
                }
            ],
        )
        self.assertEqual(
            payload["covers"],
            [
                {
                    "key": "catalog-1700000001",
                    "artist": ARTIST,
                    "album": ALBUM,
                    "reason": "no cover found",
                }
            ],
        )
        self.assertEqual(
            payload["albums"],
            [
                {
                    "key": album_key,
                    "artist": ARTIST,
                    "album": ALBUM,
                    "reason": "2 release groups match",
                    "candidates": [{"mbid": MBID_2, "label": f"{ALBUM} (2021)"}],
                }
            ],
        )
        self.assertEqual(
            payload["songs"],
            [
                {
                    "key": song_key,
                    "artist": ARTIST,
                    "title": TITLE,
                    "album": ALBUM,
                    "reason": "2 recordings match",
                    "candidates": [{"mbid": REC_1, "label": f"{TITLE} (3:12)"}],
                }
            ],
        )

        # Answering all four entries removes them from the review JSON.
        ln_overrides.save(
            self.paths,
            Overrides(
                artists={akey: ArtistOverride(ARTIST, no_match=True)},
                covers={"catalog-1700000001": "cover-catalog-1700000001.jpg"},
                albums={
                    album_key: AlbumOverride(album_key, ARTIST, ALBUM, no_match=True)
                },
                songs={
                    song_key: SongOverride(
                        song_key, ARTIST, TITLE, ALBUM, no_match=True
                    )
                },
            ),
        )
        self.kit.out.seek(0)
        self.kit.out.truncate()
        code = self.main("review", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(
            json.loads(self.kit.out.getvalue()),
            {"format": 1, "artists": [], "covers": [], "albums": [], "songs": []},
        )

    def test_del_character_and_nullable_fields_emit_valid_json(self) -> None:
        conn = self.cache()
        del_artist = "Band\x7fName"
        akey = ln_names.artist_key(del_artist)
        ln_cache.put_artist(
            conn,
            key=akey,
            name=del_artist,
            state="review",
            now=NOW_EPOCH,
            reason="ambiguous\x7fname",
        )
        ln_cache.put_cover(
            conn,
            key="catalog-1700000002",
            artist=None,
            album=None,
            state="review",
            now=NOW_EPOCH,
            reason="no cover",
        )
        song_key = ln_names.song_key(ARTIST, TITLE, None)
        ln_song_cache.put_song(
            conn,
            key=song_key,
            artist=ARTIST,
            title=TITLE,
            album=None,
            state="review",
            now=NOW_EPOCH,
            reason="2 recordings match",
        )
        code = self.main("review", "--json")
        self.assertEqual(code, 0)
        payload = json.loads(self.kit.out.getvalue())
        self.assertEqual(payload["artists"][0]["name"], del_artist)
        self.assertEqual(payload["covers"][0]["artist"], None)
        self.assertEqual(payload["covers"][0]["album"], None)
        self.assertIsNone(payload["songs"][0]["album"])


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()
