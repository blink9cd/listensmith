"""Tests for ln_store_read: new store rows past a cursor, read through a read-only connection."""

from __future__ import annotations

import json
import unittest
from unittest import mock

import _ln_fixtures
import ln_names
import ln_store_read
from ln_types import ArtistSeed, CoverRequest

import contract
import store_db
import store_ingest

NOW = 1_800_000_000
REGISTRY = contract.load_registry()
PLAY_1 = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
PLAY_2 = "1b2c3d4e-5f60-4b7c-9d8e-0f1a2b3c4d5e"
PLAY_3 = "2c3d4e5f-6071-4c8d-ae9f-1a2b3c4d5e6f"
PLAY_4 = "3d4e5f60-7182-4d9e-bfa0-2b3c4d5e6f70"


def listen(
    play_id: str,
    artist: str,
    album: str | None,
    *,
    source: str | None = None,
    catalog_id: str | None = None,
    catalog_provider: str | None = None,
    artwork_url: str | None = None,
) -> dict[str, object]:
    """One invented listen shaped like the contract's single-catalog-stream sample."""
    info: dict[str, object] = {
        "submission_client": "scrobbler",
        "submission_client_version": "0.1.0",
        "duration_played": 201,
        "ls_play_id": play_id,
        "ls_piece": 1,
    }
    if source is not None:
        info["ls_source"] = source
    if catalog_id is not None:
        info["ls_catalog_id"] = catalog_id
    if catalog_provider is not None:
        info["ls_catalog_provider"] = catalog_provider
    if artwork_url is not None:
        info["ls_artwork_url"] = artwork_url
    if source == "local_file":
        info["ls_file_path"] = "/Volumes/Library/Music/Invented/Album/01 Track.mp3"
    metadata: dict[str, object] = {
        "artist_name": artist,
        "track_name": "Quiet Engines",
        "additional_info": info,
    }
    if album is not None:
        metadata["release_name"] = album
    return {"listened_at": 1793000000, "track_metadata": metadata}


class StoreCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = _ln_fixtures.temp_home(self)
        self.path = folder / "store" / "listens.db"
        self.conn = store_db.open_store(self.path)
        self.addCleanup(self.conn.close)

    def ingest(self, *listens: dict[str, object]) -> None:
        body = json.dumps({"listen_type": "import", "payload": list(listens)}).encode()
        result = store_ingest.ingest(self.conn, body, now=NOW, registry=REGISTRY)
        self.assertEqual(result.findings, (), result.findings)

    def raw_row(
        self, play_id: str, body: bytes, index: int, artist: str = "Ghost Choir"
    ) -> None:
        """A submission and a listens row inserted by hand, for shapes ingest refuses."""
        cursor = self.conn.execute(
            "INSERT INTO submissions(body, received_at) VALUES (?, ?)", (body, NOW)
        )
        self.conn.execute(
            "INSERT INTO listens(submission_id, payload_index, submission_client, play_id,"
            " piece, listened_at, artist_name, track_name, release_name, media_type, source,"
            " length_ms, heard_ms) VALUES (?, ?, 'scrobbler', ?, 1, 1, ?, 't', 'Odd Album',"
            " 'music', 'catalog', NULL, 1)",
            (cursor.lastrowid, index, play_id, artist),
        )


