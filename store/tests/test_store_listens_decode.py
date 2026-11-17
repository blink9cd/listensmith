"""A listens file's bytes are decoded once per import, the decoded value passed along.

`import_file` decodes a file to tell a submission from a baseline, and `ingest` once
decoded the same bytes again to validate them. These tests count `store_layout.decode`
calls given one listens body, for a file imported directly and for one restored from an
export generation. Every value is invented.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_fixtures as fixtures  # noqa: E402 - the suite's bootstrap
from _store_fixtures import NOW, PLAY_A, REGISTRY  # noqa: E402
import _store_export_fixtures as gen  # noqa: E402 - after the bootstrap
import store_import  # noqa: E402 - on sys.path once fixtures is imported
import store_layout  # noqa: E402 - on sys.path once fixtures is imported


class ListensDecodedOnceTest(unittest.TestCase):
    """An imported listens body reaches `ingest_decoded` already decoded."""

    def decodes_of(self, path: Path, body: bytes) -> int:
        """Import `path` and count the `decode` calls given `body`."""
        with mock.patch.object(
            store_layout, "decode", wraps=store_layout.decode
        ) as decode:
            results = store_import.import_path(
                fixtures.temp_store(self), path, now=NOW, registry=REGISTRY
            )
        self.assertTrue(all(result.ok for result in results))
        return sum(1 for call in decode.call_args_list if call.args == (body,))

    def test_a_listens_file_is_decoded_once(self) -> None:
        body = fixtures.record(fixtures.listen(play_id=PLAY_A))
        path = gen.temp_folder(self) / "listens.json"
        path.write_bytes(body)
        self.assertEqual(self.decodes_of(path, body), 1)

    def test_a_restored_listens_file_is_decoded_once(self) -> None:
        generation = gen.one_listen_generation(self)
        names = sorted((generation / store_layout.LISTENS_DIR).iterdir())
        self.assertEqual(len(names), 1)
        body = names[0].read_bytes()
        self.assertEqual(self.decodes_of(generation, body), 1)


if __name__ == "__main__":
    unittest.main()
