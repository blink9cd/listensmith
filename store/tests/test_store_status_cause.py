"""What the store's status tells the Monitor beyond a reason's text.

The Monitor keeps an acknowledged failure quiet by comparing causes, ends an acknowledgment
only by an answer whose checks were all made, and never sends its reader to a terminal.
"""

from __future__ import annotations

import dataclasses
import os
import sys
import unittest
from pathlib import Path
from typing import cast

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_fixtures as fixtures  # noqa: E402 - the suite's bootstrap
import store_config  # noqa: E402 - on sys.path once the fixtures are imported
import store_export  # noqa: E402 - on sys.path once the fixtures are imported
import store_report  # noqa: E402 - on sys.path once the fixtures are imported
import test_store_status as status_suite  # noqa: E402 - beside this file

PLAY_A = status_suite.PLAY_A
PLAY_B = PLAY_A[:-1] + ("0" if PLAY_A[-1] != "0" else "1")


class CauseCase(status_suite.StatusCase):
    """A healthy store to break, read as the Monitor reads it."""

    def told(self) -> dict[str, object]:
        """The one reason in the JSON the Monitor reads."""
        made = store_report.report_json(self.report(), tool="store")
        [reason] = cast("list[dict[str, object]]", made["reasons"])
        self.assertEqual(made["summary"], reason["text"])
        return reason

    def conflict(self, play_id: str, track: str) -> None:
        """Store a listen of `play_id` that says something else than the one before it."""
        self.ingest(fixtures.listen(play_id=play_id, track=track))


class ConflictTests(CauseCase):
    """A conflict is named by the newest, so settling an older one is no new failure."""

    def test_only_a_newer_conflict_changes_the_cause(self) -> None:
        for play_id in (PLAY_A, PLAY_B):
            self.conflict(play_id, "First Title")
        self.conflict(PLAY_A, "Second Title")
        one = self.told()
        self.conflict(PLAY_B, "Second Title")
        two = self.told()
        self.assertNotEqual(one["cause"], two["cause"])
        conn = status_suite.store_db.open_store(self.database)
        self.addCleanup(conn.close)
        conn.execute("DELETE FROM conflicts WHERE play_id = ?", (PLAY_A,))
        conn.commit()
        settled = self.told()
        self.assertNotEqual(settled["text"], two["text"])
        self.assertEqual(settled["cause"], two["cause"])


class StaleExportTests(CauseCase):
    """A stale spell is named by the last good export: hours change nothing, another does."""

    def test_only_a_later_stale_spell_changes_the_cause(self) -> None:
        self.exported(hours_ago=60)
        first = self.told()
        last = store_export.read_last_success(self.state)
        self.assertEqual(first["cause"], f"no export since {last}")
        self.exported(hours_ago=49)
        second = self.told()
        self.assertIn("49 hours old", str(second["text"]))
        self.assertNotEqual(first["cause"], second["cause"])


class PartialTests(CauseCase):
    """An answer that left a check out says so."""

    def test_a_check_that_stopped_others_is_marked(self) -> None:
        self.assertNotIn("partial", self.said_without_a_destination())
        self.database.unlink(missing_ok=True)
        self.database.write_bytes(b"not a database, invented bytes " * 200)
        self.assertIs(self.told()["partial"], True)

    def said_without_a_destination(self) -> dict[str, object]:
        """The reason of a store told no destination, which stops no other check."""
        whole = self.config
        self.rewrite(dataclasses.replace(whole, export_destination=None))
        reason = self.told()
        self.rewrite(whole)
        return reason

    @unittest.skipIf(sys.platform == "win32", "POSIX token mode check")
    def test_a_refused_token_leaves_the_server_unasked(self) -> None:
        os.chmod(self.token_file, 0o644)
        self.assertIs(self.told()["partial"], True)

    def test_an_export_record_that_cannot_be_read_has_no_age(self) -> None:
        record = self.state / store_export.LAST_NAME
        record.write_text(
            '{"last_success": 4611686018427387904}', encoding="utf-8", newline="\n"
        )
        self.assertIs(self.told()["partial"], True)
        record.unlink()
        record.mkdir()
        self.assertIs(self.told()["partial"], True)


class PlainTests(CauseCase):
    """The Monitor's reader is told what is wrong, and never to type a command."""

    def test_no_destination_names_no_command_in_the_json(self) -> None:
        self.rewrite(dataclasses.replace(self.config, export_destination=None))
        text = str(self.told()["text"])
        self.assertIn("no export destination is set", text)
        self.assertIn("Claude can", text)
        self.assertNotIn("`", text)
        [reason] = self.report().reasons
        self.assertEqual(reason.text, store_config.NO_DESTINATION)


class ClientsRowTests(status_suite.StatusCase):
    """The `clients` row orders distinct clients by newest listen, tie-broken alphabetically."""

    def test_clients_row_orders_newest_first_with_alpha_tiebreak(self) -> None:
        self.ingest(
            fixtures.listen(
                client="client-b",
                play_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                listened_at=1793000100,
            ),
            fixtures.listen(
                client="client-a",
                play_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
                listened_at=1793000100,
            ),
            fixtures.listen(
                client="client-c",
                play_id="cccccccc-cccc-4ccc-8ccc-cccccccccccc",
                listened_at=1793000200,
            ),
        )
        rows = dict(self.report().rows)
        t_new = store_report.shown_time(1793000200, status_suite.kits.NOW)
        t_old = store_report.shown_time(1793000100, status_suite.kits.NOW)
        self.assertEqual(
            rows["clients"],
            f"client-c ({t_new}), client-a ({t_old}), client-b ({t_old})",
        )


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
