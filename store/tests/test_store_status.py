"""`store_status`: every row and reason of the status table, and the session-start lines.

Each case starts from a healthy installed store: a real server on a user-range port of
127.0.0.1 holding the token, both agents loaded in the fake launchd, a destination set
and an export an hour old. Each test then breaks one thing.
"""

from __future__ import annotations

import dataclasses
import http.server
import json
import os
import threading
import sys
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_fixtures as fixtures  # noqa: E402 - the suite's bootstrap
import _store_host_fixtures as kits  # noqa: E402
from _store_fixtures import PLAY_A, REGISTRY  # noqa: E402
import store_agents  # noqa: E402 - on sys.path once the fixtures are imported
import store_config  # noqa: E402 - on sys.path once the fixtures are imported
import store_db  # noqa: E402 - on sys.path once the fixtures are imported
import store_export  # noqa: E402 - on sys.path once the fixtures are imported
import store_ingest  # noqa: E402 - on sys.path once the fixtures are imported
import store_report  # noqa: E402 - on sys.path once the fixtures are imported
import store_status  # noqa: E402 - on sys.path once the fixtures are imported
import store_token  # noqa: E402 - on sys.path once the fixtures are imported
from store_report import Reason  # noqa: E402

ATTENTION = "needs attention"
CANNOT_JUDGE = "cannot judge"
#: A second valid token, so the server can be shown a token it does not hold.
OTHER_TOKEN = "ab" * 32
#: An epoch time that fits 64 bits but that no calendar holds.
OUT_OF_RANGE = 2**62


class StatusCase(unittest.TestCase):
    """A healthy installed store in a fake home, with helpers to break it."""

    serve = True

    def setUp(self) -> None:
        self.kit = kits.make_kit(self)
        home = self.kit.home
        destination = home / "exports"
        destination.mkdir()
        self.config = dataclasses.replace(
            kits.default_config(self.kit), export_destination=destination
        )
        self.token_file = store_token.token_path(home)
        self.token, _ = store_token.ensure_token(self.token_file, uid=kits.UID)
        self.database = store_config.database_path(self.config)
        if self.serve:
            server = kits.serve_on_user_port(
                self, token=self.token, database=self.database
            )
            port = server.server_address[1]
            self.server = server
        else:
            port = kits.free_user_port()
        self.config = dataclasses.replace(self.config, port=port)
        store_config.write_config(home, self.config)
        store_agents.install(
            self.kit.host, self.config, store_agents.agent_program(self.kit.host)
        )
        self.state = store_config.state_dir(self.config)
        self.exported(hours_ago=1)

    def exported(self, *, hours_ago: float) -> None:
        """Record a successful export `hours_ago` before the kit's clock."""
        when = kits.NOW - timedelta(hours=hours_ago)
        store_export.record_success(self.state, Path("generation"), when)

    def rewrite(self, config: store_config.StoreConfig) -> None:
        """Write `config` as the kit's config."""
        self.config = config
        store_config.write_config(self.kit.home, config)

    def report(self) -> store_report.StatusReport:
        """Status gathered now on the kit's host."""
        return store_status.gather_status(self.kit.host)

    def assert_reasons(self, *expected: Reason) -> None:
        """Status found exactly `expected`, whatever else the Monitor is told of each."""
        found = [(r.kind, r.text, r.timed_out) for r in self.report().reasons]
        self.assertEqual(found, [(r.kind, r.text, r.timed_out) for r in expected])

    def ingest(self, *listens: dict[str, object]) -> None:
        """Store `listens` as one body, directly in the database."""
        conn = store_db.open_store(self.database)
        self.addCleanup(conn.close)
        body = fixtures.record(*listens)
        store_ingest.ingest(conn, body, now=fixtures.NOW, registry=REGISTRY)

    def store_unchecked(self, *listens: dict[str, object]) -> None:
        """Store `listens` as one body with no contract or range check at all."""
        conn = store_db.open_store(self.database)
        self.addCleanup(conn.close)
        with store_db.immediate(conn):
            store_ingest.store(conn, fixtures.record(*listens), fixtures.NOW)


