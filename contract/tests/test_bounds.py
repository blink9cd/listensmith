"""Grouped suite: the contract's upper limits, at and past each one.

Every integer and number a record carries has a ceiling in the contract, so any client
is refused at the contract rather than only by the store's own 64-bit guard. Each check
builds on an invented sample, sets one field at its ceiling (valid) and just past it (one
finding, at that field's own path).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import contract  # noqa: E402 - import follows the sys.path bootstrap above
from _fixtures import INFO, REGISTRY, VALID, sample  # noqa: E402 - beside this module, via the loader's top_level_dir


# The latest second a four-digit year reaches: 9999-12-31T23:59:59Z.
LAST_UNIX_SECOND = 253402300799

# The earliest listened_at the ListenBrainz pin allows, which that ceiling leaves in place.
FIRST_LISTENED_AT = 1033430400

# The track duration's 24-day ceiling, in seconds and milliseconds.
DURATION_CEILING_S = 2073600
DURATION_CEILING_MS = 2073600000

# The largest signed 32-bit integer, music_count's ceiling.
INT32_MAX = 2147483647

# The disc and piece ceiling, and the playback-rate one.
THREE_DIGIT_MAX = 999
RATE_MAX = 16

# How far past a `number` field's ceiling the refused value sits.
FRACTION = 0.5

# Each listen-record field under additional_info and its ceiling, as integers.
LISTEN_INTEGER_CEILINGS: dict[str, int] = {
    "duration_played": DURATION_CEILING_S,
    "ls_disc_number": THREE_DIGIT_MAX,
    "ls_piece": THREE_DIGIT_MAX,
}

# Each now-playing field under additional_info and its ceiling, as numbers.
NOW_PLAYING_NUMBER_CEILINGS: dict[str, float] = {
    "ls_measured_at": LAST_UNIX_SECOND,
    "ls_position_seconds": DURATION_CEILING_S,
    "ls_rate": RATE_MAX,
}


def listen_with(key: str, value: object) -> dict[str, object]:
    """The plain local-file listen with additional_info's `key` set to `value`."""
    record = sample(VALID, "single-local-file.json")
    info = record["payload"][0]["track_metadata"]["additional_info"]  # type: ignore[index]
    if key == "duration_played_ms":
        # The two seconds-heard keys are mutually exclusive, so swap rather than add.
        del info["duration_played"]
    info[key] = value
    return record


def now_playing_with(key: str, value: object) -> dict[str, object]:
    """The local-file now-playing record with additional_info's `key` set to `value`."""
    record = sample(VALID, "playing-now-local-file.json")
    info = record["payload"][0]["track_metadata"]["additional_info"]  # type: ignore[index]
    info[key] = value
    return record


def listened_at_of(value: int) -> dict[str, object]:
    """The plain local-file listen with its listened_at set to `value`."""
    record = sample(VALID, "single-local-file.json")
    record["payload"][0]["listened_at"] = value  # type: ignore[index]
    return record


def baseline_with(key: str, value: object) -> dict[str, object]:
    """The two-track baseline with its first track's `key` set to `value`."""
    document = sample(VALID, "baseline-two-tracks.json")
    document["tracks"][0][key] = value  # type: ignore[index]
    return document


def finding_paths(record: dict[str, object]) -> list[str]:
    """The path of every finding a listen or now-playing record produces."""
    return [f.path for f in contract.validate_record(record, REGISTRY)]


def baseline_paths(document: dict[str, object]) -> list[str]:
    """The path of every finding a baseline produces."""
    return [f.path for f in contract.validate_baseline(document, REGISTRY)]


#: The JSON Schema types that must carry a ceiling.
NUMERIC_TYPES = frozenset({"integer", "number"})

#: Either keyword counts as a ceiling.
CEILINGS = ("maximum", "exclusiveMaximum")


def unbounded_numbers(node: object, pointer: str) -> list[str]:
    """The pointer of every integer or number node under `node` that sets no ceiling."""
    if isinstance(node, list):
        return [
            found
            for index, child in enumerate(node)
            for found in unbounded_numbers(child, f"{pointer}/{index}")
        ]
    if not isinstance(node, dict):
        return []
    found = []
    if node.get("type") in NUMERIC_TYPES and not any(key in node for key in CEILINGS):
        found.append(pointer)
    for key, child in node.items():
        found += unbounded_numbers(child, f"{pointer}/{key}")
    return found


def schema(name: str) -> dict[str, object]:
    """One registered schema's contents."""
    contents = REGISTRY.contents(contract.BASE_URI + name)
    assert isinstance(contents, dict)
    return contents


