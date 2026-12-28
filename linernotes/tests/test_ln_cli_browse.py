"""Tests for `linernotes show` (artist, album, song, --json) and `linernotes list`."""

from __future__ import annotations

import json
import unittest

import _ln_fixtures  # noqa: F401 - puts linernotes src/ on sys.path
import ln_album_cache
import ln_cache
import ln_names
import ln_overrides
import ln_song_cache
from _ln_cases import ARTIST, JPEG, CliCase
from _ln_fixtures import MBID_1, MBID_2
from _ln_host_fixtures import NOW_EPOCH
from ln_types import AlbumOverride, ArtistOverride, Overrides, SongOverride

ALBUM = "Harbor Lights"
TITLE = "Low Water"
REC_1 = "00000000-0000-4000-8000-000000000011"
REC_2 = "00000000-0000-4000-8000-000000000012"


class ShowArtistJsonTest(CliCase):
    """`show --artist` in text and `--json` forms."""

    def test_artist_json_with_photo_and_credit(self) -> None:
        self.paths.photos.mkdir(parents=True)
        (self.paths.photos / "abc.jpg").write_bytes(JPEG)
        ln_cache.put_artist(
            self.cache(),
            key=ln_names.artist_key(ARTIST),
            name=ARTIST,
            state="sure",
            now=NOW_EPOCH,
            mbid=MBID_1,
            summary="An invented band.",
            page_url="https://en.wikipedia.org/wiki/Invented",
            photo_file="abc.jpg",
            photo_license="Fair use",
            photo_author="An Invented Photographer",
            photo_source="https://en.wikipedia.org/wiki/File:Invented.jpg",
            photo_nonfree=1,
        )
        self.assertEqual(self.main("show", "--artist", ARTIST, "--json"), 0)
        self.assertEqual(
            json.loads(self.out()),
            {
                "format": 1,
                "kind": "artist",
                "artist": ARTIST,
                "state": "sure",
                "mbid": MBID_1,
                "summary": "An invented band.",
                "page_url": "https://en.wikipedia.org/wiki/Invented",
                "photo": "photos/abc.jpg",
                "credit": {
                    "license": "Fair use",
                    "author": "An Invented Photographer",
                    "source_url": "https://en.wikipedia.org/wiki/File:Invented.jpg",
                    "nonfree": True,
                },
            },
        )

    def test_artist_json_not_held_exits_1_on_stderr(self) -> None:
        self.assertEqual(self.main("show", "--artist", ARTIST, "--json"), 1)
        self.assertEqual(self.out(), "")
        self.assertEqual(self.err(), f"not held: {ARTIST}\n")

    def test_artist_json_without_photo_and_with_del_char(self) -> None:
        name = "Band\x7fName"
        ln_cache.put_artist(
            self.cache(),
            key=ln_names.artist_key(name),
            name=name,
            state="sure",
            now=NOW_EPOCH,
            summary="Summary\x7ftext",
        )
        self.assertEqual(self.main("show", "--artist", name, "--json"), 0)
        payload = json.loads(self.out())
        self.assertEqual(payload["artist"], name)
        self.assertEqual(payload["summary"], "Summary\x7ftext")
        self.assertIsNone(payload["photo"])
        self.assertIsNone(payload["credit"])


