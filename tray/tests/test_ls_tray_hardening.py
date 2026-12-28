"""Regression tests for Stage 2 security, temp-file, timeout, and share-URL fixes.

Covers:
1. `ln-override` `--summary-file`: UTF-8 validation, LF preservation via binary mode,
   and temp-file cleanup when `handle.write()` fails.
2. `ACTION_SPECS` vs inner subprocess timeout budgets and `samples/page-app.json` sync.
3. UNC path refusal prior to `lstat()` and ancestor reparse-point checks across
   `store-validate`, `ln-override`, `ln-bulk`, `store-export`, and `store-import`.
4. `live_page_share_url` IPv4/IPv6 loopback, IPv4-mapped, unspecified, and
   `localhost`/`*.localhost` rejection.
"""

from __future__ import annotations

import io
import json
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

_TRAY_DIR = Path(__file__).resolve().parents[1]
if str(_TRAY_DIR) not in sys.path:
    sys.path.insert(0, str(_TRAY_DIR))

import tray  # noqa: E402, F401 - bootstraps src/ and shared libraries
import atomic_write  # noqa: E402 - on sys.path via tray
import ls_tray_actions  # noqa: E402 - module under test
import ls_tray_check  # noqa: E402 - module under test
import ls_tray_config  # noqa: E402 - module under test
import ls_tray_linernotes  # noqa: E402 - module under test
import ls_tray_relay  # noqa: E402 - module under test
import ls_tray_services  # noqa: E402 - module under test
import ls_tray_store_edit  # noqa: E402 - module under test


def _write_req(tmp: Path, payload: object) -> Path:
    """Write a JSON request file under *tmp* and return its path."""
    req_path = tmp / "req.json"
    atomic_write.replace_text(req_path, json.dumps(payload))
    return req_path


def _ok_runner(cmd: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    """Minimal fake runner returning healthy JSON for status/override calls."""
    del timeout
    role = cmd[2] if len(cmd) > 2 else ""
    sub = cmd[3] if len(cmd) > 3 else ""
    if role == "windows" and sub == "status":
        body: dict[str, object] = {
            "status_file_present": True,
            "running": True,
            "task_state": "running",
            "unknown_players": [],
        }
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(body), stderr="")
    if sub == "status":
        body = {"format": 1, "tool": role, "rows": [["task", "running"]]}
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(body), stderr="")
    return subprocess.CompletedProcess(cmd, 0, stdout="ok\n", stderr="")


