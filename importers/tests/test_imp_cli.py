"""CLI tests and end-to-end smoke tests for `importers.py`."""

from __future__ import annotations

import contextlib
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_ROLE_DIR = Path(__file__).resolve().parents[1]
if str(_ROLE_DIR) not in sys.path:
    sys.path.insert(0, str(_ROLE_DIR))

import importers  # noqa: E402
import atomic_write  # noqa: E402
import imp_lastfm  # noqa: E402
import imp_pipeline  # noqa: E402
import store_config  # noqa: E402
import store_db  # noqa: E402
import store_libs  # noqa: E402

sys.path.append(
    str(store_libs.root_library("bounded_run", Path(store_libs.__file__).resolve()))
)
import bounded_run  # noqa: E402 - import follows sys.path bootstrap above

_DISPATCHER = _ROLE_DIR.parent / "listensmith.py"


def _run_cli(argv: list[str]) -> tuple[int, str, str]:
    """Run `importers.main` capturing stdout and stderr."""
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = importers.main(argv, prog="python listensmith.py import")
    return code, out.getvalue(), err.getvalue()


class CliValidationTest(unittest.TestCase):
    """Argument validation and exit codes for every source subcommand."""

    def test_rejects_out_and_store_together(self) -> None:
        code, _, err = _run_cli(
            [
                "spotify",
                "--input",
                "x.json",
                "--store",
                "a.sqlite3",
                "--out",
                "out",
            ]
        )
        self.assertEqual(code, importers.EXIT_ERROR)
        self.assertIn("cannot combine --out with --store", err)

    def test_rejects_negative_min_seconds(self) -> None:
        code, _, err = _run_cli(
            ["spotify", "--input", "x.json", "--min-seconds", "-5", "--dry-run"]
        )
        self.assertEqual(code, importers.EXIT_ERROR)
        self.assertIn("--min-seconds must be >= 0", err)

    def test_lastfm_requires_input_or_username(self) -> None:
        code, _, err = _run_cli(["lastfm", "--dry-run"])
        self.assertEqual(code, importers.EXIT_ERROR)
        self.assertIn("--input FILE or --username USER", err)

    def test_lastfm_rejects_input_and_username_together(self) -> None:
        code, _, err = _run_cli(
            ["lastfm", "--input", "x.json", "--username", "demo", "--dry-run"]
        )
        self.assertEqual(code, importers.EXIT_ERROR)
        self.assertIn("cannot combine --input with --username", err)

    def test_lastfm_live_requires_api_key(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            code, _, err = _run_cli(["lastfm", "--username", "demo", "--dry-run"])
        self.assertEqual(code, importers.EXIT_ERROR)
        self.assertIn("--api-key", err)

    def test_lastfm_live_rejects_bad_date_bounds(self) -> None:
        code, _, err = _run_cli(
            [
                "lastfm",
                "--username",
                "demo",
                "--api-key",
                "fake-key",
                "--from",
                "not-a-date",
                "--dry-run",
            ]
        )
        self.assertEqual(code, importers.EXIT_ERROR)
        self.assertIn("--from must be a timezone-aware", err)

        code2, _, err2 = _run_cli(
            [
                "lastfm",
                "--username",
                "demo",
                "--api-key",
                "fake-key",
                "--from",
                "2025-05-01T00:00:00Z",
                "--to",
                "2025-01-01T00:00:00Z",
                "--dry-run",
            ]
        )
        self.assertEqual(code2, importers.EXIT_ERROR)
        self.assertIn("--from must not be after --to", err2)

    def test_lastfm_live_fetch_invokes_fetcher_and_delivers(self) -> None:
        fake_outcome = imp_pipeline.ParseOutcome(
            source="lastfm",
            listens=(
                imp_pipeline.build_listen(
                    listened_at=1742041845,
                    artist_name="The Paper Lanterns",
                    track_name="Night Signal",
                    submission_client="listensmith_import_lastfm",
                    submission_client_version="0.1.0",
                ),
            ),
            skipped={},
            errors=(),
        )
        with mock.patch.object(
            imp_lastfm, "fetch_lastfm_history", return_value=fake_outcome
        ) as fetched:
            code, out, _ = _run_cli(
                [
                    "lastfm",
                    "--username",
                    "demo",
                    "--api-key",
                    "fake-key",
                    "--from",
                    "2025-01-01T00:00:00Z",
                    "--to",
                    "2025-12-31T23:59:59Z",
                    "--dry-run",
                ]
            )
        self.assertEqual(code, importers.EXIT_OK)
        self.assertIn("1 accepted", out)
        fetched.assert_called_once()

        with mock.patch.object(
            imp_lastfm, "fetch_lastfm_history", return_value=fake_outcome
        ):
            code2, out2, _ = _run_cli(
                ["lastfm", "--username", "demo", "--api-key", "fake-key", "--dry-run"]
            )
        self.assertEqual(code2, importers.EXIT_OK)
        self.assertIn("1 accepted", out2)

    def test_catches_config_and_sqlite_errors_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sp_file = Path(tmp) / "Streaming_History_Audio_2025_0.json"
            atomic_write.replace_text(sp_file, "[]")
            with mock.patch.object(
                importers,
                "_default_store_path",
                side_effect=store_config.ConfigError("bad config"),
            ):
                code, _, err = _run_cli(["spotify", "--input", str(sp_file)])
            self.assertEqual(code, importers.EXIT_ERROR)
            self.assertIn("bad config", err)

            with mock.patch.object(
                imp_pipeline,
                "deliver_to_store",
                side_effect=sqlite3.OperationalError("database is locked"),
            ):
                code2, _, err2 = _run_cli(
                    [
                        "spotify",
                        "--input",
                        str(sp_file),
                        "--store",
                        str(Path(tmp) / "s.sqlite3"),
                    ]
                )
            self.assertEqual(code2, importers.EXIT_ERROR)
            self.assertIn("database is locked", err2)


class EndToEndImportTest(unittest.TestCase):
    """End-to-end imports across all four sources into store and `--out`."""

    def test_all_four_sources_ingest_into_one_store_and_deduplicate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "listens.sqlite3"

            sp_file = root / "Streaming_History_Audio_2025_0.json"
            atomic_write.replace_text(
                sp_file,
                json.dumps(
                    [
                        {
                            "ts": "2025-03-10T10:00:00Z",
                            "ms_played": 180000,
                            "master_metadata_track_name": "Harbor Lights",
                            "master_metadata_album_artist_name": "Glass Harbor",
                            "master_metadata_album_album_name": "Tidepool",
                            "spotify_track_uri": "spotify:track:1a2b3c4d5e",
                        }
                    ]
                ),
            )
            lfm_file = root / "lastfm.json"
            atomic_write.replace_text(
                lfm_file,
                json.dumps(
                    {
                        "recenttracks": {
                            "track": [
                                {
                                    "artist": {"#text": "Static Meadow"},
                                    "name": "Copper Wire",
                                    "album": {"#text": "Field Notes"},
                                    "date": {"uts": "1741604400"},
                                }
                            ]
                        }
                    }
                ),
            )
            am_file = root / "Apple Music Play Activity.csv"
            atomic_write.replace_text(
                am_file,
                (
                    "Event Type,Event End Timestamp,Artist Name,Song Name,"
                    "Container Name,Media Duration In Milliseconds,"
                    "Play Duration Milliseconds\n"
                    "PLAY_END,2025-03-10T12:00:00Z,Northbound,Pine Needles,"
                    "Winter Roads,210000,205000\n"
                ),
            )
            ytm_file = root / "watch-history.json"
            atomic_write.replace_text(
                ytm_file,
                json.dumps(
                    [
                        {
                            "header": "YouTube Music",
                            "title": "Watched Velvet Horizon",
                            "titleUrl": "https://music.youtube.com/watch?v=abc123",
                            "subtitles": [{"name": "Amber Circuit - Topic"}],
                            "time": "2025-03-10T13:00:00Z",
                        }
                    ]
                ),
            )

            for args in (
                ["spotify", "--input", str(sp_file), "--store", str(db_path)],
                ["lastfm", "--input", str(lfm_file), "--store", str(db_path)],
                ["apple-music", "--input", str(am_file), "--store", str(db_path)],
                ["ytm", "--input", str(ytm_file), "--store", str(db_path)],
            ):
                code, out, err = _run_cli(args)
                self.assertEqual(code, importers.EXIT_OK, err)
                self.assertIn("1 accepted", out)

            # Re-importing Spotify produces 1 repeat, 0 accepted.
            code, out, _ = _run_cli(
                ["spotify", "--input", str(sp_file), "--store", str(db_path)]
            )
            self.assertEqual(code, importers.EXIT_OK)
            self.assertIn("0 accepted, 1 repeats", out)

            conn = store_db.open_readonly(db_path, timeout=5.0)
            assert conn is not None
            with contextlib.closing(conn):
                count = conn.execute("SELECT COUNT(*) FROM listens").fetchone()[0]
            self.assertEqual(count, 4)

    def test_out_dir_mode_and_partial_error_exit_code(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out_dir = root / "batches"
            bad_json = root / "bad.json"
            atomic_write.replace_text(bad_json, "{not valid json")
            code, out, _ = _run_cli(
                ["spotify", "--input", str(bad_json), "--out", str(out_dir)]
            )
            self.assertEqual(code, importers.EXIT_PARTIAL)
            self.assertIn("error:", out)

    def test_live_dispatcher_smoke_import_and_recap(self) -> None:
        """End-to-end subprocess smoke test: `listensmith.py import` -> `recap`."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "listens.sqlite3"
            sp_file = root / "Streaming_History_Audio_2025_0.json"
            atomic_write.replace_text(
                sp_file,
                json.dumps(
                    [
                        {
                            "ts": "2025-06-01T18:00:00Z",
                            "ms_played": 195000,
                            "master_metadata_track_name": "Lantern Drift",
                            "master_metadata_album_artist_name": "Silver Pine",
                            "master_metadata_album_album_name": "Dusk",
                        }
                    ]
                ),
            )
            env = {**os.environ, "HOME": tmp}
            imp_proc = bounded_run.run_bounded(
                [
                    sys.executable,
                    str(_DISPATCHER),
                    "import",
                    "spotify",
                    "--input",
                    str(sp_file),
                    "--store",
                    str(db_path),
                ],
                env=env,
                timeout=30,
            )
            self.assertEqual(imp_proc.returncode, 0, imp_proc.stderr)
            self.assertIn("1 accepted", imp_proc.stdout)

            recap_proc = bounded_run.run_bounded(
                [
                    sys.executable,
                    str(_DISPATCHER),
                    "recap",
                    "--store",
                    str(db_path),
                    "--year",
                    "2025",
                ],
                env=env,
                timeout=30,
            )
            self.assertEqual(recap_proc.returncode, 0, recap_proc.stderr)
            self.assertIn("Silver Pine", recap_proc.stdout)

    def test_lastfm_input_rejects_live_flags_and_strips_whitespace_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lfm_file = Path(tmp) / "recent.json"
            atomic_write.replace_text(lfm_file, "[]")
            for extra in (
                ["--from", "2025-01-01T00:00:00Z"],
                ["--to", "2025-01-02T00:00:00Z"],
                ["--state", str(Path(tmp) / "s.json")],
                ["--api-key", "k"],
            ):
                code, _, err = _run_cli(
                    ["lastfm", "--input", str(lfm_file), *extra, "--dry-run"]
                )
                self.assertEqual(code, importers.EXIT_ERROR)
                self.assertIn("cannot combine --input", err)

            empty = imp_pipeline.ParseOutcome("lastfm", (), {}, ())
            with (
                mock.patch.dict(os.environ, {"LASTFM_API_KEY": "env-key"}, clear=True),
                mock.patch.object(
                    imp_lastfm, "fetch_lastfm_history", return_value=empty
                ) as fetch_mock,
            ):
                code2, _, err2 = _run_cli(
                    ["lastfm", "--username", "demo", "--api-key", "   ", "--dry-run"]
                )
            self.assertEqual(code2, importers.EXIT_OK, err2)
            self.assertEqual(fetch_mock.call_args.kwargs["api_key"], "env-key")

    def test_next_out_index_ignores_non_ascii_digits_and_main_catches_value_error(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "out"
            out_dir.mkdir()
            atomic_write.replace_text(out_dir / "lastfm-import-00002.json", "{}\n")
            atomic_write.replace_text(out_dir / "lastfm-import-\u00b2.json", "{}\n")
            self.assertEqual(importers._next_out_index(out_dir, "lastfm"), 3)

        with mock.patch.object(
            importers, "_load_source", side_effect=ValueError("bad value")
        ):
            code, _, err = _run_cli(["ytm", "--input", "missing.json", "--dry-run"])
        self.assertEqual(code, importers.EXIT_ERROR)
        self.assertIn("bad value", err)

    def test_lastfm_resume_state_rejects_tampered_fields_and_zero_sleep_retries(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            bad_states: list[dict[str, object]] = [
                {"username": "demo", "next_page": True},
                {"username": "demo", "next_page": 0},
                {"username": "demo", "next_page": "2"},
                {"username": "demo", "next_page": 2, "date_from": True},
                {"username": "demo", "next_page": 2, "date_from": 100},
                {"username": "demo", "next_page": 2, "date_to": "bad"},
            ]
            for payload in bad_states:
                atomic_write.replace_text(state, json.dumps(payload))
                with self.assertRaises(imp_pipeline.InputError):
                    imp_lastfm._read_resume_state(state, "demo")
            atomic_write.replace_text(
                state, json.dumps({"username": "demo", "next_page": 3})
            )
            self.assertEqual(
                imp_lastfm._read_resume_state(state, "demo"), (3, None, None, True)
            )

        sleeps: list[float] = []
        dummy_key = "<dummy-key>"
        with self.assertRaises(imp_pipeline.InputError):
            imp_lastfm.fetch_lastfm_history(
                username="demo",
                api_key=dummy_key,
                sleep_s=0.0,
                fetcher=lambda _u, _t: (_ for _ in ()).throw(TimeoutError("timeout")),
                sleeper=sleeps.append,
            )
        self.assertEqual(sleeps, [])


if __name__ == "__main__":  # pragma: no cover - direct unittest entry point
    unittest.main()
