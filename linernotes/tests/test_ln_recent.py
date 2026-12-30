"""Tests for the store's recent albums: `ln_store_read.recent_albums` and the relay wrapper."""

from __future__ import annotations

import itertools
import json
import unittest
from pathlib import Path
from unittest import mock

import _ln_fixtures
import ln_paths
import ln_read
import ln_store_read
from ln_store_read import RecentAlbum

import contract
import store_correct
import store_db
import store_ingest

NOW = 1_800_000_000
T0 = 1_793_000_000
REGISTRY = contract.load_registry()
CLIENT = "scrobbler"
FILE_PATH = "/Volumes/Library/Music/Invented/Album/01 Track.mp3"
#: A different invented file path, for the newest listen of an album.
NEWER_PATH = "/Volumes/Library/Music/Invented/Album/02 Track.mp3"
_SERIAL = itertools.count(1)


def play_id(serial: int) -> str:
    """An invented, well-formed uuid4 play ID, distinct per serial."""
    return f"{serial:08x}-0000-4000-8000-000000000000"


def listen(
    artist: str,
    album: str | None,
    at: int,
    *,
    title: str = "Quiet Engines",
    path: str | None = None,
    catalog_id: str | None = None,
    catalog_provider: str | None = None,
    play: str | None = None,
) -> dict[str, object]:
    """One invented listen heard at `at`, its own play unless `play` names one."""
    info: dict[str, object] = {
        "submission_client": CLIENT,
        "submission_client_version": "0.1.0",
        "duration_played": 201,
        "ls_play_id": play or play_id(next(_SERIAL)),
        "ls_piece": 1,
    }
    if path is not None:
        info["ls_source"] = "local_file"
        info["ls_file_path"] = path
    if catalog_id is not None:
        info["ls_source"] = "catalog"
        info["ls_catalog_id"] = catalog_id
    if catalog_provider is not None:
        info["ls_catalog_provider"] = catalog_provider
    metadata: dict[str, object] = {
        "artist_name": artist,
        "track_name": title,
        "additional_info": info,
    }
    if album is not None:
        metadata["release_name"] = album
    return {"listened_at": at, "track_metadata": metadata}


def play_of(entry: dict[str, object]) -> str:
    """The play ID an invented listen carries."""
    return str(store_db.info_of(entry)["ls_play_id"])


class RecentCase(unittest.TestCase):
    def setUp(self) -> None:
        self.home = _ln_fixtures.temp_home(self)
        self.path = self.home / "store" / "listens.db"
        self.conn = store_db.open_store(self.path)
        self.addCleanup(self.conn.close)

    def ingest(self, *listens: dict[str, object]) -> None:
        body = json.dumps({"listen_type": "import", "payload": list(listens)}).encode()
        result = store_ingest.ingest(self.conn, body, now=NOW, registry=REGISTRY)
        self.assertEqual(result.findings, (), result.findings)

    def correct(
        self, entry: dict[str, object], amend: dict[str, object] | None = None
    ) -> None:
        """An ignore of `entry`'s play, or an amend when `amend` is given."""
        store_correct.make_correction(
            self.conn,
            client=CLIENT,
            play_id=play_of(entry),
            kind=store_correct.IGNORE if amend is None else store_correct.AMEND,
            amend=amend,
            now=NOW,
            new_id=f"{next(_SERIAL):08x}-0000-4000-8000-000000000000",
            registry=REGISTRY,
        )

    def recent(
        self, limit: int = 10, path: Path | None = None
    ) -> tuple[RecentAlbum, ...]:
        return ln_store_read.recent_albums(
            path or self.path, limit=limit, timeout_s=1.0
        )


