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