class ShowAlbumTest(CliCase):
    """`show --artist --album` in text and `--json` forms."""

    def _put_album(self) -> None:
        ln_album_cache.put_album(
            self.cache(),
            key=ln_names.album_cover_key(ARTIST, ALBUM),
            artist=ARTIST,
            album=ALBUM,
            state="sure",
            now=NOW_EPOCH,
            mbid=MBID_2,
            year=2021,
            summary="An invented album.",
            page_url="https://en.wikipedia.org/wiki/Harbor_Lights",
            tracks=ln_album_cache.tracks_text(["Low Water", "High Tide"]),
        )

    def test_album_text_output(self) -> None:
        self._put_album()
        self.assertEqual(self.main("show", "--artist", ARTIST, "--album", ALBUM), 0)
        self.assertEqual(
            self.out().splitlines(),
            [
                f"artist: {ARTIST}",
                f"album: {ALBUM}",
                "state: sure",
                f"mbid: {MBID_2}",
                "year: 2021",
                "summary: An invented album.",
                "page: https://en.wikipedia.org/wiki/Harbor_Lights",
                "tracks: Low Water, High Tide",
            ],
        )

    def test_album_json_output_and_override(self) -> None:
        self._put_album()
        akey = ln_names.album_cover_key(ARTIST, ALBUM)
        ln_overrides.save(
            self.paths,
            Overrides(
                artists={},
                covers={},
                albums={akey: AlbumOverride(akey, ARTIST, ALBUM, summary="Owner note")},
            ),
        )
        self.assertEqual(
            self.main("show", "--artist", ARTIST, "--album", ALBUM, "--json"), 0
        )
        self.assertEqual(
            json.loads(self.out()),
            {
                "format": 1,
                "kind": "album",
                "artist": ARTIST,
                "album": ALBUM,
                "state": "sure",
                "mbid": MBID_2,
                "year": 2021,
                "summary": "Owner note",
                "page_url": None,
                "tracks": ["Low Water", "High Tide"],
            },
        )

    def test_album_not_held_text_and_json(self) -> None:
        self.assertEqual(self.main("show", "--artist", ARTIST, "--album", ALBUM), 1)
        self.assertEqual(self.out(), f"not held: {ARTIST} / {ALBUM}\n")
        self.kit.out.truncate(0)
        self.kit.out.seek(0)
        self.assertEqual(
            self.main("show", "--artist", ARTIST, "--album", ALBUM, "--json"), 1
        )
        self.assertEqual(self.out(), "")
        self.assertEqual(self.err(), f"not held: {ARTIST} / {ALBUM}\n")


class ShowSongTest(CliCase):
    """`show --artist --title [--album]` in text and `--json` forms."""

    def _put_song(self, *, album: str | None = ALBUM) -> None:
        ln_song_cache.put_song(
            self.cache(),
            key=ln_names.song_key(ARTIST, TITLE, album),
            artist=ARTIST,
            title=TITLE,
            album=album,
            state="sure",
            now=NOW_EPOCH,
            mbid=REC_1,
            writers=ln_song_cache.names_text(["A. Writer"]),
            producers=ln_song_cache.names_text(["B. Producer"]),
            featuring=ln_song_cache.names_text(["C. Guest"]),
            summary="An invented song.",
            page_url="https://en.wikipedia.org/wiki/Low_Water",
        )

    def test_song_text_with_album(self) -> None:
        self._put_song(album=ALBUM)
        self.assertEqual(
            self.main("show", "--artist", ARTIST, "--title", TITLE, "--album", ALBUM),
            0,
        )
        self.assertEqual(
            self.out().splitlines(),
            [
                f"artist: {ARTIST}",
                f"title: {TITLE}",
                f"album: {ALBUM}",
                "state: sure",
                f"mbid: {REC_1}",
                "writers: A. Writer",
                "producers: B. Producer",
                "featuring: C. Guest",
                "summary: An invented song.",
                "page: https://en.wikipedia.org/wiki/Low_Water",
            ],
        )

    def test_song_json_without_album(self) -> None:
        self._put_song(album=None)
        self.assertEqual(
            self.main("show", "--artist", ARTIST, "--title", TITLE, "--json"), 0
        )
        self.assertEqual(
            json.loads(self.out()),
            {
                "format": 1,
                "kind": "song",
                "artist": ARTIST,
                "title": TITLE,
                "album": None,
                "state": "sure",
                "mbid": REC_1,
                "writers": ["A. Writer"],
                "producers": ["B. Producer"],
                "featuring": ["C. Guest"],
                "summary": "An invented song.",
                "page_url": "https://en.wikipedia.org/wiki/Low_Water",
            },
        )

    def test_song_not_held_with_and_without_album(self) -> None:
        self.assertEqual(
            self.main("show", "--artist", ARTIST, "--title", TITLE, "--album", ALBUM),
            1,
        )
        self.assertEqual(self.out(), f"not held: {ARTIST} / {TITLE} [{ALBUM}]\n")
        self.kit.out.truncate(0)
        self.kit.out.seek(0)
        self.assertEqual(
            self.main("show", "--artist", ARTIST, "--title", TITLE, "--json"), 1
        )
        self.assertEqual(self.out(), "")
        self.assertEqual(self.err(), f"not held: {ARTIST} / {TITLE}\n")

    def test_show_invalid_blank_args_and_bad_overrides_exit_2(self) -> None:
        self.assertEqual(self.main("show", "--artist", ARTIST, "--album", "  "), 2)
        self.assertIn("--album is blank", self.err())
        self.assertEqual(self.main("show", "--artist", ARTIST, "--title", "  "), 2)
        self.assertIn("--title is blank", self.err())
        self.assertEqual(self.main("show", "--artist", "  ", "--album", ALBUM), 2)
        self.assertIn("--artist is blank", self.err())
        self.paths.overrides_file.parent.mkdir(parents=True, exist_ok=True)
        self.paths.overrides_file.write_bytes(b"not valid [ toml")
        self.assertEqual(self.main("show", "--artist", ARTIST), 2)
        self.assertIn("ERROR:", self.err())