class HealthyTests(StatusCase):
    """A healthy store: exit 0, no reason, no session line, and its rows."""

    def test_a_healthy_store_has_no_reason(self) -> None:
        report = self.report()
        self.assertEqual(report.reasons, ())
        self.assertEqual(report.exit_code, store_report.EXIT_HEALTHY)
        self.assertEqual(store_status.session_lines(self.kit.host), [])

    def test_the_rows_show_the_store(self) -> None:
        self.ingest(fixtures.listen(play_id=PLAY_A, listened_at=1793000000))
        rows = dict(self.report().rows)
        self.assertEqual(
            rows["server plist"],
            str(Path("$HOME/Library/LaunchAgents/local.listensmith.store.plist")),
        )
        self.assertEqual(rows["server agent"], "loaded")
        self.assertEqual(rows["export agent"], "loaded")
        self.assertEqual(rows["server"], f"answers on 127.0.0.1:{self.config.port}")
        self.assertEqual(rows["token"], "readable")
        self.assertEqual(
            rows["export destination"], str(self.config.export_destination)
        )
        self.assertEqual(rows["listens"], "1")
        self.assertEqual(rows["plays"], "1, 1 counted")
        self.assertEqual(rows["baselines"], "0")
        self.assertEqual(rows["conflicts"], "0")
        self.assertTrue(rows["newest listen"].startswith("20"), rows["newest listen"])
        self.assertEqual(rows["clients"], f"scrobbler ({rows['newest listen']})")
        self.assertTrue(rows["last export"].startswith("2026-11-09T"), rows)

    def test_an_empty_store_is_healthy(self) -> None:
        rows = dict(self.report().rows)
        self.assertEqual(rows["listens"], "0")
        self.assertEqual(rows["newest listen"], "none")
        self.assertEqual(rows["clients"], "none")
        self.assertEqual(self.report().reasons, ())

    def test_a_newest_listen_no_calendar_holds_is_a_row_only(self) -> None:
        # The contract refuses this time, so store it the way a client that
        # skipped the contract would: straight into the tables, past every check.
        self.store_unchecked(fixtures.listen(play_id=PLAY_A, listened_at=OUT_OF_RANGE))
        report = self.report()
        self.assertEqual(dict(report.rows)["newest listen"], "out of range")
        self.assertEqual(report.reasons, ())

    def test_the_formatted_lines_carry_the_verdict_and_the_table(self) -> None:
        lines = store_status.format_lines(self.report())
        self.assertEqual(lines[0], "listensmith store: HEALTHY (exit 0)")
        self.assertIn("| server agent | loaded |", lines)


