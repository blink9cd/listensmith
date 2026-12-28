"""Tests for `store correct --list --json` and `store correct --recent`."""

from __future__ import annotations

import contextlib
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_cli_fixtures as cli  # noqa: E402 - the suite's bootstrap
import _store_host_fixtures as kits  # noqa: E402
import store_config  # noqa: E402 - on sys.path once the fixtures are imported
import store_db  # noqa: E402 - on sys.path once the fixtures are imported

SAMPLES = Path(__file__).resolve().parents[2] / "contract" / "samples"


class StoreCorrectJsonTests(unittest.TestCase):
    """JSON and recent-plays modes for `store correct`, used by the GUI play editor."""

    def setUp(self) -> None:
        self.kit = kits.make_kit(self)
        self.config = cli.write_config(self.kit)

    def _run(self, *argv: str) -> cli.Ran:
        self.kit.out.seek(0)
        self.kit.out.truncate()
        self.kit.err.seek(0)
        self.kit.err.truncate()
        return cli.run_cli(self.kit, *argv)

    def _import_sample(self, name: str) -> None:
        ran = self._run("import", "--path", str(SAMPLES / "valid" / name))
        self.assertEqual(ran.code, 0, ran.err)

    def test_list_json_empty_and_with_active_and_undone_corrections(self) -> None:
        ran = self._run("correct", "--list", "--json")
        self.assertEqual(ran.code, 0, ran.err)
        self.assertEqual(json.loads(ran.out), {"format": 1, "corrections": []})

        self._import_sample("single-local-file.json")
        with contextlib.closing(
            store_db.open_store(store_config.database_path(self.config))
        ) as conn:
            row = conn.execute(
                "SELECT submission_client, play_id FROM listens LIMIT 1"
            ).fetchone()
        assert row is not None
        client, play_id = str(row[0]), str(row[1])

        made = self._run(
            "correct",
            "--client",
            client,
            "--play-id",
            play_id,
            "--amend-json",
            json.dumps({"artist_name": "Amended Artist"}),
        )
        self.assertEqual(made.code, 0, made.err)

        listed = self._run("correct", "--list", "--json")
        self.assertEqual(listed.code, 0, listed.err)
        payload = json.loads(listed.out)
        self.assertEqual(payload["format"], 1)
        self.assertEqual(len(payload["corrections"]), 1)
        entry = payload["corrections"][0]
        self.assertEqual(entry["submission_client"], client)
        self.assertEqual(entry["play_id"], play_id)
        self.assertEqual(entry["kind"], "amend")
        self.assertEqual(entry["amend"], {"artist_name": "Amended Artist"})
        self.assertIsNone(entry["undone_at"])

        undone = self._run("correct", "--undo", entry["id"])
        self.assertEqual(undone.code, 0, undone.err)
        listed_after = self._run("correct", "--list", "--json")
        self.assertEqual(listed_after.code, 0, listed_after.err)
        after_entry = json.loads(listed_after.out)["corrections"][0]
        self.assertIsNotNone(after_entry["undone_at"])

    def test_recent_plays_text_and_json_with_effective_metadata_and_limit(self) -> None:
        empty_text = self._run("correct", "--recent")
        self.assertEqual(empty_text.code, 0, empty_text.err)
        self.assertEqual(empty_text.out, "no plays\n")

        empty_json = self._run("correct", "--recent", "--json")
        self.assertEqual(empty_json.code, 0, empty_json.err)
        self.assertEqual(json.loads(empty_json.out), {"format": 1, "plays": []})

        self._import_sample("single-local-file.json")
        self._import_sample("single-radio.json")
        recent_one = self._run("correct", "--recent", "--limit", "1", "--json")
        self.assertEqual(recent_one.code, 0, recent_one.err)
        one_payload = json.loads(recent_one.out)
        self.assertEqual(one_payload["format"], 1)
        self.assertEqual(len(one_payload["plays"]), 1)

        recent_all = self._run("correct", "--recent", "--json")
        self.assertEqual(recent_all.code, 0, recent_all.err)
        plays = json.loads(recent_all.out)["plays"]
        self.assertEqual(len(plays), 2)
        first = plays[0]
        second = plays[1]

        # Amend a play with a release_name, and another without one (radio).
        made = self._run(
            "correct",
            "--client",
            first["submission_client"],
            "--play-id",
            first["play_id"],
            "--amend-json",
            json.dumps({"track_name": "Corrected Track"}),
        )
        self.assertEqual(made.code, 0, made.err)
        made_two = self._run(
            "correct",
            "--client",
            second["submission_client"],
            "--play-id",
            second["play_id"],
            "--amend-json",
            json.dumps({"artist_name": "Corrected Radio Artist"}),
        )
        self.assertEqual(made_two.code, 0, made_two.err)

        after = self._run("correct", "--recent", "--json")
        self.assertEqual(after.code, 0, after.err)
        after_plays = json.loads(after.out)["plays"]
        updated = after_plays[0]
        self.assertEqual(updated["track_name"], "Corrected Track")
        self.assertEqual(updated["active_correction"]["kind"], "amend")
        updated_second = after_plays[1]
        self.assertEqual(updated_second["artist_name"], "Corrected Radio Artist")
        self.assertEqual(
            {updated["release_name"] is None, updated_second["release_name"] is None},
            {True, False},
        )

        # Text form prints one line per play.
        text_out = self._run("correct", "--recent")
        self.assertEqual(text_out.code, 0, text_out.err)
        self.assertEqual(len(text_out.out.splitlines()), 2)
        self.assertIn("Corrected Track", text_out.out)

    def test_json_and_limit_misuse_are_refused(self) -> None:
        bad_json = self._run(
            "correct",
            "--client",
            "demo",
            "--play-id",
            "00000000-0000-4000-8000-000000000001",
            "--ignore",
            "--json",
        )
        self.assertEqual(bad_json.code, 2)

        bad_limit_flag = self._run("correct", "--list", "--limit", "5")
        self.assertEqual(bad_limit_flag.code, 2)

        bad_limit_value = self._run("correct", "--recent", "--limit", "0")
        self.assertEqual(bad_limit_value.code, 2)


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()
