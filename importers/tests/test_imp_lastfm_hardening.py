"""Round 5 hardening regression tests for `imp_lastfm`."""

from __future__ import annotations

import http.client
import io
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

_SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import imp_libs  # noqa: E402, F401 - bootstraps shared utilities
import atomic_write  # noqa: E402
import imp_lastfm  # noqa: E402
import imp_pipeline  # noqa: E402

_DUMMY_KEY = "placeholder-lfm-key-r5"


class ImpLastfmHardeningTest(unittest.TestCase):
    """Regression tests for surrogates, recursion, bounds, HTTPError close, and digits."""

    def test_skips_lone_surrogate_track_entries_cleanly(self) -> None:
        raw = (
            b'{"recenttracks":{"@attr":{"page":"1","totalPages":"1"},"track":['
            b'{"artist":{"#text":"Good Artist"},"name":"Good Track",'
            b'"date":{"uts":"1742041800"}},'
            b'{"artist":{"#text":"Bad\\uD800Artist"},"name":"Good Track",'
            b'"date":{"uts":"1742041900"}}]}}'
        )
        outcome, page, total = imp_lastfm.parse_lastfm_page_bytes(raw)
        self.assertEqual((page, total), (1, 1))
        self.assertEqual(len(outcome.listens), 1)
        self.assertEqual(outcome.skipped, {"invalid_metadata": 1})
        self.assertEqual(outcome.errors, ())

    def test_resume_state_rejects_deep_recursion_and_inverted_bounds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            atomic_write.replace_text(state, "{}")
            with (
                mock.patch.object(
                    imp_lastfm.json, "loads", side_effect=RecursionError("depth")
                ),
                self.assertRaises(imp_pipeline.InputError),
            ):
                imp_lastfm._read_resume_state(state, "demo")

            atomic_write.replace_text(
                state,
                json.dumps(
                    {
                        "username": "demo",
                        "next_page": 2,
                        "date_from": 1742050000,
                        "date_to": 1742040000,
                    }
                ),
            )
            with self.assertRaises(imp_pipeline.InputError):
                imp_lastfm._read_resume_state(state, "demo")

    def test_fetch_rejects_inverted_date_bounds(self) -> None:
        with self.assertRaises(imp_pipeline.InputError):
            imp_lastfm.fetch_lastfm_history(
                username="demo",
                api_key=_DUMMY_KEY,
                date_from=1742050000,
                date_to=1742040000,
                fetcher=lambda _u, _t: b"{}",
                sleeper=lambda _: None,
            )

    def test_fetch_retries_closes_http_error_before_backoff_sleep(self) -> None:
        streams: list[io.BytesIO] = []
        closed_before_sleep: list[bool] = []

        def fail_500(url: str, _timeout: float) -> bytes:
            fp = io.BytesIO(b"server error")
            streams.append(fp)
            raise urllib.error.HTTPError(
                url, 500, "Server Error", http.client.HTTPMessage(), fp
            )

        def check_sleep(_delay: float) -> None:
            closed_before_sleep.append(streams[-1].closed)

        with self.assertRaises(imp_pipeline.InputError):
            imp_lastfm.fetch_lastfm_history(
                username="demo",
                api_key=_DUMMY_KEY,
                sleep_s=0.1,
                fetcher=fail_500,
                sleeper=check_sleep,
            )
        self.assertEqual(len(streams), imp_lastfm.DEFAULT_MAX_RETRIES)
        self.assertTrue(all(stream.closed for stream in streams))
        self.assertEqual(closed_before_sleep, [True, True])

    def test_rejects_non_ascii_digits_in_paging_and_uts(self) -> None:
        self.assertEqual(imp_lastfm._parse_positive_int("\u0663", default=7), 7)
        self.assertEqual(imp_lastfm._parse_positive_int("\u00b2", default=7), 7)
        self.assertIsNone(imp_lastfm._parse_uts({"date": {"uts": "\u0661\u0667"}}))
        self.assertIsNone(imp_lastfm._parse_uts({"date": {"uts": "\u00b2"}}))

    def test_rejects_oversized_integers_in_json_state_paging_and_uts(self) -> None:
        huge = "9" * 5000
        outcome, page, total = imp_lastfm.parse_lastfm_page_bytes(
            f'{{"x":{huge}}}'.encode("ascii")
        )
        self.assertEqual((page, total), (1, 1))
        self.assertEqual(len(outcome.errors), 1)
        self.assertEqual(imp_lastfm._parse_positive_int(huge, default=7), 7)
        self.assertIsNone(imp_lastfm._parse_uts({"date": {"uts": huge}}))
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            atomic_write.replace_text(state, f'{{"next_page":{huge}}}')
            with self.assertRaises(imp_pipeline.InputError):
                imp_lastfm._read_resume_state(state, "demo")

    def test_rejects_non_standard_json_constants(self) -> None:
        for raw in (b'{"recenttracks": NaN}', b'{"recenttracks": Infinity}'):
            outcome, page, total = imp_lastfm.parse_lastfm_page_bytes(raw)
            self.assertEqual((page, total), (1, 1))
            self.assertEqual(len(outcome.errors), 1)
            self.assertIn("invalid Last.fm JSON", outcome.errors[0])
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            atomic_write.replace_text(state, '{"username":"demo","next_page":NaN}')
            with self.assertRaises(imp_pipeline.InputError) as ctx:
                imp_lastfm._read_resume_state(state, "demo")
            self.assertIn("corrupt Last.fm state file", str(ctx.exception))


if __name__ == "__main__":  # pragma: no cover - direct unittest entry point
    unittest.main()
