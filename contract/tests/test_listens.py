"""Grouped suite: listen rules the samples do not each carry."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import contract  # noqa: E402 - import follows the sys.path bootstrap above
from _fixtures import INVALID, REGISTRY, VALID, sample  # noqa: E402 - beside this module, via the loader's top_level_dir


class ListenTests(unittest.TestCase):
    """Rules the samples do not each carry."""

    def test_an_unprefixed_unknown_key_is_allowed(self) -> None:
        record = sample(VALID, "single-local-file.json")
        info = record["payload"][0]["track_metadata"]["additional_info"]  # type: ignore[index]
        info["jukebox_room"] = "kitchen"
        self.assertEqual(contract.validate_record(record, REGISTRY), [])

    def test_an_oversize_listen_is_reported(self) -> None:
        record = sample(VALID, "single-local-file.json")
        record["payload"][0]["track_metadata"]["track_name"] = "x" * 11000  # type: ignore[index]
        paths = [f.path for f in contract.validate_record(record, REGISTRY)]
        self.assertIn("payload/0", paths)

    def test_a_lone_surrogate_is_reported_not_raised(self) -> None:
        record = sample(VALID, "single-local-file.json")
        record["payload"][0]["track_metadata"]["track_name"] = "bad\ud800"  # type: ignore[index]
        findings = contract.validate_record(record, REGISTRY)
        self.assertTrue(
            any(
                f.path == "payload/0" and "not valid UTF-8" in f.message
                for f in findings
            )
        )

    def test_kind_of_reads_listen_type(self) -> None:
        self.assertEqual(
            contract.kind_of({"listen_type": "single"}), "listen.schema.json"
        )
        self.assertEqual(
            contract.kind_of({"listen_type": "import"}), "listen.schema.json"
        )
        self.assertIsNone(contract.kind_of({"listen_type": 3}))
        self.assertIsNone(contract.kind_of([]))

    def test_kind_of_ignores_an_unhashable_listen_type(self) -> None:
        # dict.get raises TypeError on a list key, so kind_of must not look one up.
        self.assertIsNone(contract.kind_of({"listen_type": []}))
        self.assertIsNone(contract.kind_of({"listen_type": {}}))

    def test_an_unhashable_listen_type_is_a_finding_not_a_raise(self) -> None:
        findings = contract.validate_record({"listen_type": []}, REGISTRY)
        self.assertEqual([f.path for f in findings], ["listen_type"])

    def test_kind_of_reads_playing_now(self) -> None:
        self.assertEqual(
            contract.kind_of({"listen_type": "playing_now"}), "now_playing.schema.json"
        )

    def test_the_default_registry_is_loaded_when_none_is_given(self) -> None:
        self.assertEqual(
            contract.validate_record(sample(VALID, "single-local-file.json")), []
        )

    def test_findings_are_sorted_and_stable(self) -> None:
        record = contract.read_json(INVALID / "missing-artist.json")
        first = contract.validate_record(record, REGISTRY)
        self.assertEqual(first, sorted(first, key=lambda f: (f.path, f.message)))

    def test_a_payload_that_is_not_a_list_gets_no_size_finding(self) -> None:
        findings = contract.validate_record(
            {"listen_type": "single", "payload": 5}, REGISTRY
        )
        self.assertTrue(findings)
        self.assertNotIn("payload/0", [f.path for f in findings])

    def test_catalog_source_without_provider_stays_valid(self) -> None:
        record = sample(VALID, "single-catalog-stream.json")
        info = record["payload"][0]["track_metadata"]["additional_info"]  # type: ignore[index]
        self.assertNotIn("ls_catalog_provider", info)
        self.assertEqual(contract.validate_record(record, REGISTRY), [])

    def test_catalog_provider_requires_ls_source_when_omitted(self) -> None:
        record = sample(VALID, "single-radio.json")
        info = record["payload"][0]["track_metadata"]["additional_info"]  # type: ignore[index]
        del info["ls_source"]
        info["ls_catalog_provider"] = "spotify"
        findings = contract.validate_record(record, REGISTRY)
        self.assertTrue(
            any(
                f.path == "payload/0/track_metadata/additional_info"
                and "'ls_source' is a required property" in f.message
                for f in findings
            ),
            findings,
        )

    def test_artwork_url_over_max_length_is_rejected(self) -> None:
        record = sample(VALID, "single-spotify-stream.json")
        info = record["payload"][0]["track_metadata"]["additional_info"]  # type: ignore[index]
        info["ls_artwork_url"] = "https://example.invalid/" + ("a" * 2025)
        findings = contract.validate_record(record, REGISTRY)
        self.assertEqual(
            [f.path for f in findings],
            ["payload/0/track_metadata/additional_info/ls_artwork_url"],
        )

    def test_artwork_url_with_whitespace_is_rejected(self) -> None:
        record = sample(VALID, "single-spotify-stream.json")
        info = record["payload"][0]["track_metadata"]["additional_info"]  # type: ignore[index]
        info["ls_artwork_url"] = "https://example.invalid/cover art.jpg"
        findings = contract.validate_record(record, REGISTRY)
        self.assertEqual(
            [f.path for f in findings],
            ["payload/0/track_metadata/additional_info/ls_artwork_url"],
        )

    def test_artwork_url_accepted_on_radio_and_omitted_source(self) -> None:
        radio = sample(VALID, "single-radio.json")
        radio_info = radio["payload"][0]["track_metadata"]["additional_info"]  # type: ignore[index]
        radio_info["ls_artwork_url"] = "https://example.invalid/radio-cover.jpg"
        self.assertEqual(contract.validate_record(radio, REGISTRY), [])

        omitted = sample(VALID, "single-radio.json")
        omitted_info = omitted["payload"][0]["track_metadata"]["additional_info"]  # type: ignore[index]
        del omitted_info["ls_source"]
        omitted_info["ls_artwork_url"] = "https://example.invalid/cover.jpg"
        self.assertEqual(contract.validate_record(omitted, REGISTRY), [])

    def test_foreign_minimal_listen_without_additional_info_passes(self) -> None:
        record = {
            "listen_type": "single",
            "payload": [
                {
                    "listened_at": 1793020000,
                    "track_metadata": {
                        "artist_name": "The Paper Lanterns",
                        "track_name": "Harbor Lights at Noon",
                    },
                }
            ],
        }
        self.assertEqual(contract.validate_record(record, REGISTRY), [])

    def test_native_listen_with_play_id_still_requires_client_and_duration(
        self,
    ) -> None:
        missing_duration = sample(VALID, "single-local-file.json")
        info = missing_duration["payload"][0]["track_metadata"]["additional_info"]  # type: ignore[index]
        del info["duration_played"]
        findings = contract.validate_record(missing_duration, REGISTRY)
        self.assertEqual(
            [f.path for f in findings],
            ["payload/0/track_metadata/additional_info"],
        )
        self.assertIn(
            "needs one of: duration_played, duration_played_ms",
            findings[0].message,
        )

        missing_version = sample(VALID, "single-local-file.json")
        v_info = missing_version["payload"][0]["track_metadata"]["additional_info"]  # type: ignore[index]
        del v_info["submission_client_version"]
        v_findings = contract.validate_record(missing_version, REGISTRY)
        self.assertEqual(
            [f.path for f in v_findings],
            ["payload/0/track_metadata/additional_info"],
        )
        self.assertIn(
            "'submission_client_version' is a required property",
            v_findings[0].message,
        )

    def test_foreign_listen_with_ls_piece_and_no_play_id_fails(self) -> None:
        record = {
            "listen_type": "single",
            "payload": [
                {
                    "listened_at": 1793020000,
                    "track_metadata": {
                        "artist_name": "The Paper Lanterns",
                        "track_name": "Harbor Lights at Noon",
                        "additional_info": {
                            "submission_client": "Navidrome",
                            "ls_piece": 1,
                        },
                    },
                }
            ],
        }
        findings = contract.validate_record(record, REGISTRY)
        self.assertEqual(
            [f.path for f in findings],
            ["payload/0/track_metadata/additional_info"],
        )
        self.assertIn(
            "'ls_play_id' is a dependency of 'ls_piece'",
            findings[0].message,
        )

    def test_foreign_listen_with_unknown_ls_key_fails(self) -> None:
        record = {
            "listen_type": "single",
            "payload": [
                {
                    "listened_at": 1793020000,
                    "track_metadata": {
                        "artist_name": "The Paper Lanterns",
                        "track_name": "Harbor Lights at Noon",
                        "additional_info": {
                            "submission_client": "Navidrome",
                            "ls_invented": "nope",
                        },
                    },
                }
            ],
        }
        findings = contract.validate_record(record, REGISTRY)
        self.assertEqual(
            [f.path for f in findings],
            ["payload/0/track_metadata/additional_info"],
        )
        self.assertIn("'ls_invented' was unexpected", findings[0].message)

    def test_playing_now_without_additional_info_still_fails(self) -> None:
        record = {
            "listen_type": "playing_now",
            "payload": [
                {
                    "track_metadata": {
                        "artist_name": "The Paper Lanterns",
                        "track_name": "Harbor Lights at Noon",
                    }
                }
            ],
        }
        findings = contract.validate_record(record, REGISTRY)
        self.assertEqual(
            [f.path for f in findings],
            ["payload/0/track_metadata"],
        )
        self.assertIn(
            "'additional_info' is a required property",
            findings[0].message,
        )

    def test_device_fields_valid_combinations_and_bounds(self) -> None:
        cases: list[dict[str, str]] = [
            {"ls_device": "a"},
            {"ls_device": "a" * 64},
            {"ls_device": "Studio Desktop"},
            {"ls_device_type": "desktop"},
            {"ls_device_type": "laptop"},
            {"ls_device_type": "phone"},
            {"ls_device_type": "tablet"},
            {"ls_device_type": "other"},
            {"ls_device": "Work Laptop", "ls_device_type": "laptop"},
        ]
        for extra in cases:
            with self.subTest(extra=extra):
                record = sample(VALID, "single-local-file.json")
                info = record["payload"][0]["track_metadata"]["additional_info"]  # type: ignore[index]
                info.update(extra)
                self.assertEqual(contract.validate_record(record, REGISTRY), [])

    def test_device_label_rejects_empty_whitespace_and_oversize(self) -> None:
        bad_labels = ["", "   ", " desk", "desk ", "a" * 65]
        for label in bad_labels:
            with self.subTest(label=label):
                record = sample(VALID, "single-local-file.json")
                info = record["payload"][0]["track_metadata"]["additional_info"]  # type: ignore[index]
                info["ls_device"] = label
                findings = contract.validate_record(record, REGISTRY)
                self.assertTrue(
                    any(
                        f.path == "payload/0/track_metadata/additional_info/ls_device"
                        for f in findings
                    ),
                    findings,
                )

    def test_device_type_rejects_unknown_value(self) -> None:
        record = sample(VALID, "single-local-file.json")
        info = record["payload"][0]["track_metadata"]["additional_info"]  # type: ignore[index]
        info["ls_device_type"] = "fridge"
        findings = contract.validate_record(record, REGISTRY)
        self.assertEqual(
            [f.path for f in findings],
            ["payload/0/track_metadata/additional_info/ls_device_type"],
        )

    def test_apple_podcasts_catalog_provider_validates(self) -> None:
        record = sample(VALID, "single-catalog-stream.json")
        info = record["payload"][0]["track_metadata"]["additional_info"]  # type: ignore[index]
        info.update(
            {
                "ls_media_type": "podcast",
                "ls_source": "catalog",
                "ls_catalog_provider": "apple_podcasts",
                "ls_catalog_id": "1000808332992",
                "ls_artwork_url": (
                    "https://is1-ssl.mzstatic.com/image/thumb/Podcasts211/v4/"
                    "00/00/00/example.jpg/1200x1200bb.jpg"
                ),
            }
        )
        self.assertEqual(contract.validate_record(record, REGISTRY), [])
