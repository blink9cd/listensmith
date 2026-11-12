"""The endpoint's boundary smoke test: a real child process, a real socket, a real SIGTERM.

The unit suite drives the server on a thread inside the test process; this one launches
`store.py serve` as its own interpreter, exactly as the server agent does, with a
temporary HOME, so the argument layer, the config's defaults, the token `serve` makes,
the printed `listening on` line and the signal handling are proven where a scrobbler
meets them. Every path is under a temporary folder, and the child is killed and reaped
in a cleanup, so no process outlives the test even when an assertion fails.
"""

from __future__ import annotations

import http.client
import os
import queue
import re
import signal
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from typing import IO

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_fixtures as fixtures  # noqa: E402 - the suite's bootstrap
import _store_host_fixtures as kits  # noqa: E402
from _store_fixtures import PLAY_A  # noqa: E402
import store_config  # noqa: E402 - on sys.path once fixtures is imported
import store_db  # noqa: E402 - on sys.path once fixtures is imported
import store_token  # noqa: E402 - on sys.path once fixtures is imported

if sys.platform == "win32":
    # POSIX only, as the store is; also lets the win32 type-check pass skip POSIX names.
    raise unittest.SkipTest("the listen store runs on POSIX only")

#: The store's entry script, launched as the server agent launches it.
STORE_SCRIPT = Path(__file__).resolve().parents[1] / "store.py"
#: Bound on each wait: the line, the request, and the exit.
DEADLINE_S = 10.0
#: An invented artist the child's log stream must never show.
ARTIST = "The Lighthouse Cartographers"

LISTENING = re.compile(r"\Alistensmith store: listening on 127\.0\.0\.1:(\d+)\n\Z")


def pump_lines(stream: IO[str], lines: queue.Queue[str]) -> None:
    """Copy each line of `stream` onto `lines` until it ends."""
    for line in stream:
        lines.put(line)


class LiveServerTest(unittest.TestCase):
    """Launch, submit one sample, SIGTERM, exit 0: the scrobbler's whole view."""

    def setUp(self) -> None:
        # Assumes the temporary folder (TMPDIR) is outside every git work tree: the real
        # `serve` asks real git, and refuses a data folder inside one.
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        defaults = store_config.StoreConfig(
            store_config.default_data_dir(self.home), None, 0, "00:00"
        )
        self.database = store_config.database_path(defaults)
        self.token_file = store_token.token_path(self.home)

    def launch(self, port: int) -> subprocess.Popen[str]:
        """Start `store.py serve`; a cleanup kills and reaps it if the test leaves it."""
        args = [sys.executable, "-I", str(STORE_SCRIPT), "serve", "--port", str(port)]
        stderr = (self.root / "stderr.log").open("w", encoding="utf-8", newline="\n")
        self.addCleanup(stderr.close)
        child = subprocess.Popen(
            args,
            stdout=subprocess.PIPE,
            stderr=stderr,
            text=True,
            encoding="utf-8",
            cwd=self.root,
            env={**os.environ, "HOME": str(self.home), "PYTHONDONTWRITEBYTECODE": "1"},
        )
        self.addCleanup(self.reap, child)
        return child

    def reap(self, child: subprocess.Popen[str]) -> None:
        """Kill the child if it still runs, wait for it, and close its pipe."""
        if child.poll() is None:
            child.kill()
        child.wait(timeout=DEADLINE_S)
        if child.stdout is not None:
            child.stdout.close()

    def port_of(self, child: subprocess.Popen[str]) -> int:
        """The port the child prints, read within the deadline."""
        lines: queue.Queue[str] = queue.Queue()
        assert child.stdout is not None
        threading.Thread(
            target=pump_lines, args=(child.stdout, lines), daemon=True
        ).start()
        line = lines.get(timeout=DEADLINE_S)
        match = LISTENING.match(line)
        self.assertIsNotNone(match, line)
        assert match is not None
        return int(match.group(1))

    def submit(self, port: int, token: str) -> int:
        """POST one invented sample to the child; answers the status."""
        body = fixtures.record(fixtures.listen(play_id=PLAY_A, artist=ARTIST))
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=DEADLINE_S)
        self.addCleanup(connection.close)
        connection.request(
            "POST",
            "/1/submit-listens",
            body,
            {"Authorization": f"Token {token}", "Content-Type": "application/json"},
        )
        response = connection.getresponse()
        response.read()
        return response.status

    def test_launch_submit_and_stop(self) -> None:
        wanted = kits.free_user_port()
        child = self.launch(wanted)
        port = self.port_of(child)
        self.assertEqual(port, wanted)
        token = store_token.read_token(self.token_file, uid=kits.UID)
        self.assertEqual(self.submit(port, token), 200)
        child.send_signal(signal.SIGTERM)
        self.assertEqual(child.wait(timeout=DEADLINE_S), 0)
        conn = store_db.connect(self.database)
        self.addCleanup(conn.close)
        count = conn.execute("SELECT count(*) FROM listens").fetchone()[0]
        self.assertEqual(count, 1)
        log = (self.root / "stderr.log").read_text(encoding="utf-8")
        self.assertIn("POST /1/submit-listens 200", log)
        self.assertNotIn(token, log)
        self.assertNotIn(ARTIST, log)


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()