class ReadNewTest(StoreCase):
    def test_reads_local_and_catalog_listens(self) -> None:
        self.ingest(
            listen(PLAY_1, "Marigold Static", "Night Transit", source="local_file"),
            listen(
                PLAY_2,
                "Marigold Static",
                "Quiet Harbor",
                source="catalog",
                catalog_id="1700000001",
            ),
        )
        rows = ln_store_read.read_new(self.path, 0)
        self.assertEqual(
            rows.seeds,
            [
                ArtistSeed(
                    "Marigold Static", frozenset({"Night Transit", "Quiet Harbor"})
                )
            ],
        )
        self.assertEqual(
            rows.covers,
            [
                CoverRequest(
                    ln_names.album_cover_key("Marigold Static", "Night Transit"),
                    "Marigold Static",
                    "Night Transit",
                    None,
                ),
                CoverRequest(
                    ln_names.catalog_cover_key("1700000001"),
                    "Marigold Static",
                    "Quiet Harbor",
                    "1700000001",
                ),
            ],
        )
        self.assertEqual(rows.count, 2)
        self.assertGreater(rows.last_id, 0)

    def test_cursor_advances_and_a_second_read_is_empty(self) -> None:
        self.ingest(
            listen(PLAY_1, "Marigold Static", "Night Transit", source="local_file")
        )
        first = ln_store_read.read_new(self.path, 0)
        again = ln_store_read.read_new(self.path, first.last_id)
        self.assertEqual((again.seeds, again.covers, again.count), ([], [], 0))
        self.assertEqual(again.last_id, first.last_id)

    def test_only_rows_past_the_cursor_are_read(self) -> None:
        self.ingest(
            listen(PLAY_1, "Marigold Static", "Night Transit", source="local_file")
        )
        cursor = ln_store_read.read_new(self.path, 0).last_id
        self.ingest(listen(PLAY_2, "Velvet Orchard", "Low Tide", source="local_file"))
        rows = ln_store_read.read_new(self.path, cursor)
        self.assertEqual([s.name for s in rows.seeds], ["Velvet Orchard"])

    def test_a_missing_store_is_a_no_op(self) -> None:
        rows = ln_store_read.read_new(self.path.parent / "absent.db", 7)
        self.assertEqual(rows, ln_store_read.NewRows([], [], 7))

    def test_radio_gives_an_artist_but_no_cover(self) -> None:
        self.ingest(
            listen(PLAY_1, "Velvet Orchard", None, source="radio"),
        )
        rows = ln_store_read.read_new(self.path, 0)
        self.assertEqual(rows.covers, [])
        self.assertEqual(rows.seeds, [ArtistSeed("Velvet Orchard", frozenset())])

    def test_a_listen_without_a_catalog_id_asks_for_its_album_by_name(self) -> None:
        self.ingest(
            listen(PLAY_1, "Velvet Orchard", "Low Tide", source="radio"),
            listen(PLAY_2, "velvet  orchard", "Low Tide"),
            listen(PLAY_3, "Velvet Orchard", None, source="radio"),
        )
        rows = ln_store_read.read_new(self.path, 0)
        self.assertEqual(
            rows.covers,
            [
                CoverRequest(
                    ln_names.album_cover_key("Velvet Orchard", "Low Tide"),
                    "Velvet Orchard",
                    "Low Tide",
                    None,
                )
            ],
        )

    def test_radio_and_omitted_source_preserve_artwork_url(self) -> None:
        radio_art = "https://i.scdn.co/image/ab67616d0000b2730123456789abcdef"
        omitted_art = "https://lh3.googleusercontent.com/abc123=w544-h544-l90-rj"
        self.ingest(
            listen(
                PLAY_1,
                "Velvet Orchard",
                "Low Tide",
                source="radio",
                artwork_url=radio_art,
            ),
            listen(
                PLAY_2,
                "Copper Bells",
                "Harbor",
                source=None,
                artwork_url=omitted_art,
            ),
            listen(
                PLAY_3,
                "Ghost Choir",
                "Lanterns",
                source="radio",
                artwork_url="https://untrusted.example/art.jpg",
            ),
            listen(
                PLAY_4,
                "Marigold Static",
                "Night Transit",
                source="local_file",
                artwork_url=radio_art,
            ),
        )
        rows = ln_store_read.read_new(self.path, 0)
        self.assertEqual(
            rows.covers,
            [
                CoverRequest(
                    ln_names.album_cover_key("Velvet Orchard", "Low Tide"),
                    "Velvet Orchard",
                    "Low Tide",
                    None,
                    None,
                    radio_art,
                ),
                CoverRequest(
                    ln_names.album_cover_key("Copper Bells", "Harbor"),
                    "Copper Bells",
                    "Harbor",
                    None,
                    None,
                    omitted_art,
                ),
                CoverRequest(
                    ln_names.album_cover_key("Ghost Choir", "Lanterns"),
                    "Ghost Choir",
                    "Lanterns",
                    None,
                    None,
                    None,
                ),
                CoverRequest(
                    ln_names.album_cover_key("Marigold Static", "Night Transit"),
                    "Marigold Static",
                    "Night Transit",
                    None,
                    None,
                    None,
                ),
            ],
        )

    def test_one_seed_per_artist_key_and_one_cover_per_catalog_key(self) -> None:
        self.ingest(
            listen(
                PLAY_1,
                "Marigold Static",
                "A",
                source="catalog",
                catalog_id="1700000001",
            ),
            listen(
                PLAY_2,
                "marigold  static",
                "B",
                source="catalog",
                catalog_id="1700000001",
            ),
            listen(
                PLAY_3, "Velvet Orchard", "C", source="catalog", catalog_id="1700000002"
            ),
        )
        rows = ln_store_read.read_new(self.path, 0)
        self.assertEqual(
            [s.albums for s in rows.seeds], [frozenset({"A", "B"}), frozenset({"C"})]
        )
        self.assertEqual(len(rows.covers), 2)

    def test_a_batch_is_capped(self) -> None:
        listens = [
            listen(
                f"{n:08x}-4e5f-4a6b-8c7d-9e0f1a2b3c4d",
                f"Band {n}",
                None,
                source="local_file",
            )
            for n in range(3)
        ]
        self.ingest(*listens)
        original = ln_store_read.BATCH
        self.addCleanup(setattr, ln_store_read, "BATCH", original)
        setattr(ln_store_read, "BATCH", 2)
        rows = ln_store_read.read_new(self.path, 0)
        self.assertEqual(rows.count, 2)
        rest = ln_store_read.read_new(self.path, rows.last_id)
        self.assertEqual(rest.count, 1)


