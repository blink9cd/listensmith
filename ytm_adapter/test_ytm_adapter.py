"""Contract validation tests for JSON records emitted by extension/src/records.js.

Validates sample `single` (with and without a YouTube video ID) and
`playing_now` payloads built by records.js against the ListenSmith contract
validator (`../contract/contract.py`).
"""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

import ytm_adapter

_HERE = Path(__file__).resolve().parent
_CONTRACT_DIR = _HERE.parent / "contract"
if str(_CONTRACT_DIR) not in sys.path:  # pragma: no branch - avoid duplicate path
    sys.path.append(str(_CONTRACT_DIR))
import contract  # noqa: E402 - import follows the sys.path setup above


class YtmAdapterContractTest(unittest.TestCase):
    """Every record emitted by records.js satisfies the listensmith contract."""

    def test_emitted_records_validate_against_contract(self) -> None:
        records = ytm_adapter.emit_sample_records()
        self.assertEqual(
            set(records),
            {
                "single_with_video",
                "single_without_video",
                "single_with_device",
                "playing_now_with_video",
                "playing_now_without_video",
                "playing_now_with_device",
            },
        )
        registry = contract.load_registry()
        for name, record in records.items():
            with self.subTest(record=name):
                findings = contract.validate_record(record, registry=registry)
                self.assertEqual(findings, [])

        for name in ("single_with_device", "playing_now_with_device"):
            record = records[name]
            assert isinstance(record, dict)
            payload = record["payload"]
            assert isinstance(payload, list)
            info = payload[0]["track_metadata"]["additional_info"]
            self.assertEqual(info["ls_device"], "Work Laptop")
            self.assertEqual(info["ls_device_type"], "laptop")

        for name in (
            "single_with_video",
            "single_without_video",
            "playing_now_with_video",
            "playing_now_without_video",
        ):
            record = records[name]
            assert isinstance(record, dict)
            payload = record["payload"]
            assert isinstance(payload, list)
            info = payload[0]["track_metadata"]["additional_info"]
            self.assertNotIn("ls_device", info)
            self.assertNotIn("ls_device_type", info)

    def test_emit_sample_records_raises_on_nonzero_exit(self) -> None:
        with self.assertRaises(RuntimeError):
            ytm_adapter.emit_sample_records(_HERE / "missing_records.js")

    def test_emit_sample_records_raises_on_non_object_json(self) -> None:
        fake = subprocess.CompletedProcess(
            args=["node"],
            returncode=0,
            stdout="[]",
            stderr="",
        )
        with (
            mock.patch.object(
                ytm_adapter.bounded_run, "run_bounded", return_value=fake
            ),
            self.assertRaises(ValueError),
        ):
            ytm_adapter.emit_sample_records()


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    unittest.main()