class TestSummaryFileHardening(unittest.TestCase):
    """Regression tests for `ln-override` `--summary-file` encoding and cleanup."""

    def setUp(self) -> None:
        """Create isolated temp data directory."""
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.data_dir = self.tmp / "tray-data"
        self.data_dir.mkdir(parents=True, exist_ok=True)

    def test_summary_file_preserves_lf_bytes_on_all_platforms(self) -> None:
        """ln-override writes UTF-8 LF bytes in binary mode and removes the temp file."""
        captured_bytes: list[tuple[Path, bytes]] = []

        def _capture_run(
            cmd: list[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            for arg in cmd:
                if arg.startswith("--summary-file="):
                    p = Path(arg.split("=", 1)[1])
                    captured_bytes.append((p, p.read_bytes()))
            return _ok_runner(cmd, timeout)

        reply = ls_tray_linernotes.handle_ln_override(
            {"artist": "Band", "summary": "First line\nSecond line\n"},
            data_dir=self.data_dir,
            interpreter=sys.executable,
            run=_capture_run,
            now_fn=None,
        )
        self.assertEqual(reply["schema"], 1)
        self.assertEqual(len(captured_bytes), 1)
        temp_path, raw = captured_bytes[0]
        self.assertEqual(raw, b"First line\nSecond line\n")
        self.assertNotIn(b"\r\n", raw)
        self.assertFalse(temp_path.exists())

    def test_summary_file_rejects_unencodable_surrogate_before_creating_file(
        self,
    ) -> None:
        """Lone surrogates raise LinernotesActionError without leaving any temp file."""
        with self.assertRaises(ls_tray_linernotes.LinernotesActionError):
            ls_tray_linernotes.handle_ln_override(
                {"artist": "Band", "summary": "bad \ud800 text"},
                data_dir=self.data_dir,
                interpreter=sys.executable,
                run=_ok_runner,
                now_fn=None,
            )
        self.assertEqual(list(self.data_dir.glob("ln-summary-*.txt")), [])

    def test_summary_file_cleaned_up_when_write_raises(self) -> None:
        """If handle.write raises after creation, finally still unlinks the temp file."""
        created: list[Path] = []

        class _FailingHandle:
            def __init__(self, target: Path) -> None:
                self.name = str(target)
                target.write_bytes(b"")
                created.append(target)

            def __enter__(self) -> _FailingHandle:
                return self

            def __exit__(self, *args: object) -> None:
                del args

            def write(self, data: bytes) -> int:
                del data
                raise OSError("simulated disk full")

        def _failing_ntf(**kwargs: object) -> _FailingHandle:
            del kwargs
            return _FailingHandle(self.data_dir / "ln-summary-fail.txt")

        with mock.patch.object(
            ls_tray_linernotes.tempfile, "NamedTemporaryFile", side_effect=_failing_ntf
        ):
            with self.assertRaises(OSError):
                ls_tray_linernotes.handle_ln_override(
                    {"artist": "Band", "summary": "will fail on write"},
                    data_dir=self.data_dir,
                    interpreter=sys.executable,
                    run=_ok_runner,
                    now_fn=None,
                )

        self.assertEqual(len(created), 1)
        self.assertFalse(created[0].exists())


class TestTimeoutBudgetsAndSampleSync(unittest.TestCase):
    """Verify every ACTION_SPECS timeout exceeds its inner subprocess timeout sum."""

    def test_sample_page_app_matches_action_specs_timeouts_and_cancelable(self) -> None:
        """samples/page-app.json matches ACTION_SPECS on action names, timeouts, and cancelable."""
        sample_path = _TRAY_DIR / "samples" / "page-app.json"
        page_app = json.loads(sample_path.read_text(encoding="utf-8"))
        actions = page_app["actions"]
        self.assertEqual(set(actions), set(ls_tray_config.ACTION_SPECS))
        for name, (timeout_s, cancelable) in ls_tray_config.ACTION_SPECS.items():
            self.assertEqual(actions[name]["timeout_seconds"], timeout_s, name)
            self.assertEqual(actions[name]["cancelable"], cancelable, name)

    def test_every_action_host_timeout_exceeds_inner_timeout_sum_with_margin(
        self,
    ) -> None:
        """sum(inner timeouts) + margin <= ACTION_SPECS timeout for every pinned action."""
        poll_all = 4 * ls_tray_check.STATUS_TIMEOUT_S
        inner_budgets: dict[str, float] = {
            "now-playing": 3 * ls_tray_relay.NOW_PLAYING_TIMEOUT_S,
            "lyrics-offset": ls_tray_relay.POST_TIMEOUT_S,
            "lyrics-never-search": ls_tray_relay.POST_TIMEOUT_S,
            "get-state": poll_all,
            "allow-player": poll_all,
            "ignore-player": poll_all,
            "remove-player": poll_all,
            "save-device": poll_all,
            "service-action": ls_tray_services.INSTALL_TIMEOUT_S + poll_all,
            "store-export": ls_tray_actions.EXPORT_TIMEOUT_S,
            "store-import": ls_tray_actions.IMPORT_TIMEOUT_S + poll_all,
            "run-recap": ls_tray_actions.RECAP_TIMEOUT_S,
            "store-recent": 2 * ls_tray_store_edit.STORE_EDIT_TIMEOUT_S,
            "store-amend": ls_tray_store_edit.STORE_EDIT_TIMEOUT_S,
            "store-ignore": ls_tray_store_edit.STORE_EDIT_TIMEOUT_S,
            "store-undo": ls_tray_store_edit.STORE_EDIT_TIMEOUT_S,
            "store-validate": ls_tray_store_edit.VALIDATE_TIMEOUT_S,
            "ln-review": ls_tray_linernotes.QUERY_TIMEOUT_S,
            "ln-override": ls_tray_linernotes.OVERRIDE_TIMEOUT_S + poll_all,
            "ln-bulk": ls_tray_linernotes.BULK_TIMEOUT_S + poll_all,
            "ln-watch-once": ls_tray_linernotes.WATCH_ONCE_TIMEOUT_S + poll_all,
            "ln-fetch": ls_tray_linernotes.FETCH_TIMEOUT_S + poll_all,
            "ln-list": ls_tray_linernotes.QUERY_TIMEOUT_S,
            "ln-show": ls_tray_linernotes.QUERY_TIMEOUT_S,
        }
        self.assertEqual(set(inner_budgets), set(ls_tray_config.ACTION_SPECS))
        for name, inner_sum in inner_budgets.items():
            host_timeout, _ = ls_tray_config.ACTION_SPECS[name]
            self.assertLessEqual(
                inner_sum + 4.0,
                host_timeout,
                f"{name}: inner={inner_sum}s, host={host_timeout}s",
            )


class TestPathHardening(unittest.TestCase):
    """Regression tests for UNC refusal before lstat() and ancestor reparse checks."""

    def setUp(self) -> None:
        """Create isolated temp dirs and a nested directory/file pair."""
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = self.tmp / "home"
        self.data_dir = self.tmp / "tray-data"
        self.home.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.ancestor = self.tmp / "ancestor"
        self.nested_dir = self.ancestor / "nested"
        self.nested_dir.mkdir(parents=True)
        self.nested_file = self.nested_dir / "item.json"
        self.nested_file.write_text("{}", encoding="utf-8", newline="\n")

    def _call(self, action: str, payload: dict[str, object]) -> tuple[int, str]:
        """Run one action and return `(exit_code, stderr)`."""
        err = io.StringIO()
        code = ls_tray_actions.run_action(
            _write_req(self.tmp, payload),
            explicit_action=action,
            home=self.home,
            data_dir=self.data_dir,
            out=io.StringIO(),
            err=err,
            run=_ok_runner,
        )
        return code, err.getvalue()

    def test_unc_paths_refused_before_lstat_across_all_path_actions(self) -> None:
        """All 6 path inputs reject \\\\ and // UNC paths without ever calling lstat()."""
        cases: list[tuple[str, str, dict[str, object]]] = [
            ("store-validate", "path", {}),
            ("ln-override", "photo", {"artist": "Band"}),
            ("ln-override", "image", {"cover_key": "k"}),
            ("ln-bulk", "albums_dir", {}),
            ("store-export", "parent_dir", {}),
            ("store-import", "input_dir", {}),
        ]
        orig_lstat = Path.lstat
        for unc in (r"\\example-host\share\item", "//example-host/share/item"):
            for action, key, extra in cases:
                req_path = _write_req(self.tmp, {**extra, key: unc})
                err = io.StringIO()

                def _forbid_lstat(path: Path, allowed: Path = req_path) -> object:
                    if path == allowed:
                        return orig_lstat(path)
                    raise AssertionError(f"lstat must not run on UNC path: {path}")

                with mock.patch.object(
                    Path, "lstat", autospec=True, side_effect=_forbid_lstat
                ):
                    code = ls_tray_actions.run_action(
                        req_path,
                        explicit_action=action,
                        home=self.home,
                        data_dir=self.data_dir,
                        out=io.StringIO(),
                        err=err,
                        run=_ok_runner,
                    )
                self.assertEqual(code, 2, f"{action}.{key} accepted {unc}")

    def test_ancestor_reparse_point_refused_across_all_path_actions(self) -> None:
        """All 6 path inputs reject paths whose ancestor directory is a reparse point."""
        orig_lstat = Path.lstat

        def _ancestor_reparse(path: Path) -> object:
            if path == self.ancestor:
                return types.SimpleNamespace(
                    st_mode=stat.S_IFDIR,
                    st_file_attributes=atomic_write.REPARSE_POINT,
                )
            return orig_lstat(path)

        cases: list[tuple[str, dict[str, object]]] = [
            ("store-validate", {"path": str(self.nested_file)}),
            ("ln-override", {"artist": "Band", "photo": str(self.nested_file)}),
            ("ln-override", {"cover_key": "k", "image": str(self.nested_file)}),
            ("ln-bulk", {"albums_dir": str(self.nested_dir)}),
            ("store-export", {"parent_dir": str(self.nested_dir)}),
            ("store-import", {"input_dir": str(self.nested_dir)}),
        ]
        with mock.patch.object(
            Path, "lstat", autospec=True, side_effect=_ancestor_reparse
        ):
            for action, payload in cases:
                code, err = self._call(action, payload)
                self.assertEqual(code, 2, f"{action} accepted ancestor reparse point")
                self.assertIn("reparse point", err)

    def test_has_link_component_stops_before_filesystem_root(self) -> None:
        """has_link_component does not call lstat on the filesystem root itself."""
        root = Path(self.tmp.anchor)
        with mock.patch.object(
            Path, "lstat", autospec=True, side_effect=AssertionError("root lstat")
        ):
            self.assertFalse(ls_tray_config.has_link_component(root))


class TestLivePageShareUrlHardening(unittest.TestCase):
    """Regression tests for `live_page_share_url` IP and DNS host filtering."""

    def _poll_with(self, *urls: str) -> ls_tray_check.ServicePoll:
        """Build a relay `ServicePoll` with `('page', url)` rows."""
        return ls_tray_check.ServicePoll(
            "relay", 0, {"rows": [["page", url] for url in urls]}, None
        )

    def test_rejects_loopback_unspecified_mapped_and_localhost_variants(self) -> None:
        """Rejects IPv4/IPv6 loopback, mapped loopback/unspecified, unspecified, and localhost."""
        rejected = (
            "http://127.0.0.1:47832/",
            "http://127.0.0.2:47832/",
            "http://[::1]:47832/",
            "http://[0:0:0:0:0:0:0:1]:47832/",
            "http://[::ffff:127.0.0.1]:47832/",
            "http://[::ffff:0.0.0.0]:47832/",
            "http://0.0.0.0:47832/",
            "http://[::]:47832/",
            "http://localhost:47832/",
            "http://localhost.:47832/",
            "http://sub.localhost:47832/",
            "http://sub.localhost.:47832/",
            "http:///no-host",
            "http://...:47832/",
        )
        self.assertIsNone(ls_tray_relay.live_page_share_url(self._poll_with(*rejected)))

    def test_accepts_non_loopback_ipv4_mapped_and_dns_hosts(self) -> None:
        """Accepts non-loopback IPv4, IPv4-mapped IPv6, and regular DNS hosts."""
        for accepted in (
            "http://192.0.2.10:47832/",
            "http://[::ffff:192.0.2.10]:47832/",
            "https://music.example.test:47832/",
        ):
            self.assertEqual(
                ls_tray_relay.live_page_share_url(
                    self._poll_with("http://127.0.0.2:47832/", accepted)
                ),
                accepted,
            )


if __name__ == "__main__":  # pragma: no cover - direct test invocation
    unittest.main()