class OpenReadonlyTest(StoreCase):
    """The store's one read-only opener, which every linernotes read shares."""

    def test_the_opener_is_the_store_s_not_a_copy(self) -> None:
        self.assertIs(ln_store_read.open_readonly, store_db.open_readonly)

    def test_the_store_reads_wait_their_own_timeout_unless_given_one(self) -> None:
        self.assertEqual(ln_store_read.STORE_TIMEOUT_S, 5.0)
        real = ln_store_read.open_readonly
        with mock.patch.object(ln_store_read, "open_readonly", side_effect=real) as one:
            ln_store_read.read_new(self.path, 0)
            ln_store_read.read_new(self.path, 0, timeout=0.5)
            ln_store_read.albums_for(self.path, {"x"})
            ln_store_read.albums_for(self.path, {"x"}, timeout=0.5)
        waits = [call.kwargs["timeout"] for call in one.call_args_list]
        self.assertEqual(waits, [ln_store_read.STORE_TIMEOUT_S, 0.5] * 2)


class MalformedStoredBodyTest(StoreCase):
    def assert_artist_only(self, body: bytes, index: int) -> None:
        self.raw_row(PLAY_4, body, index)
        rows = ln_store_read.read_new(self.path, 0)
        self.assertEqual([s.name for s in rows.seeds], ["Ghost Choir"])
        self.assertEqual(rows.covers, [])

    def test_a_body_that_is_not_json(self) -> None:
        self.assert_artist_only(b"\xff not json", 0)

    def test_a_body_without_a_payload(self) -> None:
        self.assert_artist_only(b"{}", 0)

    def test_a_payload_index_past_the_end(self) -> None:
        body = json.dumps({"payload": [listen(PLAY_1, "x", "y")]}).encode()
        self.assert_artist_only(body, 5)

    def test_a_catalog_id_that_is_not_digits_falls_back_to_album_key(self) -> None:
        entry = listen(PLAY_1, "x", "y", source="catalog", catalog_id="12/../3")
        self.raw_row(PLAY_4, json.dumps({"payload": [entry]}).encode(), 0)
        rows = ln_store_read.read_new(self.path, 0)
        self.assertEqual(
            rows.covers,
            [
                CoverRequest(
                    ln_names.album_cover_key("Ghost Choir", "Odd Album"),
                    "Ghost Choir",
                    "Odd Album",
                    None,
                )
            ],
        )

    def test_non_apple_providers_with_and_without_artwork_url(self) -> None:
        art = "https://i.scdn.co/image/ab67616d0000b2730123456789abcdef"
        self.ingest(
            listen(
                PLAY_1,
                "Marigold Static",
                "Night Transit",
                source="catalog",
                catalog_id="spTrack1",
                catalog_provider="spotify",
                artwork_url=art,
            ),
            listen(
                PLAY_2,
                "Velvet Orchard",
                "Low Tide",
                source="catalog",
                catalog_id="spTrack2",
                catalog_provider="spotify",
            ),
            listen(
                PLAY_3,
                "Ghost Choir",
                None,
                source="catalog",
                catalog_id="ytTrack3",
                catalog_provider="youtube_music",
            ),
            listen(
                PLAY_4,
                "Copper Bells",
                "Harbor",
                source="catalog",
                catalog_id="ytTrack4",
                catalog_provider="youtube_music",
                artwork_url="https://untrusted.example/art.jpg",
            ),
        )
        rows = ln_store_read.read_new(self.path, 0)
        self.assertEqual(
            rows.covers,
            [
                CoverRequest(
                    ln_names.catalog_cover_key("spTrack1", "spotify"),
                    "Marigold Static",
                    "Night Transit",
                    "spTrack1",
                    "spotify",
                    art,
                ),
                CoverRequest(
                    ln_names.album_cover_key("Velvet Orchard", "Low Tide"),
                    "Velvet Orchard",
                    "Low Tide",
                    None,
                    "spotify",
                    None,
                ),
                CoverRequest(
                    ln_names.album_cover_key("Copper Bells", "Harbor"),
                    "Copper Bells",
                    "Harbor",
                    None,
                    "youtube_music",
                    None,
                ),
            ],
        )

    def test_a_catalog_id_that_is_not_text(self) -> None:
        entry = listen(PLAY_1, "x", "y", source="catalog")
        info = entry["track_metadata"]
        assert isinstance(info, dict)
        info["additional_info"]["ls_catalog_id"] = 1700000001
        self.assert_artist_only(json.dumps({"payload": [entry]}).encode(), 0)

    def test_a_row_whose_submission_is_gone(self) -> None:
        self.raw_row(PLAY_4, b"{}", 0)
        self.conn.execute("PRAGMA foreign_keys=OFF")
        self.conn.execute("DELETE FROM submissions")
        rows = ln_store_read.read_new(self.path, 0)
        self.assertEqual([s.name for s in rows.seeds], ["Ghost Choir"])
        self.assertEqual(rows.covers, [])

    def test_an_entry_that_is_not_an_object(self) -> None:
        self.assert_artist_only(json.dumps({"payload": [3]}).encode(), 0)

    def test_a_missing_metadata_object(self) -> None:
        self.assert_artist_only(json.dumps({"payload": [{}]}).encode(), 0)