class RecentAlbumsTest(RecentCase):
    def test_newest_first_one_per_album_from_its_newest_listen(self) -> None:
        self.ingest(
            listen("Marigold Static", "Night Transit", T0, title="Old", path=FILE_PATH),
            listen("Ghost Choir", "Paper Moons", T0 + 10, catalog_id="1700000001"),
            listen(
                "Marigold Static",
                "Night Transit",
                T0 + 20,
                title="New",
                path=NEWER_PATH,
            ),
        )
        self.assertEqual(
            self.recent(),
            (
                RecentAlbum(
                    "Marigold Static", "Night Transit", None, NEWER_PATH, T0 + 20, "New"
                ),
                RecentAlbum(
                    "Ghost Choir",
                    "Paper Moons",
                    "1700000001",
                    None,
                    T0 + 10,
                    "Quiet Engines",
                ),
            ),
        )

    def test_the_same_album_by_two_artists_is_two_entries(self) -> None:
        self.ingest(
            listen("Marigold Static", "Night Transit", T0),
            listen("Ghost Choir", "Night Transit", T0 + 1),
        )
        self.assertEqual(
            [(a.artist, a.album) for a in self.recent()],
            [("Ghost Choir", "Night Transit"), ("Marigold Static", "Night Transit")],
        )

    def test_compilation_tracks_in_one_folder_collapse_to_one_entry(self) -> None:
        self.ingest(
            listen(
                "Marigold Static",
                "Holiday Compilation",
                T0,
                title="Track One",
                path="/Volumes/Library/Music/Compilations/Holiday/01.mp3",
            ),
            listen(
                "Ghost Choir",
                "Holiday Compilation",
                T0 + 10,
                title="Track Two",
                path="/Volumes/Library/Music/Compilations/Holiday/02.mp3",
            ),
            listen(
                "Radio Voice",
                "Holiday Compilation",
                T0 + 5,
                title="Different Album",
                path="/Volumes/Library/Music/Radio Voice/Holiday/01.mp3",
            ),
        )
        self.assertEqual(
            [(a.artist, a.album, a.last_title) for a in self.recent()],
            [
                ("Ghost Choir", "Holiday Compilation", "Track Two"),
                ("Radio Voice", "Holiday Compilation", "Different Album"),
            ],
        )

    def test_compilation_tracks_with_one_catalog_id_collapse_to_one_entry(self) -> None:
        self.ingest(
            listen(
                "Marigold Static",
                "Holiday Compilation",
                T0,
                title="Track One",
                catalog_id="1700000099",
            ),
            listen(
                "Ghost Choir",
                "Holiday Compilation",
                T0 + 10,
                title="Track Two",
                catalog_id="1700000099",
            ),
            listen(
                "Radio Voice",
                "Holiday Compilation",
                T0 + 5,
                title="Other Catalog",
                catalog_id="1700000100",
            ),
        )
        self.assertEqual(
            [(a.artist, a.album, a.catalog_id) for a in self.recent()],
            [
                ("Ghost Choir", "Holiday Compilation", "1700000099"),
                ("Radio Voice", "Holiday Compilation", "1700000100"),
            ],
        )

    def test_non_apple_providers_group_by_normalized_artist_and_album(self) -> None:
        self.ingest(
            listen(
                "Marigold Static",
                "Night Transit",
                T0,
                title="Track 1",
                catalog_id="spTrack1",
                catalog_provider="spotify",
            ),
            listen(
                "marigold  static!",
                "night transit",
                T0 + 10,
                title="Track 2",
                catalog_id="spTrack2",
                catalog_provider="spotify",
            ),
            listen(
                "Ghost Choir",
                "Night Transit",
                T0 + 5,
                title="Other Artist",
                catalog_id="spTrack1",
                catalog_provider="spotify",
            ),
        )
        got = self.recent()
        self.assertEqual(
            [(a.artist, a.album, a.catalog_provider, a.last_title) for a in got],
            [
                ("marigold  static!", "night transit", "spotify", "Track 2"),
                ("Ghost Choir", "Night Transit", "spotify", "Other Artist"),
            ],
        )

    def test_a_listen_without_an_album_is_skipped(self) -> None:
        self.ingest(
            listen("Marigold Static", "Night Transit", T0),
            listen("Radio Voice", None, T0 + 5),
        )
        self.assertEqual([a.album for a in self.recent()], ["Night Transit"])

    def test_the_limit_is_honored(self) -> None:
        self.ingest(*(listen("Ghost Choir", f"Album {n}", T0 + n) for n in range(5)))
        self.assertEqual(
            [a.album for a in self.recent(limit=2)], ["Album 4", "Album 3"]
        )
        self.assertEqual(self.recent(limit=0), ())

    def test_an_absent_database_is_empty(self) -> None:
        self.assertEqual(self.recent(path=self.home / "absent.db"), ())

    def raw_row(self, submission_id: int | None) -> str:
        """A listens row by hand, for a body or submission that ingest never stores.

        Returns the row's play ID.
        """
        play = play_id(next(_SERIAL))
        self.conn.execute(
            "INSERT INTO listens(submission_id, payload_index, submission_client, play_id,"
            " piece, listened_at, artist_name, track_name, release_name, media_type,"
            " source, length_ms, heard_ms) VALUES (?, 0, ?, ?, 1, ?, 'Ghost Choir', 't',"
            " 'Odd Album', 'music', 'catalog', NULL, 1)",
            (submission_id, CLIENT, play, T0 + 1),
        )
        self.conn.commit()
        return play

    def assert_body_costs_the_path(self, body: bytes) -> None:
        self.ingest(listen("Marigold Static", "Night Transit", T0, path=FILE_PATH))
        cursor = self.conn.execute(
            "INSERT INTO submissions(body, received_at) VALUES (?, ?)", (body, NOW)
        )
        self.raw_row(cursor.lastrowid)
        self.assert_odd_album_has_no_path()

    def test_a_body_that_is_not_json_costs_the_path_never_the_call(self) -> None:
        self.assert_body_costs_the_path(b"{not")

    def test_a_payload_entry_that_is_not_an_object(self) -> None:
        self.assert_body_costs_the_path(json.dumps({"payload": ["x"]}).encode())

    def test_a_body_whose_metadata_is_not_an_object(self) -> None:
        body: dict[str, object] = {"payload": [{"track_metadata": []}]}
        self.assert_body_costs_the_path(json.dumps(body).encode())

    def test_a_non_object_info_with_an_info_amend_costs_the_path(self) -> None:
        # Regression: apply_amend merged the amend's additional_info into a stored list and
        # raised, failing the whole call instead of costing this album its path.
        self.ingest(listen("Marigold Static", "Night Transit", T0, path=FILE_PATH))
        body: dict[str, object] = {
            "payload": [{"track_metadata": {"additional_info": []}}]
        }
        cursor = self.conn.execute(
            "INSERT INTO submissions(body, received_at) VALUES (?, ?)",
            (json.dumps(body).encode(), NOW),
        )
        play = self.raw_row(cursor.lastrowid)
        # By hand: make_correction refuses an amend its contract check cannot pass.
        self.conn.execute(
            "INSERT INTO corrections (id, submission_client, play_id, kind, amend,"
            " made_at, undone_at) VALUES (?, ?, ?, 'amend', ?, ?, NULL)",
            (
                play_id(next(_SERIAL)),
                CLIENT,
                play,
                json.dumps({"additional_info": {"ls_file_path": NEWER_PATH}}),
                NOW,
            ),
        )
        self.conn.commit()
        self.assert_odd_album_has_no_path()

    def test_a_listen_whose_submission_is_gone(self) -> None:
        self.ingest(listen("Marigold Static", "Night Transit", T0, path=FILE_PATH))
        self.conn.execute("PRAGMA foreign_keys = OFF")
        self.raw_row(999)
        self.assert_odd_album_has_no_path()

    def assert_odd_album_has_no_path(self) -> None:
        self.assertEqual(
            self.recent(),
            (
                RecentAlbum("Ghost Choir", "Odd Album", None, None, T0 + 1, "t"),
                RecentAlbum(
                    "Marigold Static",
                    "Night Transit",
                    None,
                    FILE_PATH,
                    T0,
                    "Quiet Engines",
                ),
            ),
        )

    def test_a_store_of_another_schema_is_refused(self) -> None:
        self.conn.execute(f"PRAGMA user_version = {store_db.SCHEMA_VERSION + 1}")
        self.conn.commit()
        with self.assertRaises(store_db.StoreError):
            self.recent()

    def test_the_read_waits_the_given_timeout_on_the_store_s_opener(self) -> None:
        real = ln_store_read.open_readonly
        with mock.patch.object(ln_store_read, "open_readonly", side_effect=real) as one:
            ln_store_read.recent_albums(self.path, limit=1, timeout_s=0.25)
        one.assert_called_once_with(self.path, timeout=0.25)


