"""CLI and dispatcher smoke tests for `compare.py`."""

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

import compare  # noqa: E402
import cmp_card  # noqa: E402
import cmp_types  # noqa: E402
import contract  # noqa: E402
import store_config  # noqa: E402
import store_db  # noqa: E402
import store_ingest  # noqa: E402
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
        code = compare.main(argv, prog="python listensmith.py compare")
    return code, out.getvalue(), err.getvalue()


def _seed_store(db_path: Path) -> None:
    record: dict[str, object] = {
        "listen_type": "import",
        "payload": [
            {
                "listened_at": 1742041800,
                "track_metadata": {
                    "artist_name": "Glass Harbor",
                    "track_name": "Harbor Lights",
                    "release_name": "Tidepool",
                    "additional_info": {
                        "submission_client": "listensmith_import_spotify",
                        "submission_client_version": "0.1.0",
                    },
                },
            },
            {
                "listened_at": 1742042000,
                "track_metadata": {
                    "artist_name": "Northbound",
                    "track_name": "Pine Needles",
                    "release_name": "Winter Roads",
                    "additional_info": {
                        "submission_client": "listensmith_import_spotify",
                        "submission_client_version": "0.1.0",
                    },
                },
            },
        ],
    }
    body = json.dumps(record).encode("utf-8")
    with contextlib.closing(store_db.open_store(db_path)) as conn:
        store_ingest.ingest_decoded(
            conn, body, record, now=1742050000, registry=contract.load_registry()
        )


class CompareCliTest(unittest.TestCase):
    """CLI tests for export, match, collage, receipt, and dispatcher smoke."""

    def test_export_and_match_text_json_html(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "listens.sqlite3"
            _seed_store(db_path)
            card_path = root / "out" / "my-card.json"

            code, out, err = _run_cli(
                [
                    "export",
                    "--store",
                    str(db_path),
                    "--label",
                    "Listener A",
                    "--out",
                    str(card_path),
                ]
            )
            self.assertEqual(code, compare.EXIT_OK, err)
            self.assertEqual(out, "")
            self.assertTrue(card_path.is_file())

            c_md, o_md, _ = _run_cli(
                ["match", "--store", str(db_path), "--right", str(card_path)]
            )
            self.assertEqual(c_md, compare.EXIT_OK)
            self.assertIn("100.0%", o_md)

            c_json, o_json, _ = _run_cli(
                [
                    "match",
                    "--store",
                    str(db_path),
                    "--right",
                    str(card_path),
                    "--format",
                    "json",
                ]
            )
            self.assertEqual(c_json, compare.EXIT_OK)
            self.assertEqual(json.loads(o_json)["tier"], "Super")

            c_html, o_html, _ = _run_cli(
                [
                    "match",
                    "--store",
                    str(db_path),
                    "--right",
                    str(card_path),
                    "--format",
                    "html",
                ]
            )
            self.assertEqual(c_html, compare.EXIT_OK)
            self.assertIn("<!DOCTYPE html>", o_html)

    def test_match_lastfm_and_listenbrainz_specs_and_missing_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            _seed_store(db_path)

            with mock.patch.dict(os.environ, {}, clear=True):
                c_nokey, _, e_nokey = _run_cli(
                    ["match", "--store", str(db_path), "--right", "lastfm:demo"]
                )
            self.assertEqual(c_nokey, compare.EXIT_ERROR)
            self.assertIn("--api-key", e_nokey)

            fake_card = cmp_types.TasteCard(
                label="lastfm:demo",
                total_plays=5,
                artists=(cmp_types.CardArtist("Glass Harbor", 5),),
                albums=(),
                tracks=(),
            )
            with mock.patch.object(
                cmp_card, "fetch_lastfm_taste_card", return_value=fake_card
            ):
                c_lfm, o_lfm, _ = _run_cli(
                    [
                        "match",
                        "--store",
                        str(db_path),
                        "--right",
                        "lastfm:demo",
                        "--api-key",
                        "fake",
                    ]
                )
            self.assertEqual(c_lfm, compare.EXIT_OK)
            self.assertIn("Glass Harbor", o_lfm)

            with mock.patch.object(
                cmp_card, "fetch_listenbrainz_taste_card", return_value=fake_card
            ):
                c_lb, o_lb, _ = _run_cli(
                    [
                        "match",
                        "--store",
                        str(db_path),
                        "--right",
                        "listenbrainz:demo",
                    ]
                )
            self.assertEqual(c_lb, compare.EXIT_OK)
            self.assertIn("Glass Harbor", o_lb)

    def test_collage_and_receipt_from_store_and_card(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "listens.sqlite3"
            _seed_store(db_path)
            card_path = root / "card.json"
            _run_cli(["export", "--store", str(db_path), "--out", str(card_path)])

            c1, o1, _ = _run_cli(["collage", "--store", str(db_path), "--grid", "3"])
            self.assertEqual(c1, compare.EXIT_OK)
            self.assertIn("<svg", o1)

            c2, o2, _ = _run_cli(["receipt", "--card", str(card_path), "--top", "5"])
            self.assertEqual(c2, compare.EXIT_OK)
            self.assertIn("LISTENSMITH RECEIPT", o2)

    def test_error_on_missing_store_config_or_sqlite_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code, _, err = _run_cli(
                ["export", "--store", str(Path(tmp) / "missing.sqlite3")]
            )
            self.assertEqual(code, compare.EXIT_ERROR)
            self.assertIn("ERROR:", err)

            with mock.patch.object(
                compare,
                "_default_store_path",
                side_effect=store_config.ConfigError("bad cfg"),
            ):
                c_cfg, _, e_cfg = _run_cli(["export"])
            self.assertEqual(c_cfg, compare.EXIT_ERROR)
            self.assertIn("bad cfg", e_cfg)

            with mock.patch.object(
                cmp_card,
                "build_taste_card_from_store",
                side_effect=sqlite3.OperationalError("locked"),
            ):
                c_sql, _, e_sql = _run_cli(
                    ["export", "--store", str(Path(tmp) / "s.sqlite3")]
                )
            self.assertEqual(c_sql, compare.EXIT_ERROR)
            self.assertIn("locked", e_sql)

    def test_live_dispatcher_smoke_collage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "listens.sqlite3"
            _seed_store(db_path)
            proc = bounded_run.run_bounded(
                [
                    sys.executable,
                    str(_DISPATCHER),
                    "compare",
                    "collage",
                    "--store",
                    str(db_path),
                    "--grid",
                    "3",
                ],
                env={**os.environ, "HOME": tmp},
                timeout=30,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("<svg", proc.stdout)

    def test_match_strips_whitespace_api_key_before_env_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            _seed_store(db_path)
            fake_card = cmp_card.build_taste_card_from_store(db_path, label="Friend")
            expected = "placeholder-key"
            with (
                mock.patch.dict(os.environ, {"LASTFM_API_KEY": expected}, clear=True),
                mock.patch.object(
                    cmp_card, "fetch_lastfm_taste_card", return_value=fake_card
                ) as fetch_mock,
            ):
                code, _, err = _run_cli(
                    [
                        "match",
                        "--store",
                        str(db_path),
                        "--right",
                        "lastfm:friend",
                        "--api-key",
                        "   ",
                    ]
                )
            self.assertEqual(code, compare.EXIT_OK, err)
            fetch_mock.assert_called_once_with("friend", api_key=expected)


if __name__ == "__main__":  # pragma: no cover - direct unittest entry point
    unittest.main()
