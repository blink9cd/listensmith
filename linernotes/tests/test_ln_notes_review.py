"""Tests for album/song override CLI, candidate storage, schema upgrade, and `review`."""

from __future__ import annotations

import contextlib
import io
import json
import sqlite3
import unittest

import _ln_fixtures
import ln_album
import ln_album_cache
import ln_cache
import ln_names
import ln_overrides
import ln_song
import ln_song_cache
from _ln_cases import ARTIST, CliCase
from _ln_fixtures import MBID_1, MBID_2, MBID_3
from _ln_host_fixtures import NOW_EPOCH
from ln_types import AlbumOverride, Context, Overrides, ReleaseGroup, SongOverride

ALBUM = "Harbor Lights"
TITLE = "Low Water"
REC_1 = "00000000-0000-4000-8000-000000000011"
REC_2 = "00000000-0000-4000-8000-000000000012"


class AlbumSongCliOverrideTest(CliCase):
    def setUp(self) -> None:
        super().setUp()
        conn = self.cache()
        self.akey = ln_names.album_cover_key(ARTIST, ALBUM)
        self.skey = ln_names.song_key(ARTIST, TITLE, ALBUM)
        self.skey_bare = ln_names.song_key(ARTIST, TITLE, None)
        ln_album_cache.put_album(
            conn, key=self.akey, artist=ARTIST, album=ALBUM, state="review",
            now=NOW_EPOCH, reason="2 release groups match",
        )  # fmt: skip
        ln_song_cache.put_song(
            conn, key=self.skey, artist=ARTIST, title=TITLE, album=ALBUM, state="review",
            now=NOW_EPOCH, reason="2 recordings match",
        )  # fmt: skip
        ln_song_cache.put_song(
            conn, key=self.skey_bare, artist=ARTIST, title=TITLE, album=None, state="review",
            now=NOW_EPOCH, reason="2 recordings match",
        )  # fmt: skip

    def test_album_mbid_override_saves_and_clears_album_row(self) -> None:
        code = self.main(
            "override", "--artist", ARTIST, "--album", ALBUM, "--mbid", MBID_2
        )
        self.assertEqual(code, 0)
        loaded = ln_overrides.load(self.paths)
        self.assertEqual(loaded.albums[self.akey].mbid, MBID_2)
        self.assertIsNone(ln_album_cache.album_row(self.cache(), self.akey))

    def test_album_no_match_override_saves_and_clears_album_row(self) -> None:
        code = self.main("override", "--artist", ARTIST, "--album", ALBUM, "--no-match")
        self.assertEqual(code, 0)
        self.assertTrue(ln_overrides.load(self.paths).albums[self.akey].no_match)
        self.assertIsNone(ln_album_cache.album_row(self.cache(), self.akey))

    def test_album_summary_override_saves_and_keeps_album_row(self) -> None:
        summary = self.kit.home / "album.txt"
        summary.write_bytes(b"Owner album note.\n")
        code = self.main(
            "override",
            "--artist",
            ARTIST,
            "--album",
            ALBUM,
            "--summary-file",
            str(summary),
        )
        self.assertEqual(code, 0)
        self.assertEqual(
            ln_overrides.load(self.paths).albums[self.akey].summary, "Owner album note."
        )
        self.assertIsNotNone(ln_album_cache.album_row(self.cache(), self.akey))

    def test_song_mbid_override_with_album_saves_and_clears_song_row(self) -> None:
        code = self.main(
            "override",
            "--artist",
            ARTIST,
            "--title",
            TITLE,
            "--album",
            ALBUM,
            "--mbid",
            REC_1,
        )
        self.assertEqual(code, 0)
        loaded = ln_overrides.load(self.paths)
        self.assertEqual(loaded.songs[self.skey].mbid, REC_1)
        self.assertIsNone(ln_song_cache.song_row(self.cache(), self.skey))
        self.assertIsNotNone(ln_song_cache.song_row(self.cache(), self.skey_bare))

    def test_song_no_match_without_album_saves_and_clears_bare_song_row(self) -> None:
        code = self.main("override", "--artist", ARTIST, "--title", TITLE, "--no-match")
        self.assertEqual(code, 0)
        self.assertTrue(ln_overrides.load(self.paths).songs[self.skey_bare].no_match)
        self.assertIsNone(ln_song_cache.song_row(self.cache(), self.skey_bare))
        self.assertIsNotNone(ln_song_cache.song_row(self.cache(), self.skey))

    def test_song_summary_override_saves_and_keeps_song_row(self) -> None:
        summary = self.kit.home / "song.txt"
        summary.write_bytes(b"Owner song note.\n")
        code = self.main(
            "override",
            "--artist",
            ARTIST,
            "--title",
            TITLE,
            "--summary-file",
            str(summary),
        )
        self.assertEqual(code, 0)
        self.assertEqual(
            ln_overrides.load(self.paths).songs[self.skey_bare].summary,
            "Owner song note.",
        )
        self.assertIsNotNone(ln_song_cache.song_row(self.cache(), self.skey_bare))

    def test_photo_with_album_or_title_is_a_usage_error(self) -> None:
        photo = self.kit.home / "p.jpg"
        photo.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 16)
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as caught:
                self.main(
                    "override",
                    "--artist",
                    ARTIST,
                    "--album",
                    ALBUM,
                    "--photo",
                    str(photo),
                )
            self.assertEqual(caught.exception.code, 2)
            with self.assertRaises(SystemExit) as caught2:
                self.main(
                    "override",
                    "--artist",
                    ARTIST,
                    "--title",
                    TITLE,
                    "--photo",
                    str(photo),
                )
            self.assertEqual(caught2.exception.code, 2)

    def test_blank_album_or_title_is_refused(self) -> None:
        for argv in (
            ("override", "--artist", "   ", "--album", ALBUM, "--no-match"),
            ("override", "--artist", ARTIST, "--album", "   ", "--no-match"),
            ("override", "--artist", ARTIST, "--album", ALBUM, "--mbid", "not-a-uuid"),
            ("override", "--artist", "   ", "--title", TITLE, "--no-match"),
            ("override", "--artist", ARTIST, "--title", "   ", "--no-match"),
            (
                "override",
                "--artist",
                ARTIST,
                "--title",
                TITLE,
                "--album",
                "  ",
                "--no-match",
            ),
            ("override", "--artist", ARTIST, "--title", TITLE, "--mbid", "not-a-uuid"),
        ):
            with self.subTest(argv=argv):
                self.assertEqual(self.main(*argv), 1)


