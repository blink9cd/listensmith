"""Grouped suite: defaults.json, and the errors that name their source and value."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import contract  # noqa: E402 - import follows the sys.path bootstrap above
import help_formatter  # noqa: E402 - contract's bootstrap put it on sys.path
import stdio_utf8  # noqa: E402 - contract's bootstrap put it on sys.path
from _fixtures import VALID, sample  # noqa: E402 - beside this module, via the loader's top_level_dir

# A cold interpreter importing jsonschema takes about a second; this bounds a hang only.
SUBPROCESS_TIMEOUT_SECONDS = 60


class DefaultsTests(unittest.TestCase):
    """defaults.json holds the ports and feed timings; a malformed copy is refused."""

    def test_the_shipped_defaults(self) -> None:
        self.assertEqual(
            contract.load_defaults(),
            contract.Defaults(
                store_port=47831,
                relay_port=47832,
                heartbeat_seconds=30,
                stale_after_seconds=75,
            ),
        )

    def test_malformed_defaults_raise_contract_error(self) -> None:
        good = {
            "store_port": 47831,
            "relay_port": 47832,
            "heartbeat_seconds": 30,
            "stale_after_seconds": 75,
        }
        cases: dict[str, object] = {
            "not-an-object": [],
            "missing-key": {k: v for k, v in good.items() if k != "relay_port"},
            "bool-port": {**good, "store_port": True},
            "privileged-port": {**good, "store_port": 80},
            "ephemeral-port": {**good, "relay_port": 49152},
            "same-ports": {**good, "relay_port": 47831},
            "zero-heartbeat": {**good, "heartbeat_seconds": 0},
            "stale-not-past-two-beats": {**good, "stale_after_seconds": 60},
        }
        for label, body in cases.items():
            with self.subTest(case=label), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "defaults.json"
                path.write_text(json.dumps(body), encoding="utf-8", newline="\n")
                with self.assertRaises(contract.ContractError):
                    contract.load_defaults(path)


def shipped_defaults() -> contract.Defaults:
    """The defaults file as shipped, to vary one field at a time."""
    return contract.load_defaults()


class DefaultsSource(unittest.TestCase):
    """Every defaults error names its source file and the offending value."""

    def test_a_port_error_names_the_source_and_value(self) -> None:
        bad = replace(shipped_defaults(), store_port=80)
        with self.assertRaises(contract.ContractError) as caught:
            contract.check_defaults(bad, source="store.toml")
        self.assertTrue(str(caught.exception).startswith("store.toml: store_port"))
        self.assertIn("80", str(caught.exception))

    def test_every_check_names_its_values(self) -> None:
        good = shipped_defaults()
        cases = {
            "same ports": (replace(good, relay_port=good.store_port), "47831"),
            "heartbeat": (replace(good, heartbeat_seconds=0), "heartbeat_seconds 0"),
            "stale": (replace(good, stale_after_seconds=60), "stale_after_seconds 60"),
        }
        for label, (defaults, text) in cases.items():
            with self.subTest(case=label):
                with self.assertRaises(contract.ContractError) as caught:
                    contract.check_defaults(defaults, source="x.toml")
                self.assertTrue(str(caught.exception).startswith("x.toml: "))
                self.assertIn(text, str(caught.exception))

    def test_load_defaults_names_the_file(self) -> None:
        body = {"store_port": 80, "relay_port": 47832}
        for extra in ({"heartbeat_seconds": 30, "stale_after_seconds": 75}, {}):
            with (
                self.subTest(complete=bool(extra)),
                tempfile.TemporaryDirectory() as tmp,
            ):
                path = Path(tmp) / "x.json"
                path.write_text(
                    json.dumps({**body, **extra}), encoding="utf-8", newline="\n"
                )
                with self.assertRaises(contract.ContractError) as caught:
                    contract.load_defaults(path)
                self.assertTrue(str(caught.exception).startswith("x.json: "))

    def test_a_non_object_file_is_named(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.json"
            path.write_text("[]", encoding="utf-8", newline="\n")
            with self.assertRaises(contract.ContractError) as caught:
                contract.load_defaults(path)
        self.assertTrue(str(caught.exception).startswith("x.json: "))


class ListenLimitTests(unittest.TestCase):
    """The per-listen size limit lives in defaults.json, and contract.py only reads it."""

    def test_the_limit_is_the_one_defaults_json_holds(self) -> None:
        shipped = json.loads(contract.DEFAULTS_FILE.read_text(encoding="utf-8"))
        self.assertEqual(contract.MAX_LISTEN_SIZE, shipped["max_listen_size"])
        self.assertEqual(contract.load_listen_limit(), shipped["max_listen_size"])

    def test_a_malformed_limit_is_refused_naming_the_file(self) -> None:
        cases: dict[str, object] = {
            "not-an-object": [],
            "missing": {"store_port": 47831},
            "bool": {"max_listen_size": True},
            "text": {"max_listen_size": "10240"},
            "zero": {"max_listen_size": 0},
        }
        for label, body in cases.items():
            with self.subTest(case=label), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "x.json"
                path.write_text(json.dumps(body), encoding="utf-8", newline="\n")
                with self.assertRaises(contract.ContractError) as caught:
                    contract.load_listen_limit(path)
                self.assertTrue(str(caught.exception).startswith("x.json: "))

    def test_a_malformed_defaults_file_exits_2_without_a_traceback(self) -> None:
        # The CLI run on a copy of the contract whose defaults.json does not parse: the
        # limit is read when a listen is measured, so the failure is main's exit 2, not an
        # import-time traceback.
        record = VALID / "single-local-file.json"
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp)
            shutil.copy2(contract.CONTRACT_DIR / "contract.py", copy)
            shutil.copytree(contract.SCHEMA_DIR, copy / "schemas")
            (copy / "defaults.json").write_text("{", encoding="utf-8", newline="\n")
            # The copy has no ancestor holding the shared libraries: name the ones in use.
            libraries = [
                str(Path(stdio_utf8.__file__).parent),
                str(Path(help_formatter.__file__).parent),
            ]
            env = {**os.environ, "PYTHONPATH": os.pathsep.join(libraries)}
            # reliability: ignore[RL005] the child, contract.py, starts no process of its own
            done = subprocess.run(
                [sys.executable, str(copy / "contract.py"), "--record", str(record)],
                capture_output=True,
                text=True,
                env=env,
                timeout=SUBPROCESS_TIMEOUT_SECONDS,
                check=False,
            )
        self.assertEqual(done.returncode, contract.EXIT_UNREADABLE, done.stderr)
        self.assertIn("error: defaults.json: ", done.stderr)
        self.assertNotIn("Traceback", done.stderr)

    def test_a_baseline_needs_no_listen_limit(self) -> None:
        # Only a listen is measured, so a baseline validates with the limit unreadable.
        with mock.patch.object(contract, "listen_limit", side_effect=AssertionError):
            self.assertEqual(
                contract.validate_document(sample(VALID, "baseline-two-tracks.json")),
                [],
            )

    def test_an_unknown_module_attribute_is_an_attribute_error(self) -> None:
        with self.assertRaises(AttributeError):
            getattr(contract, "NO_SUCH_LIMIT")


class EndToleranceTests(unittest.TestCase):
    """The allowance before a track's duration at which the relay calls it ended."""

    def test_the_tolerance_is_the_one_defaults_json_holds(self) -> None:
        shipped = json.loads(contract.DEFAULTS_FILE.read_text(encoding="utf-8"))
        self.assertEqual(shipped["end_tolerance_seconds"], 1.0)
        self.assertEqual(contract.load_end_tolerance(), 1.0)

    def test_an_integer_tolerance_reads_as_seconds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.json"
            path.write_text(
                '{"end_tolerance_seconds": 2}', encoding="utf-8", newline="\n"
            )
            self.assertEqual(contract.load_end_tolerance(path), 2.0)

    def test_a_missing_tolerance_says_it_is_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.json"
            path.write_text('{"store_port": 47831}', encoding="utf-8", newline="\n")
            with self.assertRaises(contract.ContractError) as caught:
                contract.load_end_tolerance(path)
        self.assertEqual(
            str(caught.exception), "x.json: end_tolerance_seconds is missing"
        )

    def test_a_malformed_tolerance_is_refused_naming_the_file(self) -> None:
        cases: dict[str, str] = {
            "not-an-object": "[]",
            "bool": '{"end_tolerance_seconds": true}',
            "text": '{"end_tolerance_seconds": "1.0"}',
            "negative": '{"end_tolerance_seconds": -0.5}',
            "infinite": '{"end_tolerance_seconds": Infinity}',
            "not-a-number": '{"end_tolerance_seconds": NaN}',
        }
        for label, body in cases.items():
            with self.subTest(case=label), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "x.json"
                path.write_text(body, encoding="utf-8", newline="\n")
                with self.assertRaises(contract.ContractError) as caught:
                    contract.load_end_tolerance(path)
                self.assertTrue(str(caught.exception).startswith("x.json: "))

    def test_a_negative_tolerance_names_the_bound(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.json"
            path.write_text(
                '{"end_tolerance_seconds": -0.5}', encoding="utf-8", newline="\n"
            )
            with self.assertRaises(contract.ContractError) as caught:
                contract.load_end_tolerance(path)
        self.assertEqual(
            str(caught.exception),
            "x.json: end_tolerance_seconds -0.5 must be finite, at least 0",
        )
