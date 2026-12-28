"""Hardening regression tests for `importers` (H1, H2, M1, and L5/L6)."""

from __future__ import annotations

import contextlib
import http.client
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from unittest import mock

_ROLE_DIR = Path(__file__).resolve().parents[1]
if str(_ROLE_DIR) not in sys.path:
    sys.path.insert(0, str(_ROLE_DIR))

import importers  # noqa: E402
import atomic_write  # noqa: E402
import imp_apple_music  # noqa: E402
import imp_lastfm  # noqa: E402
import imp_pipeline  # noqa: E402
import imp_ytm  # noqa: E402
import store_db  # noqa: E402

_DUMMY_KEY = "placeholder-key"


def _run_cli(argv: list[str]) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = importers.main(argv, prog="python listensmith.py import")
    return code, out.getvalue(), err.getvalue()


def _lfm_page(page: int, total_pages: int, track: str, uts: int) -> bytes:
    payload = {
        "recenttracks": {
            "@attr": {"page": str(page), "totalPages": str(total_pages)},
            "track": [
                {
                    "artist": {"#text": "Glass Harbor"},
                    "name": track,
                    "album": {"#text": "Tidepool"},
                    "date": {"uts": str(uts)},
                },
                {
                    "artist": {"#text": "Glass Harbor"},
                    "name": "Live Now",
                    "@attr": {"nowplaying": "true"},
                },
            ],
        }
    }
    return json.dumps(payload).encode("utf-8")