class CandidatesAndFetchOverrideTest(CliCase):
    def make_ctx(
        self, routes: dict[str, object], overrides: Overrides | None = None
    ) -> Context:
        fetch = _ln_fixtures.FakeFetch(
            {
                url: json.dumps(doc).encode("utf-8")
                if not isinstance(doc, bytes)
                else doc
                for url, doc in routes.items()
            }
        )
        conn = self.cache()
        ln_cache.put_artist(
            conn, key=ln_names.artist_key(ARTIST), name=ARTIST, state="sure",
            now=NOW_EPOCH, mbid=MBID_1,
        )  # fmt: skip
        return Context(
            fetch=fetch,
            cache=conn,
            paths=self.paths,
            overrides=overrides or Overrides(artists={}, covers={}),
            now=lambda: NOW_EPOCH,
        )

    def test_tied_album_records_candidates_and_lists_them_in_review(self) -> None:
        groups = [
            ReleaseGroup(ALBUM, 2020, MBID_2, "Album"),
            ReleaseGroup(ALBUM, 2022, MBID_3, "Album"),
        ]
        ctx = self.make_ctx({})
        outcome = ln_album.fetch_album(
            ctx, ln_album.album_request(ARTIST, ALBUM), groups={MBID_1: groups}
        )
        self.assertEqual(outcome.state, "review")
        row = ln_album_cache.album_row(
            ctx.cache, ln_names.album_cover_key(ARTIST, ALBUM)
        )
        assert row is not None
        candidates = ln_album_cache.candidates_of(row["candidates"])
        self.assertEqual(
            candidates,
            ((MBID_2, f"{ALBUM} (Album, 2020)"), (MBID_3, f"{ALBUM} (Album, 2022)")),
        )
        self.assertEqual(self.main("review"), 0)
        out = self.out()
        self.assertIn(f"album: {ARTIST} / {ALBUM}", out)
        self.assertIn(MBID_2, out)
        self.assertIn(MBID_3, out)
        self.assertIn("--album=", out)

    def test_tied_song_records_candidates_and_lists_them_in_review(self) -> None:
        search_url = (
            f"https://musicbrainz.org/ws/2/recording?query=recording%3A%22Low%20Water%22"
            f"%20AND%20arid%3A{MBID_1}&fmt=json&limit=25"
        )
        ctx = self.make_ctx(
            {
                search_url: {
                    "recordings": [
                        {"id": REC_1, "title": TITLE},
                        {"id": REC_2, "title": TITLE},
                    ]
                }
            }
        )
        outcome = ln_song.fetch_song(ctx, ln_song.song_request(ARTIST, TITLE, None))
        self.assertEqual(outcome.state, "review")
        row = ln_song_cache.song_row(ctx.cache, ln_names.song_key(ARTIST, TITLE, None))
        assert row is not None
        self.assertEqual(
            ln_album_cache.candidates_of(row["candidates"]),
            ((REC_1, TITLE), (REC_2, TITLE)),
        )
        self.assertEqual(self.main("review"), 0)
        out = self.out()
        self.assertIn(f"song: {ARTIST} / {TITLE}", out)
        self.assertIn(REC_1, out)
        self.assertIn(REC_2, out)
        self.assertIn("--title=", out)

        # A tied song with an album carries --album= in its review command too.
        skey_with_album = ln_names.song_key(ARTIST, TITLE, ALBUM)
        ln_song_cache.put_song(
            ctx.cache, key=skey_with_album, artist=ARTIST, title=TITLE, album=ALBUM,
            state="review", now=NOW_EPOCH, reason="2 recordings match",
            candidates=ln_album_cache.candidates_text(((REC_1, TITLE),)),
        )  # fmt: skip
        self.assertEqual(self.main("review"), 0)
        self.assertIn(f"[{ALBUM}]", self.out())
        self.assertIn("--album=", self.out())
        # Damaged candidate entries are ignored safely.
        self.assertEqual(
            ln_album_cache.candidates_of('["bad", [1, "x"], ["id", "ok"]]'),
            (("id", "ok"),),
        )

    def test_review_hides_answered_album_and_song(self) -> None:
        conn = self.cache()
        akey = ln_names.album_cover_key(ARTIST, ALBUM)
        skey = ln_names.song_key(ARTIST, TITLE, ALBUM)
        ln_album_cache.put_album(
            conn, key=akey, artist=ARTIST, album=ALBUM, state="review",
            now=NOW_EPOCH, reason="2 release groups match",
            candidates=ln_album_cache.candidates_text(((MBID_2, ALBUM),)),
        )  # fmt: skip
        ln_song_cache.put_song(
            conn, key=skey, artist=ARTIST, title=TITLE, album=ALBUM, state="review",
            now=NOW_EPOCH, reason="2 recordings match",
            candidates=ln_album_cache.candidates_text(((REC_1, TITLE),)),
        )  # fmt: skip
        ln_overrides.save(
            self.paths,
            Overrides(
                artists={},
                covers={},
                albums={akey: AlbumOverride(akey, ARTIST, ALBUM, mbid=MBID_2)},
                songs={skey: SongOverride(skey, ARTIST, TITLE, ALBUM, no_match=True)},
            ),
        )
        self.assertEqual(self.main("review"), 0)
        self.assertEqual(self.out().strip(), "nothing to review")

    def test_album_mbid_and_no_match_overrides_apply_on_fetch(self) -> None:
        akey = ln_names.album_cover_key(ARTIST, ALBUM)
        group_url = f"https://musicbrainz.org/ws/2/release-group/{MBID_2}?inc=url-rels+releases&fmt=json"
        ctx = self.make_ctx(
            {
                group_url: {
                    "id": MBID_2,
                    "first-release-date": "2021",
                    "relations": [],
                    "releases": [],
                }
            },
            overrides=Overrides(
                artists={},
                covers={},
                albums={akey: AlbumOverride(akey, ARTIST, ALBUM, mbid=MBID_2)},
            ),
        )
        outcome = ln_album.fetch_album(
            ctx, ln_album.album_request(ARTIST, ALBUM), groups={}
        )
        self.assertEqual(outcome.state, "sure")
        row = ln_album_cache.album_row(ctx.cache, akey)
        assert row is not None
        self.assertEqual(row["mbid"], MBID_2)
        # Already held under the overridden MBID: skipped on a second fetch.
        again = ln_album.fetch_album(
            ctx, ln_album.album_request(ARTIST, ALBUM), groups={}
        )
        self.assertEqual(again.state, "skipped")

        # Now test no_match override (first settles, second skips).
        ln_album_cache.clear_album(ctx.cache, akey)
        ctx2 = self.make_ctx(
            {},
            overrides=Overrides(
                artists={},
                covers={},
                albums={akey: AlbumOverride(akey, ARTIST, ALBUM, no_match=True)},
            ),
        )
        outcome2 = ln_album.fetch_album(
            ctx2, ln_album.album_request(ARTIST, ALBUM), groups={}
        )
        self.assertEqual(outcome2.state, "no_match")
        outcome3 = ln_album.fetch_album(
            ctx2, ln_album.album_request(ARTIST, ALBUM), groups={}
        )
        self.assertEqual(outcome3.state, "skipped")

    def test_song_mbid_and_no_match_overrides_apply_on_fetch(self) -> None:
        skey = ln_names.song_key(ARTIST, TITLE, None)
        rec_url = (
            f"https://musicbrainz.org/ws/2/recording/{REC_1}"
            "?inc=artist-credits+artist-rels+work-rels+url-rels&fmt=json"
        )
        ctx = self.make_ctx(
            {
                rec_url: {
                    "id": REC_1,
                    "title": TITLE,
                    "artist-credit": [],
                    "relations": [],
                }
            },
            overrides=Overrides(
                artists={},
                covers={},
                songs={skey: SongOverride(skey, ARTIST, TITLE, None, mbid=REC_1)},
            ),
        )
        outcome = ln_song.fetch_song(ctx, ln_song.song_request(ARTIST, TITLE, None))
        self.assertEqual(outcome.state, "sure")
        row = ln_song_cache.song_row(ctx.cache, skey)
        assert row is not None
        self.assertEqual(row["mbid"], REC_1)
        again = ln_song.fetch_song(ctx, ln_song.song_request(ARTIST, TITLE, None))
        self.assertEqual(again.state, "skipped")

        ln_song_cache.clear_song(ctx.cache, skey)
        ctx2 = self.make_ctx(
            {},
            overrides=Overrides(
                artists={},
                covers={},
                songs={skey: SongOverride(skey, ARTIST, TITLE, None, no_match=True)},
            ),
        )
        outcome2 = ln_song.fetch_song(ctx2, ln_song.song_request(ARTIST, TITLE, None))
        self.assertEqual(outcome2.state, "no_match")
        outcome3 = ln_song.fetch_song(ctx2, ln_song.song_request(ARTIST, TITLE, None))
        self.assertEqual(outcome3.state, "skipped")

    def test_schema_6_upgrades_cleanly_to_add_candidates_columns(self) -> None:
        path = self.paths.cache_db
        path.parent.mkdir(parents=True, exist_ok=True)
        raw = sqlite3.connect(path, isolation_level=None)
        raw.executescript(
            """
            CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            INSERT INTO meta(key, value) VALUES('schema_version', '6');
            CREATE TABLE artists(key TEXT PRIMARY KEY, name TEXT NOT NULL, state TEXT NOT NULL,
              mbid TEXT, wikidata TEXT, summary TEXT, page_url TEXT, photo_file TEXT,
              photo_license TEXT, photo_author TEXT, photo_source TEXT, photo_nonfree INTEGER,
              reason TEXT, fetched_at INTEGER NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
              retry_at INTEGER);
            CREATE TABLE candidates(artist_key TEXT NOT NULL, mbid TEXT NOT NULL, name TEXT NOT NULL,
              disambiguation TEXT NOT NULL, matched_albums TEXT NOT NULL,
              PRIMARY KEY (artist_key, mbid));
            CREATE TABLE covers(key TEXT PRIMARY KEY, artist TEXT, album TEXT, catalog_id TEXT,
              state TEXT NOT NULL, file TEXT, source_url TEXT, reason TEXT,
              fetched_at INTEGER NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, retry_at INTEGER);
            CREATE TABLE cursor(name TEXT PRIMARY KEY, value INTEGER NOT NULL);
            CREATE TABLE albums(key TEXT PRIMARY KEY, artist TEXT NOT NULL, album TEXT NOT NULL,
              state TEXT NOT NULL, mbid TEXT, artist_mbid TEXT, wikidata TEXT, year INTEGER,
              summary TEXT, page_url TEXT, tracks TEXT, recordings TEXT, reason TEXT,
              fetched_at INTEGER NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, retry_at INTEGER);
            CREATE TABLE songs(key TEXT PRIMARY KEY, artist TEXT NOT NULL, title TEXT NOT NULL,
              album TEXT, state TEXT NOT NULL, mbid TEXT, artist_mbid TEXT, work TEXT,
              wikidata TEXT, writers TEXT, producers TEXT, featuring TEXT, summary TEXT,
              page_url TEXT, reason TEXT, fetched_at INTEGER NOT NULL,
              attempts INTEGER NOT NULL DEFAULT 0, retry_at INTEGER);
            """
        )
        raw.close()
        conn = ln_cache.open_cache(path)
        self.addCleanup(conn.close)
        self.assertEqual(
            ln_cache.get_meta(conn, "schema_version"), str(ln_cache.SCHEMA_VERSION)
        )
        album_cols = {r[1] for r in conn.execute("PRAGMA table_info(albums)")}
        song_cols = {r[1] for r in conn.execute("PRAGMA table_info(songs)")}
        self.assertIn("candidates", album_cols)
        self.assertIn("candidates", song_cols)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
