"""`store_status`'s server probe: a slow server is asked again, a refusing one is not.

A store throttled by a busy machine answers late, not never, so a probe that timed out
is retried with a longer wait; a refused connection means nothing listens, so it is
reported at once. Real sockets on 127.0.0.1 show how each failure reads; a stand-in
probe shows the retry schedule and its budget.
"""

from __future__ import annotations

import http.server
import socket
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_fixtures  # noqa: E402, F401 - the suite's bootstrap
import _store_host_fixtures as kits  # noqa: E402
import store_report  # noqa: E402 - on sys.path once the fixtures are imported
import store_status  # noqa: E402 - on sys.path once the fixtures are imported

Answer = store_status.Answer
#: A wait far shorter than any real try, so a silent listener costs the suite little.
SHORT_S = 0.2
#: The most a refused connection may take: well under `SHORT_S`'s retries combined.
#: Windows TCP loopback refusal waits ~2 s before returning WSAECONNREFUSED.
REFUSAL_BOUND_S = 3.5 if sys.platform == "win32" else 0.5


def silent_listener(case: unittest.TestCase) -> int:
    """A socket that accepts connections and never answers; the port it holds."""
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    case.addCleanup(listener.close)
    return int(listener.getsockname()[1])


class StoreHandler(http.server.BaseHTTPRequestHandler):
    """Answers every request as the store refuses the probe token."""

    def do_GET(self) -> None:  # noqa: N802 - the name http.server dispatches to
        """The store's refusal of an unknown token."""
        body = b'{"code": 200, "message": "Token invalid.", "valid": false}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        """Quiet: the suite's output is its verdicts."""


def store_server(case: unittest.TestCase) -> int:
    """A stand-in store on 127.0.0.1 until `case` ends; the port it holds."""
    server = http.server.HTTPServer(("127.0.0.1", 0), StoreHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    case.addCleanup(server.server_close)
    case.addCleanup(server.shutdown)
    return int(server.server_address[1])


class OneTryTests(unittest.TestCase):
    """One try tells a server that answers late from a port nothing listens on."""

    def test_a_server_that_does_not_answer_in_time_is_late(self) -> None:
        port = silent_listener(self)
        self.assertIs(store_status.probe(port, SHORT_S), Answer.LATE)

    def test_a_refused_connection_is_silent_without_waiting(self) -> None:
        started = time.monotonic()
        answer = store_status.probe(kits.free_user_port(), 5.0)
        self.assertIs(answer, Answer.SILENT)
        self.assertLess(time.monotonic() - started, REFUSAL_BOUND_S)


class PatientProbeTests(unittest.TestCase):
    """The patient probe retries a late answer at each longer wait, within the budget."""

    def asked(
        self, answers: list[Answer], budget_s: float | None = None
    ) -> list[float]:
        """Run the patient probe over `answers`; the timeout each try was given."""
        budget = store_report.Budget(time.monotonic, budget_s)
        with mock.patch.object(store_status, "probe", side_effect=answers) as one:
            self.answer = store_status.probe_patiently(7, budget)
        return [call.args[1] for call in one.call_args_list]

    def test_a_late_store_is_asked_again_with_a_longer_wait(self) -> None:
        timeouts = self.asked([Answer.LATE, Answer.STORE])
        self.assertIs(self.answer, Answer.STORE)
        self.assertEqual(timeouts, list(store_status.PROBE_TIMEOUTS_S[:2]))

    def test_late_at_every_wait_is_late_not_silent(self) -> None:
        tries = len(store_status.PROBE_TIMEOUTS_S)
        timeouts = self.asked([Answer.LATE] * tries)
        self.assertIs(self.answer, Answer.LATE)
        self.assertEqual(timeouts, list(store_status.PROBE_TIMEOUTS_S))

    def test_the_waits_grow_and_fit_a_session_check_s_budget(self) -> None:
        waits = store_status.PROBE_TIMEOUTS_S
        self.assertEqual(list(waits), sorted(set(waits)))
        self.assertLess(sum(waits), store_report.SESSION_BUDGET_S)

    def test_a_refusal_is_not_asked_again(self) -> None:
        self.assertEqual(len(self.asked([Answer.SILENT])), 1)
        self.assertIs(self.answer, Answer.SILENT)

    def test_each_wait_is_clamped_by_the_budget(self) -> None:
        clock = [0.0]

        def late(_port: int, timeout: float) -> Answer:
            clock[0] += timeout
            return Answer.LATE

        first = store_status.FIRST_TRY_FLOOR_S
        # A spent budget ends the retries, but never costs the server its first try.
        for budget_s, waits in ((3.0, [2.0, 1.0]), (0.0, [first]), (-5.0, [first])):
            budget = store_report.Budget(lambda: clock[0], budget_s)
            with (
                self.subTest(budget_s=budget_s),
                mock.patch.object(store_status, "probe", side_effect=late) as one,
            ):
                self.assertIs(store_status.probe_patiently(7, budget), Answer.LATE)
                timeouts = [call.args[1] for call in one.call_args_list]
                self.assertEqual(timeouts, waits)

    def test_a_real_store_answers_the_patient_probe(self) -> None:
        budget = store_report.Budget(time.monotonic, None)
        answer = store_status.probe_patiently(store_server(self), budget)
        self.assertIs(answer, Answer.STORE)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
