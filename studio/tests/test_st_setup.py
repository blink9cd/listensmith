"""Unit and router tests for `st_setup` (Phase 5 guided setup & doctor)."""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

_SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import st_libs  # noqa: E402, F401 - bootstraps sibling roles and shared libraries
import st_server  # noqa: E402
import st_setup  # noqa: E402


class StudioSetupTest(unittest.TestCase):
    """Setup inspection, idempotent init, player detection, and Studio routes."""

    def test_inspect_init_idempotency_and_player_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "data" / "listens.sqlite3"
            cfg_dir = root / "config"
            apps_dir = root / "Apps"
            (apps_dir / "Spotify.app").mkdir(parents=True)
            (apps_dir / "Music.app").mkdir(parents=True)

            before = st_setup.inspect_setup(db_path, cfg_dir, apps_dirs=(apps_dir,))
            self.assertFalse(before.ready)
            self.assertFalse(before.store_exists)
            self.assertFalse(before.token_exists)
            by_id = {p.id: p.installed for p in before.players}
            self.assertTrue(by_id["spotify"])
            self.assertTrue(by_id["apple_music"])
            self.assertFalse(by_id["podcasts"])
            self.assertIn("missing", st_setup.format_setup_markdown(before))

            first = st_setup.run_init(db_path, cfg_dir, apps_dirs=(apps_dir,))
            self.assertTrue(first.store_created)
            self.assertTrue(first.token_created)
            self.assertTrue(first.status.ready)
            token_val = (cfg_dir / "token").read_text(encoding="ascii").strip()
            self.assertEqual(len(token_val), 64)
            self.assertIn("created", st_setup.format_setup_markdown(first))

            # Second init is idempotent and preserves the existing token.
            second = st_setup.run_init(db_path, cfg_dir, apps_dirs=(apps_dir,))
            self.assertFalse(second.store_created)
            self.assertFalse(second.token_created)
            self.assertEqual(
                (cfg_dir / "token").read_text(encoding="ascii").strip(), token_val
            )
            self.assertIn("already present", st_setup.format_setup_markdown(second))
            self.assertTrue(second.to_dict()["status"])

            # Corrupt store reports store_exists=True with store_error and ready=False.
            bad_db = root / "corrupt.sqlite3"
            bad_db.write_bytes(b"not a db")
            bad_status = st_setup.inspect_setup(bad_db, cfg_dir, apps_dirs=())
            self.assertTrue(bad_status.store_exists)
            self.assertIsNotNone(bad_status.store_error)
            self.assertFalse(bad_status.ready)
            self.assertIn("error", st_setup.format_setup_markdown(bad_status))

            # InitResult with store_error surfaces the error instead of "0 plays".
            err_init = st_setup.InitResult(
                store_created=False, token_created=False, status=bad_status
            )
            err_init_md = st_setup.format_setup_markdown(err_init)
            self.assertIn(
                f"- **Store initialized:** error ({bad_status.store_error})",
                err_init_md,
            )
            self.assertNotIn("0 plays", err_init_md)

    def test_studio_setup_http_routes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "listens.sqlite3"
            st = st_server.dispatch(db_path, method="GET", target="/api/setup/status")
            self.assertEqual(st.status, 200)
            self.assertFalse(json.loads(st.body)["store_exists"])

            init_res = st_server.dispatch(
                db_path, method="POST", target="/api/setup/init", body=b"{}"
            )
            self.assertEqual(init_res.status, 200)
            self.assertTrue(json.loads(init_res.body)["status"]["ready"])

            # Explicit config_dir (e.g. ~/.config/listensmith) is respected via store_token.
            custom_cfg = root / "real_cfg"
            custom_cfg.mkdir()
            tok_file = custom_cfg / "token"
            tok_file.write_bytes(b"a" * 64 + b"\n")
            tok_file.chmod(0o600)
            st_custom = st_server.dispatch(
                db_path,
                method="GET",
                target="/api/setup/status",
                config_dir=custom_cfg,
            )
            self.assertTrue(json.loads(st_custom.body)["token_exists"])

            # Invalid token content is rejected by store_token.read_token.
            tok_file.write_bytes(b"not-a-valid-token\n")
            st_bad_tok = st_server.dispatch(
                db_path,
                method="GET",
                target="/api/setup/status",
                config_dir=custom_cfg,
            )
            self.assertFalse(json.loads(st_bad_tok.body)["token_exists"])

            # POST /api/setup/init surfaces TokenError as 400 and OSError as 500.
            bad_init = st_server.dispatch(
                db_path,
                method="POST",
                target="/api/setup/init",
                config_dir=custom_cfg,
                body=b"{}",
            )
            self.assertEqual(bad_init.status, 400)
            self.assertIn("error", json.loads(bad_init.body))

            os_err_init = st_server.dispatch(
                root / "corrupt_init.sqlite3",
                method="POST",
                target="/api/setup/init",
                config_dir=root / "fresh_cfg",
                body=b"{}",
            )
            self.assertEqual(os_err_init.status, 200)
            bad_dir_db = root / "as_dir"
            bad_dir_db.mkdir()
            err_500 = st_server.dispatch(
                bad_dir_db,
                method="POST",
                target="/api/setup/init",
                config_dir=root / "fresh_cfg2",
                body=b"{}",
            )
            self.assertEqual(err_500.status, 500)
            self.assertIn("error", json.loads(err_500.body))

    def test_inspect_setup_handles_corrupt_correction_amend(self) -> None:
        for bad_amend in ("[1,2]", "{bad"):
            with self.subTest(amend=bad_amend), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                db_path = root / "listens.sqlite3"
                cfg_dir = root / "cfg"
                st_setup.run_init(db_path, cfg_dir, apps_dirs=())
                conn = sqlite3.connect(db_path)
                try:
                    conn.execute(
                        "INSERT INTO corrections (id, submission_client, play_id, kind, amend, made_at) "
                        "VALUES ('c1', 'scrobbler', 'p1', 'amend', ?, 1)",
                        (bad_amend,),
                    )
                    conn.commit()
                finally:
                    conn.close()
                status = st_setup.inspect_setup(db_path, cfg_dir, apps_dirs=())
                self.assertTrue(status.store_exists)
                self.assertIsNotNone(status.store_error)
                self.assertFalse(status.ready)


if __name__ == "__main__":  # pragma: no cover - direct unittest entry point
    unittest.main()