class CorrectedRecentAlbumsTest(RecentCase):
    def test_an_ignored_listen_is_not_counted(self) -> None:
        older = listen("Marigold Static", "Night Transit", T0, title="Kept")
        newer = listen("Marigold Static", "Night Transit", T0 + 20, title="Ignored")
        alone = listen("Ghost Choir", "Paper Moons", T0 + 10)
        self.ingest(older, alone, newer)
        self.correct(newer)
        self.correct(alone)
        self.assertEqual(
            self.recent(),
            (RecentAlbum("Marigold Static", "Night Transit", None, None, T0, "Kept"),),
        )

    def test_a_corrected_artist_and_album_are_used(self) -> None:
        typo = listen(
            "Marigld Static", "Nite Transit", T0 + 20, title="Typo", path=FILE_PATH
        )
        self.ingest(listen("Marigold Static", "Night Transit", T0), typo)
        self.correct(
            typo,
            {
                "artist_name": "Marigold Static",
                "release_name": "Night Transit",
                "track_name": "Fixed",
                "additional_info": {"ls_file_path": NEWER_PATH},
            },
        )
        self.assertEqual(
            self.recent(),
            (
                RecentAlbum(
                    "Marigold Static",
                    "Night Transit",
                    None,
                    NEWER_PATH,
                    T0 + 20,
                    "Fixed",
                ),
            ),
        )

    def test_an_amend_removing_the_album_skips_the_listen(self) -> None:
        entry = listen("Ghost Choir", "Paper Moons", T0)
        self.ingest(entry)
        self.correct(entry, {"release_name": None})
        self.assertEqual(self.recent(), ())

    def test_podcast_media_type_is_preserved(self) -> None:
        podcast = listen("Show Host", "Daily Briefing", T0, title="Episode 42")
        meta = podcast["track_metadata"]
        assert isinstance(meta, dict)
        info = meta["additional_info"]
        assert isinstance(info, dict)
        info["ls_media_type"] = "podcast"
        self.ingest(podcast)
        self.assertEqual(
            self.recent(),
            (
                RecentAlbum(
                    "Show Host",
                    "Daily Briefing",
                    None,
                    None,
                    T0,
                    "Episode 42",
                    media_type="podcast",
                ),
            ),
        )