class EveryNumberHasACeilingTests(unittest.TestCase):
    """The invariant as a test: no integer or number in any schema lacks a ceiling."""

    def test_every_schema_bounds_every_integer_and_number(self) -> None:
        paths = sorted(contract.SCHEMA_DIR.glob("*.schema.json"))
        self.assertTrue(paths)
        unbounded = [
            f"{path.name}#{found}"
            for path in paths
            for found in unbounded_numbers(contract.read_json(path), "")
        ]
        self.assertEqual(unbounded, [])

    def test_the_walk_finds_an_unbounded_node_in_a_list_and_a_dict(self) -> None:
        tree = {"a": [{"type": "number"}, {"type": "integer", "maximum": 1}], "b": 3}
        self.assertEqual(unbounded_numbers(tree, ""), ["/a/0"])

    def test_an_exclusive_maximum_counts_as_a_ceiling(self) -> None:
        node = {"type": "number", "exclusiveMaximum": 1}
        self.assertEqual(unbounded_numbers(node, ""), [])


class ListenCeilingTests(unittest.TestCase):
    """A listen record's integers stop at their ceilings."""

    def test_additional_info_integers_are_accepted_at_the_ceiling(self) -> None:
        for key, ceiling in LISTEN_INTEGER_CEILINGS.items():
            with self.subTest(key=key):
                self.assertEqual(finding_paths(listen_with(key, ceiling)), [])

    def test_additional_info_integers_are_refused_one_past_it(self) -> None:
        for key, ceiling in LISTEN_INTEGER_CEILINGS.items():
            with self.subTest(key=key):
                record = listen_with(key, ceiling + 1)
                self.assertEqual(finding_paths(record), [f"{INFO}/{key}"])

    def test_duration_played_ms_stops_at_24_days(self) -> None:
        key = "duration_played_ms"
        self.assertEqual(finding_paths(listen_with(key, DURATION_CEILING_MS)), [])
        record = listen_with(key, DURATION_CEILING_MS + 1)
        self.assertEqual(finding_paths(record), [f"{INFO}/{key}"])

    def test_listened_at_is_accepted_at_the_last_second(self) -> None:
        self.assertEqual(finding_paths(listened_at_of(LAST_UNIX_SECOND)), [])

    def test_listened_at_is_refused_one_second_later(self) -> None:
        record = listened_at_of(LAST_UNIX_SECOND + 1)
        self.assertEqual(finding_paths(record), ["payload/0/listened_at"])

    def test_listened_at_keeps_its_minimum(self) -> None:
        listened_at = schema("common.schema.json")["$defs"]["listened_at"]  # type: ignore[index]
        self.assertEqual(listened_at["minimum"], FIRST_LISTENED_AT)
        self.assertEqual(finding_paths(listened_at_of(FIRST_LISTENED_AT)), [])
        record = listened_at_of(FIRST_LISTENED_AT - 1)
        self.assertEqual(finding_paths(record), ["payload/0/listened_at"])


class NowPlayingCeilingTests(unittest.TestCase):
    """A now-playing record's numbers stop at their ceilings."""

    def test_numbers_are_accepted_at_the_ceiling(self) -> None:
        for key, ceiling in NOW_PLAYING_NUMBER_CEILINGS.items():
            with self.subTest(key=key):
                self.assertEqual(finding_paths(now_playing_with(key, ceiling)), [])

    def test_numbers_are_refused_a_fraction_past_it(self) -> None:
        for key, ceiling in NOW_PLAYING_NUMBER_CEILINGS.items():
            with self.subTest(key=key):
                record = now_playing_with(key, ceiling + FRACTION)
                self.assertEqual(finding_paths(record), [f"{INFO}/{key}"])


class BaselineCeilingTests(unittest.TestCase):
    """A baseline's play count and times stop at their ceilings."""

    def test_play_count_is_music_count(self) -> None:
        track = schema("baseline.schema.json")["$defs"]["track"]  # type: ignore[index]
        self.assertEqual(
            track["properties"]["play_count"],
            {"$ref": "common.schema.json#/$defs/music_count"},
        )

    def test_play_count_is_accepted_at_int32_max(self) -> None:
        self.assertEqual(baseline_paths(baseline_with("play_count", INT32_MAX)), [])

    def test_play_count_is_refused_one_past_it(self) -> None:
        document = baseline_with("play_count", INT32_MAX + 1)
        self.assertEqual(baseline_paths(document), ["tracks/0/play_count"])

    def test_last_played_at_is_refused_past_the_last_second(self) -> None:
        document = baseline_with("last_played_at", LAST_UNIX_SECOND + 1)
        self.assertEqual(baseline_paths(document), ["tracks/0/last_played_at"])
