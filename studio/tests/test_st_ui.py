"""Regression tests for Studio security guards, bridge env logic, and UI/ARIA."""

from __future__ import annotations

import email.message
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

import st_libs  # noqa: E402, F401 - bootstraps sibling roles and shared libraries
import st_api  # noqa: E402
import st_server  # noqa: E402
import st_ui  # noqa: E402


class StudioSecurityAndBridgeTest(unittest.TestCase):
    """Covers H3, H4, M5, M6, and L1 header/CSP/bridge guarantees."""

    def test_csp_disallows_inline_scripts_and_serves_studio_js(self) -> None:
        self.assertIn("script-src 'self'", st_server._DEFAULT_CSP)
        self.assertNotIn("script-src 'self' 'unsafe-inline'", st_server._DEFAULT_CSP)
        html_doc = st_ui.render_studio_html("1.0.0")
        self.assertIn('<script src="/studio.js" defer></script>', html_doc)
        self.assertNotIn("<script>", html_doc)

    def test_header_multiplicity_and_sec_fetch_site_validation(self) -> None:
        # Allowed single Host, Origin, and Sec-Fetch-Site in {same-origin, none}.
        self.assertIsNone(
            st_server._validate_header_values(
                hosts=["127.0.0.1:47833"],
                origins=["http://127.0.0.1:47833"],
                sec_fetch_sites=["same-origin"],
                bound_port=47833,
            )
        )
        self.assertIsNone(
            st_server._validate_header_values(
                hosts=["localhost:47833"],
                origins=[],
                sec_fetch_sites=["none"],
                bound_port=47833,
            )
        )
        # Missing or duplicate Host header -> 403.
        for bad_hosts in ([], ["127.0.0.1:47833", "127.0.0.1:47833"]):
            reply = st_server._validate_header_values(
                hosts=bad_hosts,
                origins=[],
                sec_fetch_sites=[],
                bound_port=47833,
            )
            assert reply is not None
            self.assertEqual(reply.status, 403)
        # Duplicate Origin header -> 403.
        dup_origin = st_server._validate_header_values(
            hosts=["127.0.0.1:47833"],
            origins=["http://127.0.0.1:47833", "http://127.0.0.1:47833"],
            sec_fetch_sites=[],
            bound_port=47833,
        )
        assert dup_origin is not None
        self.assertEqual(dup_origin.status, 403)
        # Any Sec-Fetch-Site outside {same-origin, none} -> 403 (including same-site).
        for bad_sfs in (["same-site"], ["cross-site"], ["same-origin", "same-site"]):
            reply = st_server._validate_header_values(
                hosts=["127.0.0.1:47833"],
                origins=[],
                sec_fetch_sites=bad_sfs,
                bound_port=47833,
            )
            assert reply is not None
            self.assertEqual(reply.status, 403)
        # When bound_port is None, empty hosts is permitted (pure unit-test dispatch).
        self.assertIsNone(
            st_server._validate_header_values(
                hosts=[],
                origins=[],
                sec_fetch_sites=[],
                bound_port=None,
            )
        )

    def test_bridge_does_not_fail_on_partial_lastfm_env_when_using_listenbrainz(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            sp_bytes = json.dumps(
                [
                    {
                        "ts": "2025-03-15T10:00:00Z",
                        "ms_played": 180000,
                        "master_metadata_track_name": "Harbor Lights",
                        "master_metadata_album_artist_name": "Glass Harbor",
                    }
                ]
            ).encode("utf-8")
            st_api.handle_import_upload(
                db_path, source="spotify", filename="a.json", raw_bytes=sp_bytes
            )

            # (1) Partial LASTFM_API_KEY in env + explicit lb_token -> LB-only succeeds.
            with mock.patch.dict(
                os.environ,
                {"LASTFM_API_KEY": "only-key"},
                clear=True,
            ):
                res = st_api.handle_lastfm_bridge(
                    db_path, {"lb_token": "tok", "dry_run": True}
                )
                self.assertEqual(res.status, 200)
                targets = res.body["targets"]
                assert isinstance(targets, list)
                self.assertEqual(len(targets), 1)
                self.assertEqual(targets[0]["target"], "listenbrainz")

            # (2) All three LASTFM_* env vars set + lb_token -> both targets active.
            with mock.patch.dict(
                os.environ,
                {
                    "LASTFM_API_KEY": "k",
                    "LASTFM_API_SECRET": "s",
                    "LASTFM_SESSION_KEY": "sk",
                },
                clear=True,
            ):
                both = st_api.handle_lastfm_bridge(
                    db_path, {"lb_token": "tok", "dry_run": True}
                )
                self.assertEqual(both.status, 200)
                targets = both.body["targets"]
                assert isinstance(targets, list)
                self.assertEqual(len(targets), 2)

            # (3) Explicit partial Last.fm field + lb_token -> still errors 400.
            with mock.patch.dict(os.environ, {}, clear=True):
                partial = st_api.handle_lastfm_bridge(
                    db_path, {"api_key": "k", "lb_token": "tok", "dry_run": True}
                )
                self.assertEqual(partial.status, 400)

            # (4) No lb_token + partial LASTFM_API_KEY in env -> errors 400.
            with mock.patch.dict(
                os.environ, {"LASTFM_API_KEY": "only-key"}, clear=True
            ):
                no_lb = st_api.handle_lastfm_bridge(db_path, {"dry_run": True})
                self.assertEqual(no_lb.status, 400)
                self.assertIn("requires", str(no_lb.body["error"]))

    def test_studio_handler_rejects_bad_headers_before_reading_and_enforces_l1(
        self,
    ) -> None:
        class _FakeServer:
            server_port = 47833
            max_body_bytes = 1024
            config_dir = None

            def __init__(self, db_path: Path) -> None:
                self.db_path = db_path

        class _RecordingHandler(st_server._StudioHandler):
            replies: list[st_server.HttpReply]

            def _write_reply(self, reply: st_server.HttpReply) -> None:
                self.replies.append(reply)

        def _invoke_post(
            db_path: Path,
            headers: list[tuple[str, str]],
            body: bytes,
            *,
            forbid_read: bool = False,
        ) -> st_server.HttpReply:
            handler = object.__new__(_RecordingHandler)
            handler.replies = []
            handler.server = _FakeServer(db_path)  # type: ignore[assignment]
            handler.path = "/api/insights/cleanup/apply"
            msg = email.message.Message()
            for key, val in headers:
                msg.add_header(key, val)
            handler.headers = msg  # type: ignore[assignment]
            if forbid_read:

                class _FailRead:
                    def read(self, _n: int = -1) -> bytes:
                        raise AssertionError("rfile.read must not be called on 403")

                handler.rfile = _FailRead()  # type: ignore[assignment]
            else:
                handler.rfile = io.BytesIO(body)  # type: ignore[assignment]
            handler.do_POST()
            self.assertEqual(len(handler.replies), 1)
            return handler.replies[0]

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "listens.sqlite3"
            # H3: invalid Origin/Sec-Fetch-Site rejected with 403 BEFORE reading rfile.
            r_403 = _invoke_post(
                db_path,
                [
                    ("Host", "127.0.0.1:47833"),
                    ("Sec-Fetch-Site", "same-site"),
                    ("Content-Length", "100"),
                ],
                b"x" * 100,
                forbid_read=True,
            )
            self.assertEqual(r_403.status, 403)

            # L1: any non-empty Transfer-Encoding (not just chunked) rejected with 411.
            r_411 = _invoke_post(
                db_path,
                [
                    ("Host", "127.0.0.1:47833"),
                    ("Transfer-Encoding", "gzip"),
                    ("Content-Length", "2"),
                ],
                b"{}",
            )
            self.assertEqual(r_411.status, 411)

            # L1: truncated body (EOF before Content-Length) rejected with 400.
            r_400 = _invoke_post(
                db_path,
                [
                    ("Host", "127.0.0.1:47833"),
                    ("Content-Length", "10"),
                ],
                b"{}",
            )
            self.assertEqual(r_400.status, 400)
            self.assertIn("truncated", json.loads(r_400.body)["error"])

            # M9: duplicate, non-ASCII-digit, underscored, signed, or blank Content-Length -> 400.
            self.assertEqual(st_server._parse_content_length([]), 0)
            self.assertEqual(st_server._parse_content_length([" 42 "]), 42)
            for bad_cl in (
                ["10", "10"],
                ["1_0"],
                ["+5"],
                ["-5"],
                [""],
                ["\u0662"],
                ["1" * 21],
                ["9" * 4500],
            ):
                self.assertIsNone(st_server._parse_content_length(bad_cl))
                hdrs = [("Host", "127.0.0.1:47833")] + [
                    ("Content-Length", v) for v in bad_cl
                ]
                reply = _invoke_post(db_path, hdrs, b"{}")
                self.assertEqual(reply.status, 400)
                self.assertIn("Content-Length", json.loads(reply.body)["error"])

            # M8: malformed Origin headers return 403 cleanly instead of ValueError.
            for bad_origin in (
                "http://127.0.0.1:badport",
                "http://127.0.0.1:99999",
                "http://[::1",
            ):
                self.assertFalse(
                    st_server.is_loopback_origin(bad_origin, bound_port=47833)
                )
                self.assertFalse(st_server.is_loopback_origin(bad_origin))
                bad_origin_reply = st_server.dispatch(
                    db_path,
                    method="GET",
                    target="/api/health",
                    host="127.0.0.1:47833",
                    origin=bad_origin,
                    bound_port=47833,
                )
                self.assertEqual(bad_origin_reply.status, 403)

            # M7: strict YYYY-MM-DD date validation in Studio _date_param.
            import sqlite3
            import store_db

            store_db.open_store(db_path).close()
            for bad_date in ("20250315", "2025-W11-6", "2025-3-5"):
                sp = st_api.handle_discover(db_path, "on-this-day", {"date": bad_date})
                self.assertEqual(sp.status, 400)
                self.assertIn("YYYY-MM-DD", str(sp.body["error"]))

            # R4 M7: NaN/Infinity and RecursionError return 400 on POST JSON routes.
            for bad_json in (b'{"a":NaN}', b'{"a":Infinity}'):
                bad_reply = st_server.dispatch(
                    db_path,
                    method="POST",
                    target="/api/insights/cleanup/apply",
                    body=bad_json,
                )
                self.assertEqual(bad_reply.status, 400)
            with mock.patch.object(
                st_server.store_layout.json,
                "loads",
                side_effect=RecursionError("deep"),
            ):
                deep_reply = st_server.dispatch(
                    db_path,
                    method="POST",
                    target="/api/insights/cleanup/apply",
                    body=b"{}",
                )
                self.assertEqual(deep_reply.status, 400)

            # R4 Low: malformed IPv6 target returns 400 instead of raising ValueError.
            bad_target = st_server.dispatch(
                db_path, method="GET", target="//[::1/api/health"
            )
            self.assertEqual(bad_target.status, 400)

            # R4 M7: GET /api/corrections opens read-only and rejects wrong schema.
            absent = Path(tmp) / "never_created.sqlite3"
            absent_res = st_api.handle_corrections_list(absent)
            self.assertEqual(absent_res.status, 200)
            self.assertEqual(absent_res.body, {"corrections": []})
            self.assertFalse(absent.exists())

            wrong_ver = Path(tmp) / "wrong_ver.sqlite3"
            with sqlite3.connect(wrong_ver) as wconn:
                wconn.execute("PRAGMA user_version = 999")
            ver_res = st_api.handle_corrections_list(wrong_ver)
            self.assertEqual(ver_res.status, 400)
            self.assertIn("store schema 999", str(ver_res.body["error"]))

            # R5 Low: corrupted non-JSON amend row returns HTTP 400 cleanly.
            bad_amend = Path(tmp) / "bad_amend.sqlite3"
            store_db.open_store(bad_amend).close()
            with sqlite3.connect(bad_amend) as bconn:
                bconn.execute(
                    "INSERT INTO corrections "
                    "(id, submission_client, play_id, kind, amend, made_at, undone_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        "11111111-1111-4111-8111-111111111111",
                        "cli",
                        "p1",
                        "amend",
                        "{not-valid-json",
                        1_700_000_000,
                        None,
                    ),
                )
            bad_amend_res = st_api.handle_corrections_list(bad_amend)
            self.assertEqual(bad_amend_res.status, 400)


