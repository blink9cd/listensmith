"""Run a loopback relay on the sample library and feed it the invented records in `records/`.

`--library DIR` is the folder `make_library.py` wrote and `--port N` the relay's port.
The run writes a temporary `HOME` holding a token and a relay config (the library as the
one music root, an invented `.local` name), written through the relay's own
`write_config`, so a value its `check_config` refuses (a bad `--port`) is refused with
that check's message before anything starts. It then starts
`relay.py serve --bind 127.0.0.1 --no-fetch` there, so it answers on loopback only and fetches nothing, waits for its page
to answer, prints the page's address, and posts each record in name order, a pause
before each, with its `ls_file_path` moved from the `/sample-library` placeholder into
the library. It then keeps serving for `--hold-seconds`, or until interrupted when that
is 0, and stops the relay, printing its exit. The temporary home is removed at the end.
What to watch at each step is in `README.md`. Every value is invented.

Entry point assumptions: run as a script with the venv's Python (3.12 or newer), as
`README.md` shows.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import FrameType
from typing import Final, Protocol

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent / "src"))

import rl_libs  # noqa: E402, F401 - puts the store and the shared libraries on sys.path
import help_formatter  # noqa: E402 - on sys.path once rl_libs is imported
import launchd_agent  # noqa: E402 - same
import rl_config  # noqa: E402 - on sys.path above
import rl_host  # noqa: E402 - same
import store_token  # noqa: E402 - on sys.path once rl_libs is imported

if sys.platform == "win32":
    # The relay runs on POSIX only; this arm also lets a win32 type-check pass treat
    # the POSIX names below as unreachable rather than missing.
    raise ImportError("the relay sample needs POSIX")

RECORDS: Final = _HERE / "records"
RELAY_SCRIPT: Final = _HERE.parent / "relay.py"
#: The relay's command: loopback only, and no artist fetch, so nothing leaves the Mac.
SERVE_ARGS: Final = ("serve", "--bind", "127.0.0.1", "--no-fetch")
LOOPBACK: Final = "127.0.0.1"
#: The prefix every record's path carries, replaced by the library folder.
LIBRARY_TOKEN: Final = "/sample-library"
#: The invented `.local` name the sample config names.
LOCAL_NAME: Final = "sample-mac.local"
#: The shortest idle window the config takes, so a stopped page goes idle soon.
IDLE_AFTER_S: Final = 60
READY_TIMEOUT_S: Final = 30.0
READY_POLL_S: Final = 0.2
HOLD_POLL_S: Final = 1.0
STOP_TIMEOUT_S: Final = 10.0
HTTP_TIMEOUT_S: Final = 5.0


class Process(Protocol):
    """The parts of `subprocess.Popen` the run uses."""

    def poll(self) -> int | None:
        """The exit code, or None while running."""

    def terminate(self) -> None:
        """Ask the process to stop (SIGTERM)."""

    def kill(self) -> None:
        """Stop the process now (SIGKILL)."""

    def wait(self, timeout: float | None = None) -> int:
        """Wait for the exit code, at most `timeout` seconds."""


@dataclass(frozen=True)
class Seams:
    """Every effect the run has beyond its temporary home, which the suite replaces."""

    spawn: Callable[[list[str], dict[str, str]], Process]
    get_status: Callable[[str], int | None]
    post: Callable[[str, bytes, str], int | None]
    sleep: Callable[[float], None]
    clock: Callable[[], float]
    #: Runs git for `check_config`'s rule that the config sits outside every work tree.
    run: launchd_agent.RunCmd


def _opener() -> urllib.request.OpenerDirector:
    """An opener that ignores proxy settings: every request here is to loopback."""
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def status_of(request: str | urllib.request.Request) -> int | None:
    """The status `request` is answered with, or None when nothing answers."""
    try:
        with _opener().open(request, timeout=HTTP_TIMEOUT_S) as answer:
            return int(answer.status)
    except urllib.error.HTTPError as error:
        return error.code
    except OSError:  # URLError (refused, unreachable) is an OSError too
        return None


def real_get_status(url: str) -> int | None:
    """The status `url` answers, or None when nothing answers yet."""
    return status_of(url)


def real_post(url: str, body: bytes, token: str) -> int | None:
    """POST `body` as JSON with the token; the status answered, or None for no answer."""
    headers = {"Authorization": f"Token {token}", "Content-Type": "application/json"}
    return status_of(
        urllib.request.Request(url, data=body, headers=headers, method="POST")
    )


def real_spawn(
    argv: list[str], env: dict[str, str]
) -> Process:  # pragma: no cover - real process seam
    """Start the relay, its output on this terminal."""
    return subprocess.Popen(argv, env=env)


def real_seams() -> Seams:  # pragma: no cover - real host seam
    """The seams of this process, git run as the relay runs it."""
    git = rl_host.real_host(RELAY_SCRIPT).run
    return Seams(
        real_spawn, real_get_status, real_post, time.sleep, time.monotonic, git
    )


def record_paths() -> list[Path]:
    """The sample records, in the order they are posted."""
    return sorted(RECORDS.glob("*.json"))


def additional_info(record: dict[str, object]) -> dict[str, object]:
    """The record's `additional_info` object, where its path lives."""
    payload = record["payload"]
    assert isinstance(payload, list)
    metadata = payload[0]["track_metadata"]
    info: dict[str, object] = metadata["additional_info"]
    return info


def rewrite_path(record: dict[str, object], library: Path) -> None:
    """Move the record's path from the placeholder into `library`; ValueError without one."""
    info = additional_info(record)
    path = info.get("ls_file_path")
    if not isinstance(path, str) or not path.startswith(LIBRARY_TOKEN + "/"):
        raise ValueError(f"a sample record's path must start with {LIBRARY_TOKEN}/")
    info["ls_file_path"] = str(library) + path[len(LIBRARY_TOKEN) :]