class ReasonTests(StatusCase):
    """One broken thing, one reason."""

    def test_a_server_agent_not_loaded_needs_attention(self) -> None:
        self.kit.launchd.loaded.discard(store_agents.SERVER_LABEL)
        self.assert_reasons(Reason(ATTENTION, "the server agent is absent, not loaded"))

    def test_an_agent_launchd_cannot_read_needs_attention(self) -> None:
        self.kit.launchd.unknown.add(store_agents.EXPORT_LABEL)
        self.assert_reasons(
            Reason(ATTENTION, "the export agent is unknown, not loaded")
        )

    def test_a_server_that_does_not_answer_needs_attention(self) -> None:
        self.rewrite(dataclasses.replace(self.config, port=kits.free_user_port()))
        expected = f"the server does not answer on 127.0.0.1:{self.config.port}"
        self.assert_reasons(Reason(ATTENTION, expected))

    def test_a_busy_store_needs_attention_as_busy(self) -> None:
        # Regression: past MAX_HANDLERS the store's 503 holds no `valid`, so status
        # blamed something else for holding the port.
        slots = threading.BoundedSemaphore(1)
        slots.acquire()  # every slot taken: the next connection is answered 503
        self.server.handler_slots = slots
        where = f"127.0.0.1:{self.config.port}"
        self.assertEqual(dict(self.report().rows)["server"], f"busy on {where}")
        self.assert_reasons(Reason(ATTENTION, store_status.busy_store(where)))

    def test_a_server_holding_another_token_is_not_judged(self) -> None:
        # The probe never sends the real token (whatever holds the port would collect
        # it), so status cannot tell which token the server holds; read_token still
        # checks the file.
        self.token_file.write_text(OTHER_TOKEN + "\n", encoding="ascii", newline="\n")
        self.assert_reasons()

    def test_a_refused_token_file_names_the_rule(self) -> None:
        if sys.platform == "win32":
            self.token_file.write_text("bad\n", encoding="ascii", newline="\n")
        else:
            os.chmod(self.token_file, 0o644)
        reasons = self.report().reasons
        self.assertEqual([reason.kind for reason in reasons], [ATTENTION])
        expected = "64 lowercase hex" if sys.platform == "win32" else "owner only"
        self.assertIn(expected, reasons[0].text)
        self.assertEqual(dict(self.report().rows)["server"], "not asked: no token")

    def test_no_destination_needs_attention_and_says_how_to_set_one(self) -> None:
        self.rewrite(dataclasses.replace(self.config, export_destination=None))
        self.assert_reasons(Reason(ATTENTION, store_config.NO_DESTINATION))
        self.assertIn(
            "set one with `python listensmith.py store install --export-destination DIR`",
            store_config.NO_DESTINATION,
        )

    def test_no_recorded_export_needs_attention(self) -> None:
        (self.state / store_export.LAST_NAME).unlink()
        self.assert_reasons(Reason(ATTENTION, "no successful export is recorded"))

    def test_an_export_record_that_cannot_be_read_needs_attention(self) -> None:
        (self.state / store_export.LAST_NAME).unlink()
        (self.state / store_export.LAST_NAME).mkdir()
        kind = "PermissionError" if sys.platform == "win32" else "IsADirectoryError"
        self.assert_reasons(
            Reason(ATTENTION, f"the export record cannot be read ({kind})")
        )

    def test_an_export_time_no_calendar_holds_needs_attention(self) -> None:
        record = self.state / store_export.LAST_NAME
        body = json.dumps({"last_success": OUT_OF_RANGE})
        record.write_text(body, encoding="utf-8", newline="\n")
        expected = Reason(ATTENTION, store_status.OUT_OF_RANGE_RECORD)
        self.assert_reasons(expected)
        self.assertEqual(dict(self.report().rows)["last export"], "unreadable")
        line = f"listensmith store: needs attention -- {expected.text}; details: "
        self.assertEqual(
            store_status.session_lines(self.kit.host),
            [line + "python listensmith.py store status"],
        )

    def test_a_stale_export_needs_attention(self) -> None:
        self.exported(hours_ago=49)
        self.assert_reasons(
            Reason(ATTENTION, "the last successful export is 49 hours old")
        )

    def test_an_export_inside_the_window_is_fine(self) -> None:
        self.exported(hours_ago=47.5)
        self.assert_reasons()

    def test_conflicts_need_attention_with_their_count(self) -> None:
        self.ingest(fixtures.listen(play_id=PLAY_A))
        self.ingest(fixtures.listen(play_id=PLAY_A, track="Another Title"))
        self.assert_reasons(Reason(ATTENTION, "1 conflict waits to be settled"))

    def test_an_unreadable_config_cannot_be_judged(self) -> None:
        store_config.config_path(self.kit.home).write_text(
            "port = = 1\n", "utf-8", newline="\n"
        )
        report = self.report()
        self.assertEqual(report.exit_code, store_report.EXIT_CANNOT_JUDGE)
        self.assertEqual(report.reasons[0].kind, CANNOT_JUDGE)
        self.assertIn("not valid TOML", report.reasons[0].text)
        self.assertIn("server plist", dict(report.rows))


class NotInstalledTests(unittest.TestCase):
    """No server plist: not installed, and nothing else is asked."""

    def test_not_installed_cannot_be_judged_and_asks_nothing(self) -> None:
        kit = kits.make_kit(self)
        report = store_status.gather_status(kit.host)
        self.assertEqual(report.reasons, (Reason(CANNOT_JUDGE, "not installed"),))
        self.assertEqual(report.exit_code, store_report.EXIT_CANNOT_JUDGE)
        self.assertEqual((kit.launchd.calls, kit.git.calls), ([], []))
        self.assertEqual(store_status.session_lines(kit.host), [])