class StudioUiMarkupAndScriptTest(unittest.TestCase):
    """Covers M7, M9, M12, M13, L2, and L3 in Studio HTML/CSS/JS."""

    def test_aria_responsive_tables_and_top_controls_present(self) -> None:
        html_doc = st_ui.render_studio_html("1.0.0")
        js = st_ui.render_studio_js()

        # M12: ARIA tabs, tabpanels, subtabs, checkboxes, live regions.
        for tab in ("import", "cleanup", "discover", "lastfm", "compare", "setup"):
            self.assertIn(f'id="tab-btn-{tab}"', html_doc)
            self.assertIn(f'aria-controls="tab-{tab}"', html_doc)
            self.assertIn(
                f'id="tab-{tab}" class="tab{" active" if tab == "import" else ""}" '
                f'role="tabpanel" aria-labelledby="tab-btn-{tab}"',
                html_doc,
            )
        self.assertIn('class="subtabs" role="tablist"', html_doc)
        self.assertIn('id="cln-all" aria-label="Select all suggestions"', html_doc)
        self.assertIn('role="status" aria-live="polite"', html_doc)
        self.assertIn("ArrowLeft", js)
        self.assertIn("ArrowRight", js)
        self.assertIn("aria-label=", js)

        # M13: table-wrap and .subcard min-width: 0.
        self.assertIn(".table-wrap { overflow-x: auto;", html_doc)
        self.assertIn("min-width: 0;", html_doc)
        self.assertIn(
            '<div class="table-wrap">\n        <table id="cln-table"', html_doc
        )
        self.assertIn(
            '<div class="table-wrap">\n        <table id="cor-table"', html_doc
        )
        self.assertIn('<div class="table-wrap"><table>', js)

        # M7: bridge queued_retry + errors, enrich errors, cleanup applied.failed.
        self.assertNotIn("t.failed", js)
        self.assertIn("t.queued_retry", js)
        self.assertIn("r.data.errors", js)
        self.assertIn("applied.failed", js)

        # M9: per-subtab Discover top defaults & user-edit tracking.
        self.assertIn('id="disc-top" value="5"', html_doc)
        self.assertIn("DISCOVER_TOP_DEFAULTS", js)
        self.assertIn("discTopEdited", js)

        # L3: --top inputs for stats, compare export, compare match, receipt.
        self.assertIn('id="enr-top"', html_doc)
        self.assertIn('id="cmp-export-top"', html_doc)
        self.assertIn('id="cmp-match-top"', html_doc)
        self.assertIn('id="vis-top" value="10" min="1" max="20"', html_doc)

        # L2: blob URL cleanup helper called on error branches.
        self.assertIn("function clearVisBlob(dl)", js)
        self.assertIn('dl.removeAttribute("href")', js)

        # R3 Low: scanCleanup preserves apply/failure prefix when refresh scan fails.
        self.assertIn("Refresh scan failed:", js)

        # R4 H2: hover selector does not override .btn.active or .btn.primary.
        self.assertIn(".btn:not(.active):not(.primary):hover:not(:disabled)", html_doc)
        self.assertNotIn(".btn:hover:not(:disabled)", html_doc)
        self.assertIn(
            ".btn.active:hover:not(:disabled), .btn.primary:hover:not(:disabled)",
            html_doc,
        )

        # R4 M8: hero gradient end stop matches Recap (#a78bfa) and eyebrow keeps full opacity.
        self.assertIn("#a78bfa 100%", html_doc)
        self.assertNotIn("#7c3aed 100%", html_doc)
        self.assertNotIn("opacity: 0.85;", html_doc)

        # R4 Low: scanCleanup clears stale rows and hides table on failed refresh.
        self.assertIn(
            'lastSuggestions = [];\n    $("cln-table").classList.add("hidden");\n'
            '    $("cln-body").innerHTML = "";',
            js,
        )

        # R5 M5: loadCorrections hides table, clears rows, and preserves prefix on error.
        self.assertIn(
            '$("cor-table").classList.add("hidden");\n'
            '    $("cor-body").innerHTML = "";\n'
            '    st.className = "status err";\n'
            '    const loadErr = r.error || "Failed to load corrections.";\n'
            "    st.textContent = prefix ? `${prefix} (Refresh corrections failed: ${loadErr})` : loadErr;",
            js,
        )

        # R8 Low: Discover subtabs wire aria-controls="disc-output" and report-area drops live region.
        self.assertEqual(html_doc.count('aria-controls="disc-output"'), 4)
        self.assertIn('el.removeAttribute("role");', js)
        self.assertIn('el.removeAttribute("aria-live");', js)
        self.assertIn('el.setAttribute("role", "status");', js)
        self.assertIn('el.setAttribute("aria-live", "polite");', js)
        self.assertIn(
            "setReportMode(out, renderDiscoverView(activeDiscover, r.data));", js
        )
        self.assertIn("setReportMode(out, renderEnrichStatsView(r.data));", js)
        self.assertIn("setReportMode(out, renderCompareMatchView(r.data));", js)


if __name__ == "__main__":  # pragma: no cover - direct unittest entry point
    unittest.main()