class AlbumsForTest(StoreCase):
    def test_the_release_names_heard_for_each_wanted_artist_key(self) -> None:
        self.ingest(
            listen(PLAY_1, "Marigold Static", "Night Transit", source="local_file"),
            listen(PLAY_2, "MARIGOLD STATIC!", "Quiet Harbor", source="local_file"),
            listen(PLAY_3, "Marigold Static", None, source="local_file"),
            listen(PLAY_4, "Velvet Orchard", "Low Tide", source="local_file"),
        )
        found = ln_store_read.albums_for(self.path, {"marigold static", "nobody"})
        self.assertEqual(
            found, {"marigold static": frozenset({"Night Transit", "Quiet Harbor"})}
        )

    def test_a_store_of_another_schema_is_refused_by_both_reads(self) -> None:
        self.ingest(listen(PLAY_1, "Marigold Static", "Night Transit"))
        for version in (store_db.SCHEMA_VERSION + 1, 0):
            self.conn.execute(f"PRAGMA user_version = {version}")
            self.conn.commit()
            with self.subTest(version=version):
                with self.assertRaisesRegex(
                    store_db.StoreError, f"store schema {version}"
                ):
                    ln_store_read.read_new(self.path, 0)
                with self.assertRaises(store_db.StoreError):
                    ln_store_read.albums_for(self.path, {"marigold static"})

    def test_a_missing_store_or_no_keys_is_empty(self) -> None:
        self.assertEqual(
            ln_store_read.albums_for(self.path.parent / "absent.db", {"x"}), {}
        )
        self.assertEqual(ln_store_read.albums_for(self.path, set()), {})


class ContractTest(unittest.TestCase):
    def test_the_catalog_source_is_one_the_contract_names(self) -> None:
        schema = json.loads(
            (contract.SCHEMA_DIR / "common.schema.json").read_text(encoding="utf-8")
        )
        sources = schema["$defs"]["listensmith_track"]["properties"]["ls_source"][
            "enum"
        ]
        self.assertIn(ln_store_read.CATALOG_SOURCE, sources)


if __name__ == "__main__":  # pragma: no cover - direct entry point
    unittest.main()