class DatabaseTests(StatusCase):
    """The database is read only, never made or written, by status."""

    serve = False

    def test_status_never_creates_the_database(self) -> None:
        rows = dict(self.report().rows)
        self.assertEqual(rows["listens"], "no database yet")
        self.assertFalse(self.database.exists())

    def test_a_database_that_cannot_be_read_needs_attention(self) -> None:
        self.database.parent.mkdir(parents=True, exist_ok=True)
        self.database.write_bytes(b"not a database, invented bytes " * 200)
        self.assertIn(
            "the database cannot be read (DatabaseError)",
            [reason.text for reason in self.report().reasons],
        )

    def test_the_database_is_opened_by_the_one_opener_within_the_budget(self) -> None:
        self.ingest(fixtures.listen(play_id=PLAY_A))
        real = store_db.open_readonly
        with mock.patch.object(store_db, "open_readonly", side_effect=real) as one:
            rows = dict(self.report().rows)
        self.assertEqual(rows["listens"], "1")
        one.assert_called_once()
        self.assertEqual(one.call_args.args, (self.database,))
        self.assertLessEqual(
            one.call_args.kwargs["timeout"], store_status.PROBE_TIMEOUT_S
        )


class SessionTests(StatusCase):
    """One line per reason, the home folder as $HOME, and a check that never raises."""

    @unittest.skipIf(sys.platform == "win32", "POSIX token mode check")
    def test_one_line_per_reason_with_home_redacted(self) -> None:
        os.chmod(self.token_file, 0o644)
        self.rewrite(dataclasses.replace(self.config, export_destination=None))
        lines = store_status.session_lines(self.kit.host)
        self.assertEqual(len(lines), 2)
        details = "; details: python listensmith.py store status"
        self.assertTrue(lines[0].startswith("listensmith store: needs attention -- "))
        self.assertTrue(all(line.endswith(details) for line in lines), lines)
        self.assertIn("$HOME/.config/listensmith/token", lines[0])
        self.assertNotIn(str(self.kit.home), "\n".join(lines))
        self.assertEqual(
            lines[1],
            f"listensmith store: needs attention -- {store_config.NO_DESTINATION}"
            f"{details}",
        )

    def test_a_failing_check_is_one_line(self) -> None:
        with mock.patch.object(
            store_status, "gather_status", side_effect=RuntimeError("invented")
        ):
            lines = store_status.session_lines(self.kit.host)
        self.assertEqual(
            lines,
            ["listensmith store: session check failed -- unexpected RuntimeError"],
        )

    def test_a_spent_budget_starts_no_call(self) -> None:
        self.kit.launchd.calls.clear()
        self.kit.git.calls.clear()
        with mock.patch.object(store_report, "SESSION_BUDGET_S", 0.0):
            lines = store_status.session_lines(self.kit.host)
        self.assertEqual((self.kit.launchd.calls, self.kit.git.calls), ([], []))
        # Each launchctl check that was never started says so; the server is always asked.
        self.assertEqual(len(lines), 2)
        for line in lines:
            self.assertRegex(line, "cannot judge -- .* was not checked: ")


class NotJsonHandler(http.server.BaseHTTPRequestHandler):
    """Answers every GET with 200 and a body that is not JSON."""

    def do_GET(self) -> None:  # noqa: N802 - the name http.server dispatches to
        """Answer with invented text."""
        body = b"not json"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        """Stay quiet: the test reads nothing from the log."""


#: The store's own answer to a token it does not hold.
STORE_REFUSAL: dict[str, object] = {
    "code": 200,
    "message": "Token invalid.",
    "valid": False,
}


class RecordingHandler(http.server.BaseHTTPRequestHandler):
    """Records each `Authorization` header it is sent, and answers `ANSWER` as JSON."""

    ANSWER: object = STORE_REFUSAL
    seen: list[str] = []

    def do_GET(self) -> None:  # noqa: N802 - the name http.server dispatches to
        """Record the header, then answer."""
        self.seen.append(self.headers.get("Authorization", ""))
        body = json.dumps(self.ANSWER).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        """Stay quiet: the test reads nothing from the log."""