def record_body(path: Path, library: Path) -> bytes:
    """The record at `path` as the body posted, its path inside `library`."""
    record = json.loads(path.read_text(encoding="utf-8"))
    rewrite_path(record, library)
    return json.dumps(record).encode("utf-8")


def write_home(home: Path, library: Path, port: int, run: launchd_agent.RunCmd) -> str:
    """Write the relay config, checked as the relay checks it, and the token; the token.

    A value `check_config` refuses raises its `RelayConfigError`, before the token.
    """
    config = rl_config.RelayConfig(port, (library,), LOCAL_NAME, IDLE_AFTER_S)
    rl_config.write_config(home, config, run)
    token, _ = store_token.ensure_token(store_token.token_path(home), uid=os.getuid())
    return token


def wait_ready(process: Process, url: str, seams: Seams) -> str | None:
    """None once `url` answers 200; else why it never did."""
    deadline = seams.clock() + READY_TIMEOUT_S
    while seams.clock() < deadline:
        if process.poll() is not None:
            return "the relay exited before its page answered; its output is above"
        if seams.get_status(url) == 200:
            return None
        seams.sleep(READY_POLL_S)
    return f"the page did not answer within {READY_TIMEOUT_S:g} seconds"


def stop(process: Process) -> int:
    """Stop the relay with SIGTERM, then SIGKILL past `STOP_TIMEOUT_S`; its exit code."""
    process.terminate()
    try:
        return process.wait(timeout=STOP_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        process.kill()
        return process.wait(timeout=STOP_TIMEOUT_S)


def hold(seconds: float, seams: Seams) -> None:
    """Keep serving `seconds`; 0 is until interrupted."""
    if seconds > 0:
        seams.sleep(seconds)
        return
    print("all records posted; serving until interrupted (Ctrl-C)", flush=True)
    while True:
        seams.sleep(HOLD_POLL_S)


def post_records(
    base: str, library: Path, token: str, args: argparse.Namespace, seams: Seams
) -> bool:
    """Each record in order, a pause before each, its answer printed; True if all 200."""
    every_ok = True
    for path in record_paths():
        seams.sleep(args.pause_seconds)
        status = seams.post(
            f"{base}1/submit-listens", record_body(path, library), token
        )
        every_ok = every_ok and status == 200
        shown = "no answer" if status is None else str(status)
        print(f"posted {path.name}: {shown}", flush=True)
    return every_ok


def run(args: argparse.Namespace, seams: Seams, home: Path) -> int:
    """Start the relay in `home`, feed it, hold, stop it; the exit code."""
    library = args.library.resolve()
    try:
        token = write_home(home, library, args.port, seams.run)
    except rl_config.RelayConfigError as error:
        print(error, flush=True)
        return 2
    env = {**os.environ, "HOME": str(home), "PYTHONDONTWRITEBYTECODE": "1"}
    process = seams.spawn([sys.executable, str(RELAY_SCRIPT), *SERVE_ARGS], env)
    base = f"http://{LOOPBACK}:{args.port}/"
    every_ok = False
    try:
        problem = wait_ready(process, base, seams)
        if problem is not None:
            print(problem, flush=True)
            return 2
        print(f"page: {base}", flush=True)
        every_ok = post_records(base, library, token, args, seams)
        hold(args.hold_seconds, seams)
    except KeyboardInterrupt:
        pass  # the stop the hold waits for; one during the posts leaves every_ok False
    finally:
        stopped = stop(process)
        print(f"relay stopped (exit {stopped})", flush=True)
    return 0 if every_ok and stopped == 0 else 1


def interrupt_on_term(
    _signum: int, _frame: FrameType | None
) -> None:  # pragma: no cover - the script's signal seam
    """Treat SIGTERM as Ctrl-C, so the relay is stopped either way."""
    raise KeyboardInterrupt


def build_parser() -> argparse.ArgumentParser:
    """The command line."""
    parser = argparse.ArgumentParser(
        description="Run a loopback relay on the sample library and post the sample "
        "records to it.",
        epilog="Prerequisites: Python 3.12 or newer; make_library.py run first; the port "
        "free. Exit codes: 0 every record answered 200 and the relay stopped with exit 0; "
        "1 a record was refused or unanswered, the run was interrupted before every "
        "record was posted, or the relay stopped with another exit; 2 the library is "
        "missing, the relay's config check refused a value (a bad --port), the relay did "
        "not start, or usage.",
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
    )
    parser.add_argument(
        "--library", type=Path, required=True, metavar="DIR",
        help="the folder make_library.py wrote",
    )  # fmt: skip
    parser.add_argument(
        "--port", type=int, required=True, metavar="N", help="the port the relay binds"
    )
    parser.add_argument(
        "--pause-seconds", type=float, default=8.0, metavar="S",
        help="the pause before each record",
    )  # fmt: skip
    parser.add_argument(
        "--hold-seconds", type=float, default=0.0, metavar="S",
        help="how long to keep serving after the last record; 0 is until interrupted",
    )  # fmt: skip
    return parser


def main(argv: Sequence[str] | None = None, *, seams: Seams | None = None) -> int:
    """Run the sample and return its exit code; `seams` replaces the real ones."""
    args = build_parser().parse_args(argv)
    if not args.library.is_dir():
        print(f"no library at {args.library}: run make_library.py first", flush=True)
        return 2
    with tempfile.TemporaryDirectory(prefix="relay-sample-") as folder:
        return run(args, seams or real_seams(), Path(folder).resolve())


if __name__ == "__main__":  # pragma: no cover - the script entry point
    signal.signal(signal.SIGTERM, interrupt_on_term)
    sys.exit(main())
