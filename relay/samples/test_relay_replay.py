"""The sample runner through fake seams (no relay is started), and its real probe and poster.

`relay_replay.main` is run with a fake process, a fake page probe, a fake poster, a fake sleep
and a fake clock, so the suite checks the order of what it does (the temporary home, the
start, the wait for the page, each record in turn with its path rewritten, the stop)
without a socket. The sample records themselves are checked against the contract, as
they are and once rewritten. The live run is the README's, by hand.
"""

from __future__ import annotations

import contextlib
import http.server
import io
import json
import os
import socket
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

_SAMPLES = Path(__file__).resolve().parent
sys.path[:0] = [str(_SAMPLES), str(_SAMPLES.parent / "tests")]

import _rl_fixtures  # noqa: E402 - first: the network tripwire, and src/ on sys.path
import _rl_host_fixtures  # noqa: E402 - the fake git, beside _rl_fixtures
import contract  # noqa: E402 - on sys.path once _rl_fixtures is imported
import relay_replay  # noqa: E402 - the sample runner, beside this file
import rl_config  # noqa: E402 - on sys.path once _rl_fixtures is imported
import store_token  # noqa: E402 - same

if sys.platform == "win32":
    # relay_replay is POSIX only; this arm also lets a win32 type-check pass skip its names.
    raise unittest.SkipTest("the relay sample runs on POSIX only")

#: The invented port every case names, inside the sample's documented range.
PORT = 47950
#: The seam's bound against the held, unanswering port: loopback answers far sooner.
UNANSWERED_S = 0.5


class FakeProcess:
    """A relay process that stays up until stopped, or dies when told."""

    def __init__(self, *, dead: bool = False, stubborn: bool = False) -> None:
        self.dead = dead
        self.stubborn = stubborn
        self.terminated = False
        self.killed = False

    def poll(self) -> int | None:
        return 1 if self.dead else None

    def terminate(self) -> None:
        self.terminated = True

    def kill(self) -> None:
        self.killed = True

    def wait(self, timeout: float | None = None) -> int:
        if self.stubborn and not self.killed:
            raise subprocess.TimeoutExpired(["relay"], timeout or 0)
        return -9 if self.killed else 0


class ReplayTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.library = _rl_fixtures.temp_home(self) / "lib"
        self.library.mkdir()
        self.process = FakeProcess()
        self.now = 0.0
        self.sleeps: list[float] = []
        self.posted: list[tuple[str, dict[str, object], str]] = []
        self.spawned: list[tuple[list[str], dict[str, str]]] = []
        self.home_seen: dict[str, object] = {}
        self.ready_after = 0
        self.interrupt_after: int | None = None
        #: The statuses the fake poster answers first, in order; 200 after them.
        self.answers: list[int | None] = []

    def spawn(self, argv: list[str], env: dict[str, str]) -> FakeProcess:
        self.spawned.append((argv, env))
        home = Path(env["HOME"])
        self.home_seen["config"] = rl_config.load_config(
            home, _rl_host_fixtures.FakeGit().run
        )
        self.home_seen["token"] = store_token.read_token(
            store_token.token_path(home), uid=os.getuid()
        )
        return self.process

    def get_status(self, url: str) -> int | None:
        self.assertEqual(url, f"http://127.0.0.1:{PORT}/")
        if self.ready_after > 0:
            self.ready_after -= 1
            return None
        return 200

    def post(self, url: str, body: bytes, token: str) -> int | None:
        self.posted.append((url, json.loads(body), token))
        return self.answers.pop(0) if self.answers else 200

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds
        if self.interrupt_after is not None and len(self.sleeps) > self.interrupt_after:
            raise KeyboardInterrupt

    def clock(self) -> float:
        return self.now

    def seams(self) -> relay_replay.Seams:
        return relay_replay.Seams(
            spawn=self.spawn,
            get_status=self.get_status,
            post=self.post,
            sleep=self.sleep,
            clock=self.clock,
            run=_rl_host_fixtures.FakeGit().run,
        )

    def run_main(self, *extra: str, port: int = PORT) -> tuple[int, str]:
        argv = ["--library", str(self.library), "--port", str(port), *extra]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = relay_replay.main(argv, seams=self.seams())
        return code, out.getvalue()


