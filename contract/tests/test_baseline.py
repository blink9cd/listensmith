"""Grouped suite: the play-count baseline and its validator."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import contract  # noqa: E402 - import follows the sys.path bootstrap above
from _fixtures import BASELINE, REGISTRY, VALID, sample  # noqa: E402 - beside this module, via the loader's top_level_dir


class Baseline(unittest.TestCase):
    """A play-count baseline has its own schema and validator."""

    def test_the_valid_sample_passes(self) -> None:
        self.assertEqual(
            contract.validate_baseline(contract.read_json(BASELINE), REGISTRY), []
        )

    def test_the_default_registry_is_loaded_when_none_is_given(self) -> None:
        self.assertEqual(contract.validate_baseline(contract.read_json(BASELINE)), [])

    def test_a_listen_record_fails_at_baseline_type(self) -> None:
        record = sample(VALID, "single-local-file.json")
        # A missing key is reported at its parent, here the document itself.
        findings = contract.validate_baseline(record, REGISTRY)
        self.assertIn(
            contract.Finding("", "'baseline_type' is a required property"), findings
        )

    def test_a_play_id_is_refused(self) -> None:
        document = sample(VALID, "baseline-two-tracks.json")
        track = document["tracks"][0]  # type: ignore[index]
        track["ls_play_id"] = "3f2b8c1e-9a4d-4e7b-8c21-5d6e7f809a1b"
        paths = [f.path for f in contract.validate_baseline(document, REGISTRY)]
        self.assertEqual(paths, ["tracks/0"])

    def test_a_non_object_is_one_finding(self) -> None:
        self.assertEqual(
            contract.validate_baseline([], REGISTRY),
            [contract.Finding("", "a baseline must be a JSON object")],
        )

    def test_the_baseline_schema_is_registered(self) -> None:
        contents = REGISTRY.contents(contract.BASE_URI + contract.BASELINE_SCHEMA)
        assert isinstance(contents, dict)
        self.assertEqual(contents["required"][-1], "tracks")  # type: ignore[index]

    def test_every_track_key_takes_its_rule_from_common(self) -> None:
        # A key's bounds live once, in common.schema.json; an inline copy drifts from it.
        schema = contract.load_schema(contract.SCHEMA_DIR / contract.BASELINE_SCHEMA)
        rules = schema["$defs"]["track"]["properties"]  # type: ignore[index]
        inline = [
            key
            for key, rule in rules.items()
            if not rule.get("$ref", "").startswith("common.schema.json#/")
        ]
        self.assertEqual(inline, [])