class DamagedCorrectionTest(RecentCase):
    """A damaged correction row costs its play the correction, never the read."""

    def raw_correction(self, entry: dict[str, object], amend: str) -> None:
        """An active amend of `entry`'s play holding `amend` as stored, by hand.

        By hand, because make_correction refuses any amend that is not a checked object.
        """
        self.conn.execute(
            "INSERT INTO corrections (id, submission_client, play_id, kind, amend,"
            " made_at, undone_at) VALUES (?, ?, ?, 'amend', ?, ?, NULL)",
            (play_id(next(_SERIAL)), CLIENT, play_of(entry), amend, NOW),
        )
        self.conn.commit()

    def assert_damaged_amend_is_skipped(self, amend: str) -> None:
        damaged = listen("Marigold Static", "Night Transit", T0 + 20, path=FILE_PATH)
        ignored = listen("Ghost Choir", "Paper Moons", T0 + 10)
        self.ingest(damaged, ignored)
        self.raw_correction(damaged, amend)
        self.correct(ignored)  # a sound correction beside it still applies
        self.assertEqual(
            self.recent(),
            (
                RecentAlbum(
                    "Marigold Static",
                    "Night Transit",
                    None,
                    FILE_PATH,
                    T0 + 20,
                    "Quiet Engines",
                ),
            ),
        )

    def test_an_amend_that_is_not_json_is_skipped(self) -> None:
        # Regression: correction_of raised JSONDecodeError and failed the whole read.
        self.assert_damaged_amend_is_skipped("{not json")

    def test_an_amend_that_is_not_an_object_is_skipped(self) -> None:
        # Regression: apply_amend called .items() on a list and raised AttributeError.
        self.assert_damaged_amend_is_skipped("[1, 2]")

    def test_an_amend_whose_info_is_not_an_object_is_skipped(self) -> None:
        # Regression: apply_amend merged a number as additional_info and raised.
        self.assert_damaged_amend_is_skipped(json.dumps({"additional_info": 5}))


class ReadApiTest(RecentCase):
    def test_the_relay_reads_the_store_through_its_paths(self) -> None:
        paths = ln_paths.paths_for(self.home)
        with mock.patch.object(
            ln_store_read, "recent_albums", return_value=()
        ) as inner:
            self.assertEqual(ln_read.recent_albums(paths, limit=3), ())
        inner.assert_called_once_with(
            paths.store_db, limit=3, timeout_s=ln_read.READ_TIMEOUT_S
        )


if __name__ == "__main__":  # pragma: no cover - direct entry point
    unittest.main()
