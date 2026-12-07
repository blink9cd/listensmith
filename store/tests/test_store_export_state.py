"""`store_export`: a `last.json` the export could never record refuses before a write.

A generation written while its success cannot be recorded is never pruned, because
pruning runs only after the record: with `--if-due`, every scheduled run would add a
full generation. So the export refuses before writing one, while a record it can still
replace (a regular file it cannot read, say) costs nothing.
"""

from __future__ import annotations

import json
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_fixtures as fixtures  # noqa: E402, F401 - the suite's bootstrap
import _store_export_fixtures as gen  # noqa: E402 - after the bootstrap
from test_store_export import two_listen_store  # noqa: E402 - the shared store
import store_export  # noqa: E402 - on sys.path once fixtures is imported

#: The first scheduled run's invented time.
WHEN = datetime(2026, 11, 9, 5, 40, tzinfo=timezone.utc)
LAST = "last.json"
PRIVATE_FILE = 0o600
READ_ONLY = 0o500
UNREADABLE = 0o000
#: Scheduled days to run: enough that an unpruned export would pass the retention.
DAYS = store_export.KEEP_GENERATIONS + 2
#: Root reads and writes through any mode. os.geteuid exists only off Windows, and the
#: gate type-checks for win32 too, hence the getattr.
_GETEUID = getattr(os, "geteuid", None)
AS_ROOT = _GETEUID is not None and _GETEUID() == 0


class RecordStateTest(unittest.TestCase):
    """The state of `last.json` decides, before any write, whether the export runs."""

    def setUp(self) -> None:
        self.conn = two_listen_store(self)
        self.destination = gen.temp_folder(self)
        self.state = gen.temp_folder(self) / "state"
        self.state.mkdir()

    def scheduled(self, day: int) -> store_export.ExportResult:
        """The daily agent's run, `day` days after `WHEN`."""
        return store_export.run_export(
            self.conn,
            destination=self.destination,
            state_dir=self.state,
            now=WHEN + timedelta(days=day),
            if_due=True,
        )

    def assert_refused_every_day(self, first: int) -> None:
        """Each scheduled day from `first` refuses, adding nothing to the destination."""
        before = sorted(self.destination.iterdir())
        for day in range(first, first + DAYS):
            with self.subTest(day=day):
                with self.assertRaises(store_export.ExportError):
                    self.scheduled(day)
                self.assertEqual(sorted(self.destination.iterdir()), before)
        kept = store_export.complete_generations(self.destination)
        self.assertLessEqual(len(kept), store_export.KEEP_GENERATIONS)

    def test_a_last_json_folder_refuses_every_day_and_writes_nothing(self) -> None:
        (self.state / LAST).mkdir()
        self.assert_refused_every_day(0)
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_an_unwritable_state_folder_refuses_every_day(self) -> None:
        self.assertEqual(self.scheduled(0).status, store_export.WRITTEN)
        if AS_ROOT or sys.platform == "win32":
            with mock.patch.object(store_export.os, "access", return_value=False):
                self.assert_refused_every_day(1)
        else:
            self.state.chmod(READ_ONLY)
            self.addCleanup(self.state.chmod, 0o700)
            self.assert_refused_every_day(1)
        self.assertEqual(len(store_export.complete_generations(self.destination)), 1)

    @unittest.skipIf(
        AS_ROOT or sys.platform == "win32",
        "root reads mode-000 files; Windows refuses replace over read-only",
    )
    def test_a_mode_000_record_still_exports_and_records(self) -> None:
        self.assertEqual(self.scheduled(0).status, store_export.WRITTEN)
        (self.state / LAST).chmod(UNREADABLE)
        result = self.scheduled(1)
        self.assertEqual(result.status, store_export.WRITTEN)
        record = self.state / LAST
        self.assertEqual(record.stat().st_mode & 0o777, PRIVATE_FILE)
        document = json.loads(record.read_text(encoding="utf-8"))
        later = WHEN + timedelta(days=1)
        self.assertEqual(document["last_success"], int(later.timestamp()))
        assert result.generation is not None
        self.assertEqual(document["generation"], result.generation.name)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