class ListCommandTest(CliCase):
    """`linernotes list` filtering, sorting, overrides, schema-5, text and JSON."""

    def _populate(self) -> None:
        conn = self.cache()
        self.paths.photos.mkdir(parents=True, exist_ok=True)
        (self.paths.photos / "vo.jpg").write_bytes(JPEG)
        ln_cache.put_artist(
            conn, key=ln_names.artist_key(ARTIST), name=ARTIST, state="sure",
            now=NOW_EPOCH, mbid=MBID_1, summary="Bio.", photo_file="vo.jpg",
        )  # fmt: skip
        ln_cache.put_artist(
            conn, key=ln_names.artist_key("Amber Coast"), name="Amber Coast",
            state="review", now=NOW_EPOCH, photo_file="missing.jpg",
        )  # fmt: skip
        ln_album_cache.put_album(
            conn, key=ln_names.album_cover_key(ARTIST, ALBUM), artist=ARTIST,
            album=ALBUM, state="sure", now=NOW_EPOCH, mbid=MBID_2, summary="Album bio.",
        )  # fmt: skip
        ln_album_cache.put_album(
            conn, key=ln_names.album_cover_key("Amber Coast", "Tide"),
            artist="Amber Coast", album="Tide", state="failed", now=NOW_EPOCH,
            reason="timeout",
        )  # fmt: skip
        ln_song_cache.put_song(
            conn, key=ln_names.song_key(ARTIST, TITLE, ALBUM), artist=ARTIST,
            title=TITLE, album=ALBUM, state="sure", now=NOW_EPOCH, mbid=REC_1,
            summary="Song bio.",
        )  # fmt: skip
        ln_song_cache.put_song(
            conn, key=ln_names.song_key("Amber Coast", "Drift", None),
            artist="Amber Coast", title="Drift", album=None, state="no_match",
            now=NOW_EPOCH,
        )  # fmt: skip

    def test_empty_and_missing_db(self) -> None:
        self.assertEqual(self.main("list"), 0)
        self.assertEqual(self.out(), "nothing cached\n")
        self.kit.out.truncate(0)
        self.kit.out.seek(0)
        self.assertEqual(self.main("list", "--json"), 0)
        self.assertEqual(
            json.loads(self.out()),
            {"format": 1, "artists": [], "albums": [], "songs": []},
        )

    def test_schema_5_without_albums_or_songs_tables(self) -> None:
        conn = self.cache()
        ln_cache.put_artist(
            conn,
            key=ln_names.artist_key(ARTIST),
            name=ARTIST,
            state="sure",
            now=NOW_EPOCH,
        )
        conn.execute("DROP TABLE albums")
        conn.execute("DROP TABLE songs")
        self.assertEqual(self.main("list", "--json"), 0)
        payload = json.loads(self.out())
        self.assertEqual(len(payload["artists"]), 1)
        self.assertEqual(payload["albums"], [])
        self.assertEqual(payload["songs"], [])

    def test_populated_json_merges_overrides_and_sorts(self) -> None:
        self._populate()
        self.paths.overrides_dir.mkdir(parents=True, exist_ok=True)
        (self.paths.overrides_dir / "pending.jpg").write_bytes(JPEG)
        p_artist = "Cedar Pine"
        p_album_key = ln_names.album_cover_key(p_artist, "Dawn")
        p_song_key = ln_names.song_key(p_artist, "Echo", "Dawn")
        ln_overrides.save(
            self.paths,
            Overrides(
                artists={
                    ln_names.artist_key(p_artist): ArtistOverride(
                        p_artist, mbid=MBID_2, summary="Custom", photo="pending.jpg"
                    ),
                    ln_names.artist_key("Amber Coast"): ArtistOverride(
                        "Amber Coast", no_match=True
                    ),
                },
                covers={},
                albums={
                    p_album_key: AlbumOverride(
                        p_album_key, p_artist, "Dawn", mbid=MBID_1
                    ),
                },
                songs={
                    p_song_key: SongOverride(
                        p_song_key, p_artist, "Echo", "Dawn", summary="Notes"
                    ),
                    ln_names.song_key(ARTIST, TITLE, ALBUM): SongOverride(
                        ln_names.song_key(ARTIST, TITLE, ALBUM),
                        ARTIST,
                        TITLE,
                        ALBUM,
                        summary="Updated song note",
                    ),
                },
            ),
        )
        self.assertEqual(self.main("list", "--json"), 0)
        payload = json.loads(self.out())
        self.assertEqual(payload["format"], 1)
        self.assertEqual(
            [a["artist"] for a in payload["artists"]],
            ["Amber Coast", "Cedar Pine", ARTIST],
        )
        amber, cedar, velvet = payload["artists"]
        self.assertEqual(
            amber,
            {
                "artist": "Amber Coast",
                "state": "no_match",
                "mbid": None,
                "has_summary": False,
                "has_photo": False,
                "overridden": True,
            },
        )
        self.assertEqual(
            cedar,
            {
                "artist": p_artist,
                "state": "pending",
                "mbid": MBID_2,
                "has_summary": True,
                "has_photo": True,
                "overridden": True,
            },
        )
        self.assertEqual(
            velvet,
            {
                "artist": ARTIST,
                "state": "sure",
                "mbid": MBID_1,
                "has_summary": True,
                "has_photo": True,
                "overridden": False,
            },
        )
        self.assertEqual(
            [a["album"] for a in payload["albums"]], ["Tide", "Dawn", ALBUM]
        )
        self.assertEqual(payload["albums"][1]["state"], "pending")
        self.assertTrue(payload["albums"][1]["overridden"])
        self.assertEqual(
            [s["title"] for s in payload["songs"]], ["Drift", "Echo", TITLE]
        )
        self.assertEqual(payload["songs"][1]["state"], "pending")
        self.assertTrue(payload["songs"][1]["has_summary"])
        self.assertTrue(payload["songs"][1]["overridden"])

    def test_filters_kind_state_query_and_limit(self) -> None:
        self._populate()
        self.assertEqual(
            self.main("list", "--kind", "artists", "--state", "sure", "--json"), 0
        )
        payload = json.loads(self.out())
        self.assertEqual(len(payload["artists"]), 1)
        self.assertEqual(payload["albums"], [])
        self.assertEqual(payload["songs"], [])

        self.kit.out.truncate(0)
        self.kit.out.seek(0)
        self.assertEqual(self.main("list", "--query", "harbor", "--json"), 0)
        payload = json.loads(self.out())
        self.assertEqual(payload["artists"], [])
        self.assertEqual([a["album"] for a in payload["albums"]], [ALBUM])
        self.assertEqual([s["title"] for s in payload["songs"]], [TITLE])

        self.kit.out.truncate(0)
        self.kit.out.seek(0)
        self.assertEqual(self.main("list", "--limit", "1", "--json"), 0)
        payload = json.loads(self.out())
        self.assertEqual(len(payload["artists"]), 1)
        self.assertEqual(len(payload["albums"]), 1)
        self.assertEqual(len(payload["songs"]), 1)

    def test_text_output_and_errors(self) -> None:
        self._populate()
        ln_overrides.save(
            self.paths,
            Overrides(
                artists={
                    ln_names.artist_key(ARTIST): ArtistOverride(
                        ARTIST, summary="Custom"
                    )
                },
                covers={},
            ),
        )
        self.assertEqual(self.main("list"), 0)
        lines = self.out().splitlines()
        self.assertIn("artists:", lines)
        self.assertIn(f"  {ARTIST}  sure  (override)", lines)
        self.assertIn("albums:", lines)
        self.assertIn(f"  {ARTIST} / {ALBUM}  sure", lines)
        self.assertIn("songs:", lines)
        self.assertIn(f"  {ARTIST} / {TITLE} [{ALBUM}]  sure", lines)
        self.assertIn("  Amber Coast / Drift  no_match", lines)

        self.assertEqual(self.main("list", "--limit", "-1"), 2)
        self.assertIn("--limit", self.err())

        self.paths.overrides_file.write_bytes(b"bad [ toml")
        self.assertEqual(self.main("list"), 2)
        self.assertIn("ERROR:", self.err())


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
