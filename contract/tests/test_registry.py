"""Grouped suite: load_registry() reads every schema, checks it, and never fetches."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import contract  # noqa: E402 - import follows the sys.path bootstrap above
from jsonschema import Draft202012Validator  # noqa: E402 - position only; keep below the subject import
from referencing.exceptions import Unresolvable  # noqa: E402 - position only; keep below the subject import


COMMON_ID = contract.BASE_URI + "common.schema.json"


def write_schema(folder: Path, name: str, body: object) -> None:
    """Write one schema file for a malformed-registry test."""
    (folder / name).write_bytes(json.dumps(body).encode("utf-8"))


class RegistryTests(unittest.TestCase):
    """load_registry() reads every schema, checks it, and never fetches."""

    def test_common_schema_is_registered(self) -> None:
        registry = contract.load_registry()
        contents = registry.contents(COMMON_ID)
        assert isinstance(contents, dict)
        self.assertIsInstance(contents["$defs"], dict)

    def test_every_schema_passes_the_metaschema(self) -> None:
        for path in sorted(contract.SCHEMA_DIR.glob("*.schema.json")):
            with self.subTest(schema=path.name):
                Draft202012Validator.check_schema(contract.read_json(path))

    def test_ids_live_under_the_invalid_base(self) -> None:
        for path in sorted(contract.SCHEMA_DIR.glob("*.schema.json")):
            schema = contract.read_json(path)
            assert isinstance(schema, dict)
            self.assertEqual(schema["$id"], contract.BASE_URI + path.name)

    def test_a_remote_ref_is_never_fetched(self) -> None:
        registry = contract.load_registry()
        validator = Draft202012Validator(
            {"$ref": "https://example.invalid/remote.schema.json"}, registry=registry
        )
        with self.assertRaises(Unresolvable):
            list(validator.iter_errors({}))

    def test_a_ref_into_common_resolves(self) -> None:
        registry = contract.load_registry()
        validator = Draft202012Validator(
            {"$ref": COMMON_ID + "#/$defs/listened_at"}, registry=registry
        )
        self.assertTrue(validator.is_valid(1793000000))
        self.assertFalse(validator.is_valid(1000))

    def test_malformed_schemas_raise_contract_error(self) -> None:
        cases: dict[str, object] = {
            "not-json": None,
            "not-an-object": [],
            "no-id": {"type": "object"},
            "bad-keyword": {"$id": contract.BASE_URI + "x.schema.json", "type": 7},
        }
        for label, body in cases.items():
            with self.subTest(case=label), tempfile.TemporaryDirectory() as tmp:
                if body is None:
                    (Path(tmp) / "x.schema.json").write_bytes(b"{")
                else:
                    write_schema(Path(tmp), "x.schema.json", body)
                with self.assertRaises(contract.ContractError):
                    contract.load_registry(Path(tmp))

    def test_a_duplicate_id_raises_contract_error(self) -> None:
        body = {"$id": contract.BASE_URI + "same.schema.json"}
        with tempfile.TemporaryDirectory() as tmp:
            write_schema(Path(tmp), "a.schema.json", body)
            write_schema(Path(tmp), "b.schema.json", body)
            with self.assertRaises(contract.ContractError):
                contract.load_registry(Path(tmp))