class ReplayRunTest(ReplayTestCase):
    def test_every_record_is_posted_in_order_with_its_path_in_the_library(
        self,
    ) -> None:
        code, out = self.run_main("--hold-seconds", "5", "--pause-seconds", "2")
        self.assertEqual(code, 0)
        names = [path.name for path in relay_replay.record_paths()]
        self.assertEqual(names, sorted(names))
        self.assertEqual(len(self.posted), len(names))
        token = self.home_seen["token"]
        for (url, record, sent), name in zip(self.posted, names, strict=True):
            self.assertEqual(url, f"http://127.0.0.1:{PORT}/1/submit-listens")
            self.assertEqual(sent, token)
            info = relay_replay.additional_info(record)
            self.assertTrue(str(info["ls_file_path"]).startswith(str(self.library)))
            self.assertIn(f"posted {name}: 200", out)
        self.assertEqual(self.sleeps, [2.0] * len(names) + [5.0])
        self.assertIn(f"page: http://127.0.0.1:{PORT}/", out)
        self.assertIn("relay stopped (exit 0)", out)
        self.assertTrue(self.process.terminated)

    def test_the_relay_is_started_on_loopback_offline_in_a_temporary_home(
        self,
    ) -> None:
        self.run_main("--hold-seconds", "1")
        ((argv, env),) = self.spawned
        self.assertEqual(
            argv[1:], [str(relay_replay.RELAY_SCRIPT), *relay_replay.SERVE_ARGS]
        )
        self.assertIn("127.0.0.1", argv)
        self.assertIn("--no-fetch", argv)
        self.assertNotEqual(env["HOME"], os.environ.get("HOME"))
        self.assertFalse(Path(env["HOME"]).exists())  # removed once the run ends
        config = self.home_seen["config"]
        assert isinstance(config, rl_config.RelayConfig)
        self.assertEqual(config.port, PORT)
        self.assertEqual(config.roots, (self.library.resolve(),))

    def test_without_a_hold_it_serves_until_interrupted(self) -> None:
        self.interrupt_after = len(relay_replay.record_paths()) + 3
        code, out = self.run_main("--pause-seconds", "0")
        self.assertEqual(code, 0)
        self.assertEqual(self.sleeps[-1], relay_replay.HOLD_POLL_S)
        self.assertIn("until interrupted", out)
        self.assertTrue(self.process.terminated)

    def test_the_page_is_waited_for(self) -> None:
        self.ready_after = 3
        code, _out = self.run_main("--hold-seconds", "1", "--pause-seconds", "0")
        self.assertEqual(code, 0)
        self.assertEqual(self.sleeps[:3], [relay_replay.READY_POLL_S] * 3)

    def test_a_relay_that_stops_before_its_page_answers_is_exit_2(self) -> None:
        self.process.dead = True
        code, out = self.run_main()
        self.assertEqual(code, 2)
        self.assertIn("the relay exited before its page answered", out)
        self.assertEqual(self.posted, [])

    def test_a_page_that_never_answers_is_exit_2(self) -> None:
        self.ready_after = 10**6
        code, out = self.run_main()
        self.assertEqual(code, 2)
        self.assertIn("did not answer", out)
        self.assertTrue(self.process.terminated)

    def test_a_relay_that_ignores_the_stop_is_killed(self) -> None:
        self.process.stubborn = True
        code, out = self.run_main("--hold-seconds", "1", "--pause-seconds", "0")
        self.assertEqual(code, 1)
        self.assertTrue(self.process.killed)
        self.assertIn("relay stopped (exit -9)", out)

    def test_a_refused_or_unanswered_post_is_exit_1_after_every_record(self) -> None:
        self.answers = [200, 403, None]
        code, out = self.run_main("--hold-seconds", "1", "--pause-seconds", "0")
        self.assertEqual(code, 1)
        paths = relay_replay.record_paths()
        self.assertEqual(len(self.posted), len(paths))
        self.assertIn(f"posted {paths[1].name}: 403", out)
        self.assertIn(f"posted {paths[2].name}: no answer", out)
        self.assertIn("relay stopped (exit 0)", out)

    def test_an_interrupt_before_every_record_is_posted_is_exit_1(self) -> None:
        self.interrupt_after = 2
        code, _out = self.run_main("--pause-seconds", "1")
        self.assertEqual(code, 1)
        self.assertEqual(len(self.posted), 2)
        self.assertTrue(self.process.terminated)

    def test_a_missing_library_is_exit_2_before_anything_starts(self) -> None:
        self.library.rmdir()
        code, out = self.run_main()
        self.assertEqual(code, 2)
        self.assertIn("make_library.py", out)
        self.assertEqual(self.spawned, [])


