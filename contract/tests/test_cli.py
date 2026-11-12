"""Grouped suite: contract.py --record, 0 valid, 1 invalid, 2 unreadable, and its help."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import contract  # noqa: E402 - import follows the sys.path bootstrap above
import help_formatter  # noqa: E402 - contract's bootstrap put it on sys.path
from _fixtures import BASELINE, INVALID, VALID, run_cli, sample  # noqa: E402 - beside this module, via the loader's top_level_dir


class CliTests(unittest.TestCase):
    """contract.py --record: 0 valid, 1 invalid, 2 unreadable."""

    def test_a_valid_record(self) -> None:
        code, out, _ = run_cli("--record", str(VALID / "single-local-file.json"))
        self.assertEqual((code, out.strip()), (contract.EXIT_VALID, "valid"))

    def test_an_invalid_record_lists_findings(self) -> None:
        code, out, _ = run_cli("--record", str(INVALID / "missing-artist.json"))
        self.assertEqual(code, contract.EXIT_INVALID)
        self.assertIn("payload/0/track_metadata: ", out)

    def test_json_output_parses(self) -> None:
        code, out, _ = run_cli(
            "--record", str(INVALID / "missing-artist.json"), "--json"
        )
        self.assertEqual(code, contract.EXIT_INVALID)
        self.assertEqual(json.loads(out)[0]["path"], "payload/0/track_metadata")

    def test_json_output_for_a_valid_record_is_an_empty_list(self) -> None:
        code, out, _ = run_cli(
            "--record", str(VALID / "single-local-file.json"), "--json"
        )
        self.assertEqual((code, json.loads(out)), (contract.EXIT_VALID, []))

    def test_an_unreadable_record(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_text("{", encoding="utf-8", newline="\n")
            code, _, err = run_cli("--record", str(bad))
        self.assertEqual(code, contract.EXIT_UNREADABLE)
        self.assertIn("bad.json", err)

    def test_a_lone_surrogate_is_a_finding_not_a_traceback(self) -> None:
        record = sample(VALID, "single-local-file.json")
        record["payload"][0]["track_metadata"]["track_name"] = "bad\ud800"  # type: ignore[index]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "surrogate.json"
            # json.dumps escapes the surrogate as ASCII, which json.loads reads back.
            path.write_text(json.dumps(record), encoding="ascii", newline="\n")
            code, out, _ = run_cli("--record", str(path))
        self.assertEqual(code, contract.EXIT_INVALID)
        self.assertIn("not valid UTF-8", out)

    def test_a_missing_schema_file_exits_2_without_a_traceback(self) -> None:
        build_registry = contract.load_registry
        record = VALID / "playing-now-local-file.json"
        with tempfile.TemporaryDirectory() as tmp:
            for path in contract.SCHEMA_DIR.glob("*.schema.json"):
                if path.name != "now_playing.schema.json":
                    (Path(tmp) / path.name).write_bytes(path.read_bytes())
            # The default registry is read from the real folder; point it at the copy.
            with mock.patch.object(
                contract, "load_registry", lambda: build_registry(Path(tmp))
            ):
                code, _, err = run_cli("--record", str(record))
        self.assertEqual(code, contract.EXIT_UNREADABLE)
        self.assertIn("now_playing.schema.json", err)
        self.assertNotIn("Traceback", err)

    def test_help_names_the_exit_codes(self) -> None:
        # argparse re-wraps the epilog, so compare with the line breaks collapsed.
        text = " ".join(contract.build_parser().format_help().split())
        self.assertIn("Exit codes: 0 valid, 1 invalid", text)

    def test_help_says_when_the_defaults_file_can_exit_2(self) -> None:
        # Only a listen reads the defaults file's limit, so only then can it exit 2.
        text = " ".join(contract.build_parser().format_help().split())
        self.assertIn(
            "2 unreadable record or contract (a defaults file, when a listen needs "
            "its limit).",
            text,
        )

    def test_the_bootstrap_leaves_no_loop_name_behind(self) -> None:
        self.assertFalse(hasattr(contract, "_library"))


class BaselineCli(unittest.TestCase):
    """contract.py --record checks a baseline file with the baseline schema."""

    def test_a_valid_baseline(self) -> None:
        code, out, _ = run_cli("--record", str(BASELINE))
        self.assertEqual((code, out), (contract.EXIT_VALID, "valid\n"))

    def test_an_invalid_baseline(self) -> None:
        code, out, _ = run_cli(
            "--record", str(INVALID / "baseline-negative-count.json")
        )
        self.assertEqual(code, contract.EXIT_INVALID)
        self.assertTrue(out.startswith("tracks/0/play_count: "))


def old_help_string(
    _self: argparse.HelpFormatter, action: argparse.Action
) -> str | None:
    """A stand-in for argparse before 3.13: every option's default is appended."""
    if action.default is argparse.SUPPRESS:
        return action.help
    return f"{action.help} (default: %(default)s)"


class HelpFormatterTests(unittest.TestCase):
    """A required option never shows a default, even under pre-3.13 argparse."""

    def test_the_parser_uses_the_shared_formatter(self) -> None:
        self.assertIs(
            contract.build_parser().formatter_class,
            help_formatter.ReqAwareDefaultsFormatter,
        )

    def test_defaults_shown_for_optional_but_not_required_options(self) -> None:
        with mock.patch.object(
            argparse.ArgumentDefaultsHelpFormatter, "_get_help_string", old_help_string
        ):
            text = contract.build_parser().format_help()
        # --json shows its default; the required --record shows none.
        self.assertEqual(text.count("(default: "), 1)
        self.assertIn("(default: False)", text)
        self.assertNotIn("(default: None)", text)
