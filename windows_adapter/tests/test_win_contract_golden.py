"""Contract-golden validation suite for Windows SMTC adapter JSON records.

Discovers any committed C#-built golden JSON fixtures under ``tests/golden/`` and
validates them against the listensmith ``contract`` module (zero findings). Also tests
the discovery and validation helpers directly on inline fixtures so coverage and
contract checks stay green both before and after golden fixtures are committed.

Entry point assumptions: loaded via ``test_windows_adapter.py`` or ``unittest``.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import cast

_TESTS_DIR = Path(__file__).resolve().parent
_GOLDEN_DIR = _TESTS_DIR / "golden"
_LISTENSMITH_DIR = _TESTS_DIR.parents[1]
_CONTRACT_DIR = _LISTENSMITH_DIR / "contract"
if str(_CONTRACT_DIR) not in sys.path:
    sys.path.insert(0, str(_CONTRACT_DIR))

import contract  # noqa: E402 - sibling listensmith contract module


def discover_golden_files(golden_dir: Path) -> list[Path]:
    """Return sorted ``*.json`` paths in ``golden_dir``, or ``[]`` when absent."""
    if not golden_dir.is_dir():
        return []
    return sorted(golden_dir.glob("*.json"))


def validate_golden_file(path: Path, registry: contract.Registry) -> dict[str, object]:
    """Load one golden JSON record and assert it passes the listensmith contract."""
    raw: object = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise AssertionError(f"{path.name} must decode to a JSON object")
    record = cast(dict[str, object], raw)
    findings = contract.validate_record(record, registry)
    if findings:
        raise AssertionError(f"{path.name} failed contract validation: {findings}")
    return record


def validate_golden_dir(golden_dir: Path, registry: contract.Registry) -> list[Path]:
    """Validate every ``*.json`` file under ``golden_dir`` and return their paths."""
    paths = discover_golden_files(golden_dir)
    for path in paths:
        validate_golden_file(path, registry)
    return paths


def assert_optional_golden_dir(
    golden_dir: Path, registry: contract.Registry
) -> list[Path]:
    """Validate ``golden_dir`` and fail if it exists but contains no JSON fixtures."""
    validated = validate_golden_dir(golden_dir, registry)
    if golden_dir.is_dir() and not validated:
        raise AssertionError(f"{golden_dir} exists but contains no golden JSON files")
    return validated


def _sample_single_record(*, with_device: bool) -> dict[str, object]:
    """Build a valid ``listensmith-windows`` single listen payload."""
    info: dict[str, object] = {
        "media_player": "Spotify",
        "submission_client": "listensmith-windows",
        "submission_client_version": "0.1.0",
        "duration": 215,
        "duration_played": 180,
        "ls_media_type": "music",
        "ls_play_id": "00000000-0000-4000-8000-000000000001",
        "ls_piece": 1,
    }
    if with_device:
        info["ls_device"] = "Desk PC"
        info["ls_device_type"] = "desktop"
    return {
        "listen_type": "single",
        "payload": [
            {
                "listened_at": 1700000000,
                "track_metadata": {
                    "artist_name": "Velvet Marsh",
                    "track_name": "Paper Comet",
                    "release_name": "Tin Harbor",
                    "additional_info": info,
                },
            }
        ],
    }


def _sample_playing_now_record() -> dict[str, object]:
    """Build a valid ``listensmith-windows`` playing_now payload."""
    return {
        "listen_type": "playing_now",
        "payload": [
            {
                "track_metadata": {
                    "artist_name": "Northbound Trio",
                    "track_name": "Glass Harbor",
                    "release_name": "Harbor Lights",
                    "additional_info": {
                        "media_player": "MusicBee",
                        "submission_client": "listensmith-windows",
                        "submission_client_version": "0.1.0",
                        "duration": 240,
                        "ls_media_type": "music",
                        "ls_state": "playing",
                        "ls_position_seconds": 42,
                        "ls_measured_at": 1700000042,
                    },
                }
            }
        ],
    }


class GoldenContractValidationTest(unittest.TestCase):
    """Validate inline and committed golden records against the listensmith contract."""

    def test_discover_golden_files_handles_missing_and_populated_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            missing = root / "absent"
            self.assertEqual(discover_golden_files(missing), [])

            present = root / "present"
            present.mkdir()
            (present / "b.json").write_text("{}\n", encoding="utf-8", newline="\n")
            (present / "a.json").write_text("{}\n", encoding="utf-8", newline="\n")
            (present / "ignore.txt").write_text("x\n", encoding="utf-8", newline="\n")
            self.assertEqual(
                [p.name for p in discover_golden_files(present)],
                ["a.json", "b.json"],
            )

    def test_validate_golden_dir_passes_valid_single_and_playing_now(self) -> None:
        registry = contract.load_registry()
        with tempfile.TemporaryDirectory() as tmp:
            golden_dir = Path(tmp)
            fixtures = {
                "track.single.json": _sample_single_record(with_device=False),
                "track_device.single.json": _sample_single_record(with_device=True),
                "track.playing_now.json": _sample_playing_now_record(),
            }
            for name, payload in fixtures.items():
                (golden_dir / name).write_text(
                    f"{json.dumps(payload, indent=2)}\n",
                    encoding="utf-8",
                    newline="\n",
                )
            validated = validate_golden_dir(golden_dir, registry)
            self.assertEqual(len(validated), 3)

    def test_validate_golden_file_rejects_non_object_and_invalid_schema(self) -> None:
        registry = contract.load_registry()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            non_obj = root / "array.json"
            non_obj.write_text("[1, 2]\n", encoding="utf-8", newline="\n")
            with self.assertRaises(AssertionError):
                validate_golden_file(non_obj, registry)

            bad_record = root / "bad.json"
            bad_record.write_text(
                '{"listen_type": "single", "payload": []}\n',
                encoding="utf-8",
                newline="\n",
            )
            with self.assertRaises(AssertionError):
                validate_golden_file(bad_record, registry)

    def test_assert_optional_golden_dir_covers_missing_empty_and_populated(
        self,
    ) -> None:
        registry = contract.load_registry()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            missing = root / "absent"
            self.assertEqual(assert_optional_golden_dir(missing, registry), [])

            empty = root / "empty"
            empty.mkdir()
            with self.assertRaises(AssertionError):
                assert_optional_golden_dir(empty, registry)

            populated = root / "populated"
            populated.mkdir()
            (populated / "track.single.json").write_text(
                f"{json.dumps(_sample_single_record(with_device=False), indent=2)}\n",
                encoding="utf-8",
                newline="\n",
            )
            self.assertEqual(len(assert_optional_golden_dir(populated, registry)), 1)

    def test_committed_golden_files_pass_contract(self) -> None:
        registry = contract.load_registry()
        assert_optional_golden_dir(_GOLDEN_DIR, registry)


if __name__ == "__main__":  # pragma: no cover - direct test entry point
    unittest.main()
