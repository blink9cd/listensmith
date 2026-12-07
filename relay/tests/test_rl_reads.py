"""Tests for rl_reads: the read dispatch rl_server's handler hands every allowed read to.

The routes' answers themselves are proven in `test_rl_server_reads.py` and
`test_rl_server.py`; this suite pins only that every allowed read is handed to
`rl_reads.serve_read`, and that a refused read stops before it is.
"""

from __future__ import annotations

import unittest
from unittest import mock

import _rl_server_fixtures as fx
import rl_reads
import rl_server


class DelegationTest(fx.ServerCase):
    def test_an_allowed_read_goes_through_serve_read(self) -> None:
        with mock.patch.object(
            rl_reads, "serve_read", wraps=rl_reads.serve_read
        ) as serve_read:
            response = self.read("/recent")
        self.assertEqual(response.status, 200)
        handler, path = serve_read.call_args.args
        self.assertIsInstance(handler, rl_server.RelayHandler)
        self.assertEqual(path, "/recent")

    def test_an_unknown_read_is_answered_404_by_serve_read(self) -> None:
        with mock.patch.object(
            rl_reads, "serve_read", wraps=rl_reads.serve_read
        ) as serve_read:
            response = self.read("/no-such-read")
        self.assertEqual(response.status, 404)
        self.assertEqual(response.json(), {"code": 404, "error": "no such path"})
        serve_read.assert_called_once()

    def test_a_refused_read_never_reaches_serve_read(self) -> None:
        with mock.patch.object(rl_reads, "serve_read") as serve_read:
            response = self.read("/recent", peer=fx.OUTSIDE_PEER)
        self.assertEqual(response.status, 403)
        serve_read.assert_not_called()


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