class BadPortTest(ReplayTestCase):
    def test_a_bad_port_is_refused_by_the_relay_s_own_check_before_it_starts(
        self,
    ) -> None:
        store = contract.load_defaults().store_port
        for port in (80, store):
            with self.subTest(port=port):
                code, out = self.run_main(port=port)
                self.assertEqual(code, 2)
                self.assertEqual(out, rl_config.port_refusal(port, store) + "\n")
                self.assertEqual(self.spawned, [])


class RecordsTest(unittest.TestCase):
    def test_every_record_is_a_valid_playing_now_record_as_written_and_rewritten(
        self,
    ) -> None:
        library = Path("/invented/library")
        paths = relay_replay.record_paths()
        self.assertGreaterEqual(len(paths), 5)
        for path in paths:
            with self.subTest(record=path.name):
                raw = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(raw["listen_type"], "playing_now")
                self.assertEqual(contract.validate_record(raw), [])
                rewritten = json.loads(relay_replay.record_body(path, library))
                self.assertEqual(contract.validate_record(rewritten), [])
                info = relay_replay.additional_info(rewritten)
                self.assertTrue(
                    str(info["ls_file_path"]).startswith(f"{library}/The Paper")
                )

    def test_a_record_outside_the_placeholder_is_refused(self) -> None:
        record: dict[str, object] = {
            "payload": [{"track_metadata": {"additional_info": {}}}]
        }
        with self.assertRaisesRegex(ValueError, relay_replay.LIBRARY_TOKEN):
            relay_replay.rewrite_path(record, Path("/invented/library"))


class Answering(http.server.BaseHTTPRequestHandler):
    """Answers 200 on `/ok` and 403 anywhere else, to GET and POST alike."""

    def answer(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        self.rfile.read(length)
        self.send_response(200 if self.path == "/ok" else 403)
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_GET = answer  # noqa: N815 - the base class's dispatch name
    do_POST = answer  # noqa: N815 - the base class's dispatch name

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - base name
        """Nothing: the suite's output stays quiet."""


class RealSeamsTest(unittest.TestCase):
    """The real probe and poster, against a loopback server and a closed port."""

    def setUp(self) -> None:
        self.server = http.server.HTTPServer(("127.0.0.1", 0), Answering)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5.0)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def closed_url(self) -> str:
        """A URL whose port this test holds bound and never listens on, so none answers.

        Held for the test's length, so no other process can take the port meanwhile. On
        Linux a connect to it is refused; macOS drops it unanswered, so the seam's bound
        is shortened for the test, and either way the seam answers None.
        """
        held = socket.socket()
        self.addCleanup(held.close)
        held.bind(("127.0.0.1", 0))
        patched = mock.patch.object(relay_replay, "HTTP_TIMEOUT_S", UNANSWERED_S)
        patched.start()
        self.addCleanup(patched.stop)
        return f"http://127.0.0.1:{held.getsockname()[1]}/ok"

    def test_the_poster_reports_each_status_and_no_answer_as_none(self) -> None:
        self.assertEqual(relay_replay.real_post(f"{self.base}/ok", b"{}", "t"), 200)
        self.assertEqual(relay_replay.real_post(f"{self.base}/no", b"{}", "t"), 403)
        self.assertIsNone(relay_replay.real_post(self.closed_url(), b"{}", "t"))

    def test_the_probe_reports_each_status_and_no_answer_as_none(self) -> None:
        self.assertEqual(relay_replay.real_get_status(f"{self.base}/ok"), 200)
        self.assertEqual(relay_replay.real_get_status(f"{self.base}/no"), 403)
        self.assertIsNone(relay_replay.real_get_status(self.closed_url()))


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()
