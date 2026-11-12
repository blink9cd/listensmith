"""Grouped suite: findings name the rule, never the record."""

from __future__ import annotations

import sys
import unittest
from collections.abc import Mapping
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import contract  # noqa: E402 - import follows the sys.path bootstrap above
from jsonschema import Draft202012Validator  # noqa: E402 - position only; keep below the subject import
from jsonschema.exceptions import ValidationError  # noqa: E402 - position only; keep below the subject import
from _fixtures import EXPECTED_INVALID, INVALID, REGISTRY, sample  # noqa: E402 - beside this module, via the loader's top_level_dir


def first_error(schema: Mapping[str, object], instance: object) -> ValidationError:
    """The first jsonschema error a stand-alone schema raises for an instance."""
    return next(Draft202012Validator(schema).iter_errors(instance))


class FindingText(unittest.TestCase):
    """Findings name the rule, never the record."""

    def test_any_of_names_the_choices_not_the_instance(self) -> None:
        findings = contract.validate_record(
            sample(INVALID, "missing-seconds-heard.json"), REGISTRY
        )
        messages = [f.message for f in findings]
        self.assertIn("needs one of: duration_played, duration_played_ms", messages)
        self.assertFalse(any("submission_client" in m for m in messages))

    def test_not_says_not_allowed(self) -> None:
        findings = contract.validate_record(
            sample(INVALID, "mbid-mapping-sent.json"), REGISTRY
        )
        self.assertEqual([f.message for f in findings], ["is not allowed"])

    def test_branch_failure_reports_one_finding(self) -> None:
        # One finding per invalid sample: EXPECTED_INVALID already maps each to one path.
        for name, (path, _) in EXPECTED_INVALID.items():
            with self.subTest(name=name):
                found = contract.validate_record(sample(INVALID, name), REGISTRY)
                self.assertEqual([f.path for f in found], [path])

    def test_a_too_long_payload_does_not_print_its_listens(self) -> None:
        findings = contract.validate_record(
            sample(INVALID, "single-with-two-listens.json"), REGISTRY
        )
        self.assertEqual([f.message for f in findings], ["the array is too long"])

    def test_a_mixed_any_of_matches_none_of_the_allowed_forms(self) -> None:
        schema = {"anyOf": [{"type": "string"}, {"required": ["a"]}]}
        error = first_error(schema, {"b": 1})
        self.assertEqual(
            contract.short_message(error),
            "matches none of the allowed forms",
        )

    def test_a_failed_one_of_matches_none_of_the_allowed_forms(self) -> None:
        error = first_error({"oneOf": [{"required": ["a"]}, {"type": "array"}]}, {})
        self.assertEqual(
            contract.short_message(error),
            "matches none of the allowed forms",
        )

    def test_a_container_instance_is_named_by_kind(self) -> None:
        error = first_error({"type": "array"}, {"secret": "value"})
        message = contract.short_message(error)
        self.assertEqual(message, "the object is not of type 'array'")

    def test_a_scalar_message_is_unchanged(self) -> None:
        error = first_error({"minimum": 0}, -1)
        self.assertEqual(
            contract.short_message(error),
            "-1 is less than the minimum of 0",
        )

    def test_a_root_unevaluated_finding_yields_to_any_other(self) -> None:
        pairs = [
            (contract.Finding("", "unevaluated"), "unevaluatedProperties"),
            (contract.Finding("a/b", "real"), "required"),
        ]
        self.assertEqual(
            contract.without_shadowed(pairs), [contract.Finding("a/b", "real")]
        )

    def test_a_sibling_finding_does_not_hide_an_unevaluated_one(self) -> None:
        # "a/bc" starts with "a/b" as text but is not below it.
        pairs = [
            (contract.Finding("a/b", "unevaluated"), "unevaluatedProperties"),
            (contract.Finding("a/bc", "real"), "required"),
        ]
        self.assertEqual(len(contract.without_shadowed(pairs)), 2)