def answering(answer: object) -> type[RecordingHandler]:
    """A handler class of its own, answering `answer` and recording into a fresh list."""

    class Answering(RecordingHandler):
        ANSWER = answer
        seen: list[str] = []

    return Answering


def start_server(case: unittest.TestCase, handler: type, port: int = 0) -> int:
    """Serve `handler` on 127.0.0.1 `port` until `case` ends; answer the bound port."""
    server = http.server.HTTPServer(("127.0.0.1", port), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    case.addCleanup(server.server_close)
    case.addCleanup(server.shutdown)
    return int(server.server_address[1])


class ImpostorTests(StatusCase):
    """Whatever holds the port is never sent the real token, and must answer as the store."""

    serve = False

    def hold_the_port(self, answer: object) -> list[str]:
        """Serve `answer` on the config's port; answer the list of headers it receives."""
        handler = answering(answer)
        start_server(self, handler, self.config.port)
        return handler.seen

    def test_the_probe_never_sends_the_real_token(self) -> None:
        seen = self.hold_the_port(STORE_REFUSAL)
        reasons = self.report().reasons
        self.assertEqual(len(seen), 1, "the probe asks once")
        self.assertNotIn(self.token, seen[0], "the real token reached the port")
        self.assertEqual(seen[0], f"Token {store_status.PROBE_TOKEN}")
        self.assertEqual(reasons, ())

    def test_the_probe_token_can_never_be_a_token(self) -> None:
        with self.assertRaises(store_token.TokenError):
            store_token.token_text(store_status.PROBE_TOKEN.encode("ascii"), Path("t"))

    def test_an_answer_accepting_the_probe_token_needs_attention(self) -> None:
        self.hold_the_port({"code": 200, "message": "Token valid.", "valid": True})
        where = f"127.0.0.1:{self.config.port}"
        self.assert_reasons(Reason(ATTENTION, store_status.not_the_store(where)))
        self.assertEqual(
            dict(self.report().rows)["server"], "answers, not as the store"
        )


class ProbeTests(unittest.TestCase):
    """The probe reads only the store's own answer as the store."""

    def test_an_answer_that_is_not_json_is_not_the_store(self) -> None:
        port = start_server(self, NotJsonHandler)
        self.assertIs(store_status.probe(port, 2.0), store_status.Answer.OTHER)

    def test_only_a_boolean_false_valid_is_the_store(self) -> None:
        answers: tuple[object, ...] = ([], {"valid": 0}, {"code": 200}, {"valid": None})
        for answer in answers:
            with self.subTest(answer=answer):
                port = start_server(self, answering(answer))
                self.assertIs(store_status.probe(port, 2.0), store_status.Answer.OTHER)


class FrameTests(StatusCase):
    """The report's frame is `store_report`'s: a piece patched there shows here."""

    def test_the_lines_are_the_shared_frame_s(self) -> None:
        with mock.patch.object(
            store_report, "format_lines", return_value=["invented"]
        ) as shared:
            self.assertEqual(store_status.format_lines(self.report()), ["invented"])
        self.assertEqual(shared.call_args.args[0], "listensmith store")

    def test_the_session_lines_are_the_shared_frame_s(self) -> None:
        with mock.patch.object(
            store_report, "session_lines", return_value=["invented"]
        ):
            self.assertEqual(store_status.session_lines(self.kit.host), ["invented"])

    def test_the_home_is_written_as_the_shared_token(self) -> None:
        with mock.patch.object(store_report, "HOME_TOKEN", "~"):
            plist = dict(self.report().rows)["server plist"]
        self.assertEqual(
            plist, str(Path("~/Library/LaunchAgents/local.listensmith.store.plist"))
        )

    def test_the_budget_is_the_shared_one(self) -> None:
        real = store_report.budgeted
        with mock.patch.object(store_report, "budgeted", side_effect=real) as shared:
            self.report()
        shared.assert_called_once()

    def test_a_time_is_shown_by_the_shared_frame(self) -> None:
        with mock.patch.object(
            store_report, "local_time_text", return_value="invented"
        ):
            self.assertEqual(dict(self.report().rows)["last export"], "invented")

    def test_the_report_is_the_shared_kind(self) -> None:
        self.assertIsInstance(self.report(), store_report.StatusReport)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
