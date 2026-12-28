"""CLI and dispatcher smoke tests for `studio.py`."""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_ROLE_DIR = Path(__file__).resolve().parents[1]
if str(_ROLE_DIR) not in sys.path:
    sys.path.insert(0, str(_ROLE_DIR))

import studio  # noqa: E402
import store_libs  # noqa: E402

sys.path.append(
    str(store_libs.root_library("bounded_run", Path(store_libs.__file__).resolve()))
)
import bounded_run  # noqa: E402 - import follows sys.path bootstrap above

_DISPATCHER = _ROLE_DIR.parent / "listensmith.py"


def _run_cli(argv: list[str]) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = studio.main(argv, prog="python listensmith.py studio")
    return code, out.getvalue(), err.getvalue()


class StudioCliTest(unittest.TestCase):
    """CLI argument checks, `open`, `serve`, and dispatcher smoke test."""

    def test_open_print_only_and_browser_launch(self) -> None:
        code, out, _ = _run_cli(["open", "--port", "47833", "--print-only"])
        self.assertEqual(code, studio.EXIT_OK)
        self.assertEqual(out.strip(), "http://127.0.0.1:47833/")

        with mock.patch.object(studio.webbrowser, "open", return_value=True) as opened:
            code2, out2, _ = _run_cli(["open", "--port", "47834"])
        self.assertEqual(code2, studio.EXIT_OK)
        self.assertEqual(out2.strip(), "http://127.0.0.1:47834/")
        opened.assert_called_once_with("http://127.0.0.1:47834/")

    def test_rejects_out_of_range_port(self) -> None:
        code, _, err = _run_cli(["open", "--port", "0", "--print-only"])
        self.assertEqual(code, studio.EXIT_ERROR)
        self.assertIn("--port must be between", err)

        code2, _, err2 = _run_cli(["serve", "--port", "70000"])
        self.assertEqual(code2, studio.EXIT_ERROR)
        self.assertIn("--port must be between", err2)

    def test_serve_invokes_server_and_handles_os_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            cfg_dir = Path(tmp) / "cfg"
            with mock.patch.object(
                studio, "_serve_forever", return_value=studio.EXIT_OK
            ) as served:
                code, _, _ = _run_cli(
                    [
                        "serve",
                        "--port",
                        "47833",
                        "--store",
                        str(db_path),
                        "--config-dir",
                        str(cfg_dir),
                    ]
                )
            self.assertEqual(code, studio.EXIT_OK)
            served.assert_called_once_with(db_path, 47833, cfg_dir)

            with mock.patch.object(
                studio, "_serve_forever", side_effect=OSError("address in use")
            ):
                code_err, _, err = _run_cli(
                    [
                        "serve",
                        "--port",
                        "47833",
                        "--store",
                        str(db_path),
                        "--config-dir",
                        str(cfg_dir),
                    ]
                )
            self.assertEqual(code_err, studio.EXIT_ERROR)
            self.assertIn("address in use", err)

    def test_live_dispatcher_smoke_open_print_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = bounded_run.run_bounded(
                [
                    sys.executable,
                    str(_DISPATCHER),
                    "studio",
                    "open",
                    "--port",
                    "47833",
                    "--print-only",
                ],
                env={**os.environ, "HOME": tmp},
                timeout=30,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout.strip(), "http://127.0.0.1:47833/")

    def test_init_text_json_and_os_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "listens.sqlite3"
            cfg_dir = root / "cfg"
            code, out, err = _run_cli(
                ["init", "--store", str(db_path), "--config-dir", str(cfg_dir)]
            )
            self.assertEqual(code, studio.EXIT_OK, err)
            self.assertIn("Listensmith Setup", out)

            code_j, out_j, _ = _run_cli(
                [
                    "init",
                    "--store",
                    str(db_path),
                    "--config-dir",
                    str(cfg_dir),
                    "--format",
                    "json",
                ]
            )
            self.assertEqual(code_j, studio.EXIT_OK)
            self.assertTrue(json.loads(out_j)["status"]["ready"])

            with mock.patch.object(
                studio.st_setup, "run_init", side_effect=OSError("disk full")
            ):
                code_err, _, err_msg = _run_cli(
                    ["init", "--store", str(db_path), "--config-dir", str(cfg_dir)]
                )
            self.assertEqual(code_err, studio.EXIT_ERROR)
            self.assertIn("disk full", err_msg)

    def test_init_and_serve_handle_value_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "listens.sqlite3"
            cfg_dir = root / "cfg"
            with mock.patch.object(
                studio.st_setup,
                "run_init",
                side_effect=ValueError("correction amend must be a JSON object"),
            ):
                code_init, _, err_init = _run_cli(
                    ["init", "--store", str(db_path), "--config-dir", str(cfg_dir)]
                )
            self.assertEqual(code_init, studio.EXIT_ERROR)
            self.assertIn("correction amend", err_init)

            with mock.patch.object(
                studio,
                "_serve_forever",
                side_effect=ValueError("correction amend must be a JSON object"),
            ):
                code_srv, _, err_srv = _run_cli(
                    [
                        "serve",
                        "--port",
                        "47833",
                        "--store",
                        str(db_path),
                        "--config-dir",
                        str(cfg_dir),
                    ]
                )
            self.assertEqual(code_srv, studio.EXIT_ERROR)
            self.assertIn("correction amend", err_srv)


if __name__ == "__main__":  # pragma: no cover - direct unittest entry point
    unittest.main()