class ImportersHardeningTest(unittest.TestCase):
    """Regression tests for H1, H2, M1, and L5/L6 in `importers/`."""

    def test_dry_run_never_reads_writes_or_unlinks_state_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "lfm_state.json"
            original = '{"username": "demo", "next_page": 2, "date_to": 1742041800}\n'
            atomic_write.replace_text(state_path, original)

            seen_urls: list[str] = []

            def fake_fetch(url: str, _timeout: float) -> bytes:
                seen_urls.append(url)
                return _lfm_page(1, 1, "Harbor Lights", 1742041800)

            with mock.patch.object(
                imp_lastfm, "_default_fetcher", return_value=fake_fetch
            ):
                code, out, err = _run_cli(
                    [
                        "lastfm",
                        "--username",
                        "demo",
                        "--api-key",
                        "placeholder-key",
                        "--state",
                        str(state_path),
                        "--dry-run",
                    ]
                )
            self.assertEqual(code, importers.EXIT_OK, err)
            self.assertIn("1 accepted", out)
            self.assertEqual(len(seen_urls), 1)
            self.assertIn("page=1", seen_urls[0])
            self.assertTrue(state_path.exists())
            self.assertEqual(state_path.read_text(encoding="utf-8"), original)

    def test_state_live_store_persists_page_before_checkpoint_and_resumes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "listens.sqlite3"
            state_path = root / "lfm_state.json"

            def fail_page_2(url: str, _timeout: float) -> bytes:
                if "page=1" in url:
                    return _lfm_page(1, 2, "Track One", 1742041800)
                raise urllib.error.HTTPError(
                    url, 404, "Not Found", http.client.HTTPMessage(), None
                )

            with (
                mock.patch.object(
                    imp_lastfm, "_default_fetcher", return_value=fail_page_2
                ),
                mock.patch.object(imp_lastfm.time, "sleep"),
            ):
                code1, _, _ = _run_cli(
                    [
                        "lastfm",
                        "--username",
                        "demo",
                        "--api-key",
                        "placeholder-key",
                        "--state",
                        str(state_path),
                        "--store",
                        str(db_path),
                    ]
                )
            self.assertEqual(code1, importers.EXIT_ERROR)
            # Page 1 is already persisted in the store AND checkpoint advanced to page 2.
            self.assertTrue(state_path.exists())
            saved_state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(saved_state["next_page"], 2)
            conn = store_db.open_readonly(db_path, timeout=5.0)
            assert conn is not None
            with contextlib.closing(conn):
                self.assertEqual(
                    conn.execute("SELECT COUNT(*) FROM listens").fetchone()[0], 1
                )

            # Resume completes page 2 and unlinks state_path.
            def succeed_page_2(url: str, _timeout: float) -> bytes:
                self.assertIn("page=2", url)
                return _lfm_page(2, 2, "Track Two", 1742042000)

            with (
                mock.patch.object(
                    imp_lastfm, "_default_fetcher", return_value=succeed_page_2
                ),
                mock.patch.object(imp_lastfm.time, "sleep"),
            ):
                code2, out2, err2 = _run_cli(
                    [
                        "lastfm",
                        "--username",
                        "demo",
                        "--api-key",
                        "placeholder-key",
                        "--state",
                        str(state_path),
                        "--store",
                        str(db_path),
                    ]
                )
            self.assertEqual(code2, importers.EXIT_OK, err2)
            self.assertIn("1 accepted", out2)
            self.assertIn("now_playing=1", out2)
            self.assertFalse(state_path.exists())
            conn2 = store_db.open_readonly(db_path, timeout=5.0)
            assert conn2 is not None
            with contextlib.closing(conn2):
                self.assertEqual(
                    conn2.execute("SELECT COUNT(*) FROM listens").fetchone()[0], 2
                )

    def test_state_live_out_persists_per_page_batches_without_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out_dir = root / "batches"
            state_path = root / "lfm_state.json"

            def fail_page_2(url: str, _timeout: float) -> bytes:
                if "page=1" in url:
                    return _lfm_page(1, 2, "Track One", 1742041800)
                raise urllib.error.HTTPError(
                    url, 404, "Not Found", http.client.HTTPMessage(), None
                )

            with (
                mock.patch.object(
                    imp_lastfm, "_default_fetcher", return_value=fail_page_2
                ),
                mock.patch.object(imp_lastfm.time, "sleep"),
            ):
                code1, _, _ = _run_cli(
                    [
                        "lastfm",
                        "--username",
                        "demo",
                        "--api-key",
                        "placeholder-key",
                        "--state",
                        str(state_path),
                        "--out",
                        str(out_dir),
                    ]
                )
            self.assertEqual(code1, importers.EXIT_ERROR)
            batch1 = out_dir / "lastfm-import-00001.json"
            self.assertTrue(batch1.exists())
            # Add unrelated files to exercise _next_out_index filtering branches.
            atomic_write.replace_text(out_dir / "notes.txt", "ignore\n")
            atomic_write.replace_text(out_dir / "lastfm-import-bad.json", "{}\n")

            def succeed_page_2(url: str, _timeout: float) -> bytes:
                self.assertIn("page=2", url)
                return _lfm_page(2, 2, "Track Two", 1742042000)

            with (
                mock.patch.object(
                    imp_lastfm, "_default_fetcher", return_value=succeed_page_2
                ),
                mock.patch.object(imp_lastfm.time, "sleep"),
            ):
                code2, out2, err2 = _run_cli(
                    [
                        "lastfm",
                        "--username",
                        "demo",
                        "--api-key",
                        "placeholder-key",
                        "--state",
                        str(state_path),
                        "--out",
                        str(out_dir),
                    ]
                )
            self.assertEqual(code2, importers.EXIT_OK, err2)
            self.assertIn("wrote 1 batch file(s)", out2)
            batch2 = out_dir / "lastfm-import-00002.json"
            self.assertTrue(batch1.exists())
            self.assertTrue(batch2.exists())
            self.assertFalse(state_path.exists())

    def test_no_redirect_handler_refuses_redirects(self) -> None:
        handler = imp_lastfm._NoRedirectHandler()
        req = urllib.request.Request("https://ws.audioscrobbler.com/2.0/")
        stream = io.BytesIO(b"body")
        for fp in (stream, None):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                handler.redirect_request(
                    req, fp, 302, "Found", http.client.HTTPMessage(), "http://127.0.0.1"
                )
            self.assertIsNot(ctx.exception.fp, stream)
            ctx.exception.close()
            self.assertEqual(ctx.exception.code, 302)
            self.assertIn("Redirect refused", str(ctx.exception))
        self.assertTrue(stream.closed)

    def test_lastfm_does_not_retry_permanent_4xx_but_retries_429(self) -> None:
        attempts = 0
        sleeps: list[float] = []

        def fail_404(url: str, _timeout: float) -> bytes:
            nonlocal attempts
            attempts += 1
            raise urllib.error.HTTPError(
                url, 404, "Not Found", http.client.HTTPMessage(), None
            )

        with self.assertRaises(imp_pipeline.InputError):
            imp_lastfm.fetch_lastfm_history(
                username="demo",
                api_key=_DUMMY_KEY,
                sleep_s=0.5,
                fetcher=fail_404,
                sleeper=sleeps.append,
            )
        self.assertEqual(attempts, 1)
        self.assertEqual(sleeps, [])

        attempts_429 = 0
        sleeps_429: list[float] = []

        def fail_429(url: str, _timeout: float) -> bytes:
            nonlocal attempts_429
            attempts_429 += 1
            raise urllib.error.HTTPError(
                url, 429, "Too Many Requests", http.client.HTTPMessage(), None
            )

        with self.assertRaises(imp_pipeline.InputError):
            imp_lastfm.fetch_lastfm_history(
                username="demo",
                api_key=_DUMMY_KEY,
                sleep_s=0.5,
                fetcher=fail_429,
                sleeper=sleeps_429.append,
            )
        self.assertEqual(attempts_429, imp_lastfm.DEFAULT_MAX_RETRIES)
        self.assertEqual(sleeps_429, [0.5, 1.0])

    def test_corrupt_zip_member_raises_input_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "bad_crc.zip"
            with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("Streaming_History_Audio_2025_0.json", b'[{"a": 1}]' * 20)
            # Corrupt a byte near the compressed payload so zlib/CRC check fails.
            raw = bytearray(archive.read_bytes())
            raw[50] ^= 0xFF
            atomic_write.replace_bytes(archive, bytes(raw))

            with self.assertRaises(imp_pipeline.InputError) as ctx:
                list(imp_pipeline.iter_zip_members(archive, predicate=lambda _: True))
            self.assertIn("cannot read ZIP member", str(ctx.exception))

    def test_read_regular_bytes_refuses_symlink(self) -> None:
        if not hasattr(os, "O_NOFOLLOW"):  # pragma: no cover - Windows fallback
            self.skipTest("O_NOFOLLOW not available on this platform")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "real.json"
            atomic_write.replace_text(target, "[]")
            link = root / "link.json"
            link.symlink_to(target)
            with self.assertRaises(imp_pipeline.InputError):
                imp_pipeline.read_regular_bytes(link)

    def test_ytm_parser_accepts_utf8_bom(self) -> None:
        payload = [
            {
                "header": "YouTube Music",
                "title": "Watched Velvet Horizon",
                "subtitles": [{"name": "Amber Circuit - Topic"}],
                "time": "2025-03-10T13:00:00Z",
            }
        ]
        raw = b"\xef\xbb\xbf" + json.dumps(payload).encode("utf-8")
        outcome = imp_ytm.parse_ytm_json_bytes(raw)
        self.assertEqual(outcome.errors, ())
        self.assertEqual(len(outcome.listens), 1)

    def test_apple_music_directory_walk_caps_depth_at_4(self) -> None:
        csv_body = (
            "Event Type,Event End Timestamp,Artist Name,Song Name,"
            "Media Duration In Milliseconds,Play Duration Milliseconds\n"
            "PLAY_END,2025-03-10T12:00:00Z,Northbound,Pine Needles,210000,205000\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            too_deep = root / "a" / "b" / "c" / "d" / "e"
            too_deep.mkdir(parents=True)
            atomic_write.replace_text(
                too_deep / "Apple Music Play Activity.csv", csv_body
            )
            with self.assertRaises(imp_pipeline.InputError):
                imp_apple_music.load_apple_music_export(root)

            at_limit = root / "a" / "b" / "c" / "d"
            atomic_write.replace_text(
                at_limit / "Apple Music Play Activity.csv", csv_body
            )
            outcome = imp_apple_music.load_apple_music_export(root)
            self.assertEqual(len(outcome.listens), 1)

    def test_lastfm_3xx_permanent_and_invalid_timeouts(self) -> None:
        attempts = 0
        sleeps: list[float] = []

        def fail_302(url: str, _timeout: float) -> bytes:
            nonlocal attempts
            attempts += 1
            raise urllib.error.HTTPError(
                url, 302, "Redirect refused", http.client.HTTPMessage(), None
            )

        with self.assertRaises(imp_pipeline.InputError):
            imp_lastfm.fetch_lastfm_history(
                username="demo",
                api_key=_DUMMY_KEY,
                sleep_s=0.5,
                fetcher=fail_302,
                sleeper=sleeps.append,
            )
        self.assertEqual(attempts, 1)
        self.assertEqual(sleeps, [])

        for bad_t, bad_s in ((0.0, 0.0), (float("nan"), 0.0), (5.0, -1.0)):
            with self.assertRaises(imp_pipeline.InputError):
                imp_lastfm.fetch_lastfm_history(
                    username="demo",
                    api_key=_DUMMY_KEY,
                    timeout_s=bad_t,
                    sleep_s=bad_s,
                    fetcher=fail_302,
                )

    def test_lastfm_checkpoint_persists_date_from_and_rejects_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / "lfm_state.json"

            def fail_p2(url: str, _timeout: float) -> bytes:
                if "page=1" in url:
                    return _lfm_page(1, 2, "One", 1742041800)
                raise urllib.error.HTTPError(
                    url, 404, "Not Found", http.client.HTTPMessage(), None
                )

            with self.assertRaises(imp_pipeline.InputError):
                imp_lastfm.fetch_lastfm_history(
                    username="demo",
                    api_key=_DUMMY_KEY,
                    date_from=1742040000,
                    date_to=1742050000,
                    state_file=state_path,
                    sleep_s=0.0,
                    fetcher=fail_p2,
                )
            saved = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["date_from"], 1742040000)
            self.assertEqual(saved["date_to"], 1742050000)

            with self.assertRaises(imp_pipeline.InputError):
                imp_lastfm.fetch_lastfm_history(
                    username="demo",
                    api_key=_DUMMY_KEY,
                    date_from=1742040999,
                    state_file=state_path,
                    sleep_s=0.0,
                    fetcher=fail_p2,
                )
            with self.assertRaises(imp_pipeline.InputError):
                imp_lastfm.fetch_lastfm_history(
                    username="demo",
                    api_key=_DUMMY_KEY,
                    date_to=1742050999,
                    state_file=state_path,
                    sleep_s=0.0,
                    fetcher=fail_p2,
                )

            seen: list[str] = []

            def ok_p2(url: str, _timeout: float) -> bytes:
                seen.append(url)
                return _lfm_page(2, 2, "Two", 1742042000)

            res = imp_lastfm.fetch_lastfm_history(
                username="demo",
                api_key=_DUMMY_KEY,
                state_file=state_path,
                sleep_s=0.0,
                fetcher=ok_p2,
            )
            self.assertEqual(len(res.listens), 1)
            self.assertIn("from=1742040000", seen[0])
            self.assertIn("to=1742050000", seen[0])

    def test_iter_zip_members_refuses_symlink_and_dir_and_empty_deliver(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            real_zip = root / "real.zip"
            with zipfile.ZipFile(real_zip, "w") as zf:
                zf.writestr("a.json", b"[]")
            with self.assertRaises(imp_pipeline.InputError):
                list(imp_pipeline.iter_zip_members(root, predicate=lambda _: True))
            if hasattr(os, "O_NOFOLLOW"):  # pragma: no branch - POSIX check
                link = root / "link.zip"
                link.symlink_to(real_zip)
                with self.assertRaises(imp_pipeline.InputError):
                    list(imp_pipeline.iter_zip_members(link, predicate=lambda _: True))

            empty = imp_pipeline.ParseOutcome("spotify", (), {"short": 1}, ("bad",))
            db_path = root / "never_created.sqlite3"
            out_dir = root / "never_created_dir"
            s_db = imp_pipeline.deliver_to_store(empty, db_path)
            s_dir = imp_pipeline.deliver_to_dir(empty, out_dir)
            self.assertFalse(db_path.exists())
            self.assertFalse(out_dir.exists())
            self.assertEqual((s_db.parsed, s_db.errors), (0, ("bad",)))
            self.assertEqual((s_dir.parsed, s_dir.written_files), (0, 0))


if __name__ == "__main__":  # pragma: no cover - direct unittest entry point
    unittest.main()
