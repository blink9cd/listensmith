"""Grouped suite: the 22 Music.app fields tagged F1 to F4, at and past each bound.

One table drives every check, so a field added to the schema without a row here, or a row
whose bound drifts from the schema, fails here rather than at the scrobbler. The schema's
Music.app fields are found by the `(tag F<n>)` marker their descriptions carry, and
contract.md's own table of them is pinned to the schema the same way.
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import contract  # noqa: E402 - import follows the sys.path bootstrap above
from _fixtures import REGISTRY, VALID, sample  # noqa: E402 - beside this module, via the loader's top_level_dir


# The latest second a four-digit year reaches: 9999-12-31T23:59:59Z.
LAST_UNIX_SECOND = 253402300799

# The largest signed 32-bit integer, the ceiling of Music.app's own counts.
INT32_MAX = 2147483647

# Each integer field and its inclusive (minimum, maximum).
INTEGER_FIELDS: dict[str, tuple[int, int]] = {
    "ls_track_count": (1, 9999),
    "ls_disc_count": (1, 999),
    "ls_bpm": (1, 999),
    "ls_movement_number": (1, 999),
    "ls_movement_count": (1, 999),
    "ls_music_rating": (0, 100),
    "ls_bit_rate": (1, 100000),
    "ls_sample_rate": (1, 1000000),
    "ls_music_date_added": (0, LAST_UNIX_SECOND),
    "ls_music_played_count": (0, INT32_MAX),
    "ls_music_skipped_count": (0, INT32_MAX),
    "ls_music_played_date": (0, LAST_UNIX_SECOND),
}

TEXT_FIELDS = ("ls_composer", "ls_grouping", "ls_work", "ls_movement", "ls_kind")

BOOLEAN_FIELDS = (
    "ls_compilation",
    "ls_music_favorited",
    "ls_music_disliked",
    "ls_music_album_favorited",
    "ls_music_album_disliked",
)

FIELD_COUNT = 22

# What marks a property as one of these fields: the F tag its description carries.
F_TAG_MARK = "(tag F"

# contract.md carries the one hand-written list of these keys; this suite pins it.
CONTRACT_DOC = contract.CONTRACT_DIR / "contract.md"

# One row of contract.md's Music.app table: tag, key, and the type-and-bounds cell.
DOC_ROW = re.compile(r"\| F[1-4] \| `(ls_\w+)` \| (.+) \|")

# The "A to B" bounds an integer row states.
DOC_BOUNDS = re.compile(r"(\d+) to (\d+)")


def schema_f_fields() -> dict[str, dict[str, object]]:
    """Every Music.app track property, keyed by name, with any local $ref resolved."""
    common = REGISTRY.contents(contract.BASE_URI + "common.schema.json")
    assert isinstance(common, dict)
    properties = common["$defs"]["listensmith_track"]["properties"]
    fields = {}
    for key, prop in properties.items():
        if F_TAG_MARK in prop.get("description", ""):
            ref = prop.get("$ref", "#/$defs/").removeprefix("#/$defs/")
            fields[key] = {**common["$defs"].get(ref, {}), **prop}
    return fields


def schema_type_word(prop: dict[str, object]) -> str:
    """The word contract.md uses for a property's type: text for a string."""
    return "text" if prop["type"] == "string" else str(prop["type"])


def schema_bounds(prop: dict[str, object]) -> tuple[object, object] | None:
    """An integer property's (minimum, maximum); None for any other type."""
    if prop["type"] != "integer":
        return None
    return prop["minimum"], prop["maximum"]


def stated_bounds(cell: str) -> tuple[int, int] | None:
    """The "A to B" bounds a contract.md cell states, or None when it states none."""
    found = DOC_BOUNDS.search(cell)
    if found is None:
        return None
    return int(found[1]), int(found[2])


def doc_rows(text: str) -> dict[str, str]:
    """contract.md's Music.app table, as key -> its type-and-bounds cell."""
    return {m[1]: m[2] for m in map(DOC_ROW.fullmatch, text.splitlines()) if m}


def findings_with(key: str, value: object) -> list[contract.Finding]:
    """Validate the plain local-file sample with `key` set to `value`."""
    record = sample(VALID, "single-local-file.json")
    info = record["payload"][0]["track_metadata"]["additional_info"]  # type: ignore[index]
    info[key] = value
    return contract.validate_record(record, REGISTRY)


class MusicFieldTests(unittest.TestCase):
    """Every F1 to F4 field is accepted in range and refused out of it."""

    def assert_accepted(self, key: str, value: object) -> None:
        """`value` under `key` leaves the record valid."""
        with self.subTest(key=key, value=value):
            self.assertEqual(findings_with(key, value), [])

    def assert_refused(self, key: str, value: object) -> None:
        """`value` under `key` is a finding at that key's own path."""
        with self.subTest(key=key, value=value):
            paths = [f.path for f in findings_with(key, value)]
            path = f"payload/0/track_metadata/additional_info/{key}"
            self.assertEqual(paths, [path])

    def test_the_table_names_all_22_fields(self) -> None:
        keys = set(INTEGER_FIELDS) | set(TEXT_FIELDS) | set(BOOLEAN_FIELDS)
        self.assertEqual(len(keys), FIELD_COUNT)
        self.assertEqual(keys, set(schema_f_fields()))

    def test_contract_md_table_matches_the_schema(self) -> None:
        rows = doc_rows(CONTRACT_DOC.read_text(encoding="utf-8"))
        fields = schema_f_fields()
        self.assertEqual(set(rows), set(fields))
        for key, cell in rows.items():
            with self.subTest(key=key):
                prop = fields[key]
                self.assertEqual(
                    cell.split(maxsplit=1)[0].rstrip(","), schema_type_word(prop)
                )
                self.assertEqual(stated_bounds(cell), schema_bounds(prop))

    def test_integers_are_accepted_at_each_bound(self) -> None:
        for key, (low, high) in INTEGER_FIELDS.items():
            self.assert_accepted(key, low)
            self.assert_accepted(key, high)

    def test_integers_are_refused_one_past_each_bound(self) -> None:
        for key, (low, high) in INTEGER_FIELDS.items():
            self.assert_refused(key, low - 1)
            self.assert_refused(key, high + 1)

    def test_integers_refuse_a_string(self) -> None:
        for key, (low, _) in INTEGER_FIELDS.items():
            self.assert_refused(key, str(low))

    def test_text_is_accepted_from_one_character(self) -> None:
        for key in TEXT_FIELDS:
            self.assert_accepted(key, "x")

    def test_text_refuses_empty_and_a_number(self) -> None:
        for key in TEXT_FIELDS:
            self.assert_refused(key, "")
            self.assert_refused(key, 1)

    def test_booleans_accept_true_and_false(self) -> None:
        for key in BOOLEAN_FIELDS:
            self.assert_accepted(key, True)
            self.assert_accepted(key, False)

    def test_booleans_refuse_0_1_and_a_string(self) -> None:
        for key in BOOLEAN_FIELDS:
            self.assert_refused(key, 0)
            self.assert_refused(key, 1)
            self.assert_refused(key, "true")

    def test_playing_now_carries_the_fields_too(self) -> None:
        record = sample(VALID, "playing-now-local-file.json")
        info = record["payload"][0]["track_metadata"]["additional_info"]  # type: ignore[index]
        info["ls_music_played_count"] = 4
        info["ls_compilation"] = False
        self.assertEqual(contract.validate_record(record, REGISTRY), [])
