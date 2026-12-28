"""The `/status` board: each listensmith piece's own `status --json`, gathered off the request.

`StatusBoard` asks each piece the way the Listensmith Monitor's `StatusCommands` does:
`<python> <scrobbler> status --json` for the scrobbler when `relay.toml` names its
script (omitted otherwise), then `<python> <listensmith.py> <tool> status --json` for the
relay, the store, and linernotes, in the Monitor's order, each bounded by
`COMMAND_TIMEOUT_S` (the Monitor's own limit).

The commands run on the board's one refresher thread, never on a request's: `answer`
returns the newest gathered result at once (`"pieces": []` before the first), and asks
the refresher for a new one when that result is `STATUS_TTL_S` old or older, so the
pieces are asked at most once per `STATUS_TTL_S` however many pages ask, and not at all
while nobody does. The server starts the board when it serves and closes it when it
stops (`rl_server.serve_until_stopped`); `close` stops the refresher between commands and
waits for it at most `CLOSE_WAIT_S`, well inside launchd's grace for a stopping agent, then
kills the tree of a command still running. That kill is the board's own: each command
starts in a session of its own, beyond launchd's kill of the relay's process group, and
the refresher, a daemon thread, dies with the relay before the command's timeout comes.

Each answer is read as the Monitor reads one (`HealthBoard.swift`): one that cannot
start, is not status JSON, names another tool, or disagrees with its exit code
becomes a `cannot judge` piece whose summary says why, in the Monitor's words; any other
failure of one command is that piece's `cannot judge`, named by class. A piece
carries its verdict, summary, and rows exactly as its `status --json` gave them, and the
Monitor's display name. A command that only ran out of time, stopped here at its limit or
saying so itself with exit 75, says nothing about its piece, which keeps its last answer
(`rl_patience`).

Entry point assumptions: imported only, with `src/` on `sys.path` through `rl_libs`. The
command runner is injected, so tests start no process but the live tests of the real one.
"""

from __future__ import annotations

import contextlib
import json
import subprocess
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Final, TypedDict

import rl_libs  # noqa: F401 - puts bounded_run and launchd_agent on sys.path
from rl_patience import LastAnswers, PieceJson

from bounded_run import kill_tree, stream_bounded
from launchd_agent import EXIT_TIMED_OUT

#: The longest the newest gather is answered before an answer asks for another.
STATUS_TTL_S: Final = 30.0
#: How long one piece's status command may run: the Monitor's own limit.
COMMAND_TIMEOUT_S: Final = 60.0
#: How long `close` waits for the refresher, which stops between commands. Kept far
#: below a command's own limit, since launchd kills the relay 20 s after asking it to
#: stop: past this the refresher is abandoned, a daemon thread, and `close` kills the
#: tree of the command it was running, which the tree kill bounds by its own limit
#: (`KILL_TIMEOUT_SECONDS`, 10 s), so `close` takes at most about 13 s.
CLOSE_WAIT_S: Final = 3.0
#: How long the idle refresher sleeps between looks at its flags.
IDLE_WAIT_S: Final = 60.0
#: The most characters of output read as a status answer; past it the answer is refused
#: as not status JSON. A status answer is a few hundred characters.
MAX_ANSWER_CHARS: Final = 64 * 1024
#: The most bytes the real runner reads of a command's output: one past the most that
#: `MAX_ANSWER_CHARS` characters of UTF-8 can take, so a longer answer still decodes past
#: that limit and is refused, and the rest is never read (its tree is killed instead).
MAX_ANSWER_BYTES: Final = 4 * MAX_ANSWER_CHARS + 1
#: How the real runner decodes a command's output: a stray byte is replaced, not raised.
ANSWER_ENCODING: Final = "utf-8"
#: The status JSON format this board reads, as the Monitor reads only it.
STATUS_FORMAT: Final = 1
#: The `/status` answer's own version.
FORMAT: Final = 1
#: The Monitor's verdict for a piece with no usable answer.
CANNOT_JUDGE: Final = "cannot judge"
#: The scrobbler piece, run from its own script when configured.
SCROBBLER_PIECE: Final = ("scrobbler", "Scrobbler")
#: The pieces run through `listensmith.py`, in the Monitor's order.
DISPATCHED_PIECES: Final = (
    ("relay", "Relay"),
    ("store", "Store"),
    ("linernotes", "Linernotes"),
)
#: Each piece the relay can ask, in the Monitor's order, with the Monitor's display name.
PIECES: Final = (SCROBBLER_PIECE, *DISPATCHED_PIECES)
#: The family's dispatcher, `listensmith.py`, two folders above `src/`.
DISPATCHER: Final = Path(__file__).resolve().parents[2] / "listensmith.py"

#: One piece's command: its tool, and the argv that asks it.
Command = tuple[str, tuple[str, ...]]
#: Runs one argv within a timeout: its exit code and stdout. Raises
#: `subprocess.TimeoutExpired` past the timeout and `OSError` when it cannot start.
Runner = Callable[[Sequence[str], float], tuple[int, str]]


class SlowError(Exception):
    """A status command only ran out of time, which says nothing about its piece."""


class StatusJson(TypedDict):
    """The `/status` answer."""

    format: int
    pieces: list[PieceJson]


def status_commands(
    python: str,
    dispatcher: Path = DISPATCHER,
    *,
    scrobbler: Path | None = None,
) -> tuple[Command, ...]:
    """Each piece's status command, run by `python`, in the Monitor's order.

    When `scrobbler` is set, it comes first, run from its own script; when None, the
    Scrobbler row is omitted.
    """
    head: tuple[Command, ...] = (
        ((SCROBBLER_PIECE[0], (python, str(scrobbler), "status", "--json")),)
        if scrobbler is not None
        else ()
    )
    dispatched = tuple(
        (tool, (python, str(dispatcher), tool, "status", "--json"))
        for tool, _ in DISPATCHED_PIECES
    )
    return (*head, *dispatched)


class TreeRunner:
    """The real runner, which holds the running command's pid for `cancel` to kill.

    Each command runs through `bounded_run.stream_bounded`, which kills its whole tree at
    its timeout; `cancel` kills it sooner. `env` None is this process's environment, so
    the relay's own `PYTHONPATH` reaches each command.
    """

    def __init__(
        self,
        env: Mapping[str, str] | None = None,
        *,
        max_bytes: int = MAX_ANSWER_BYTES,
    ) -> None:
        """A runner starting each command with `env`, capping stdout at `max_bytes`."""
        self.env = env
        self.max_bytes = max_bytes
        # Guards the two fields below: a command's start and `cancel` race on them.
        self._lock = threading.Lock()
        self._pid: int | None = None
        self._canceled = False

    def __call__(self, argv: Sequence[str], timeout: float) -> tuple[int, str]:
        """Run `argv` within `timeout`: its exit code and stdout, read to `self.max_bytes`.

        Leaving the stream before its end, past that many bytes, kills the tree.
        """
        try:
            with stream_bounded(argv, timeout=timeout, env=self.env) as stream:
                self._hold(stream.pid)
                output = stream.read(self.max_bytes)
        finally:
            with self._lock:
                self._pid = None
        code = stream.returncode
        if code is None:  # pragma: no cover - the stream raises TimeoutExpired first
            raise subprocess.TimeoutExpired(list(argv), timeout)
        return code, output.decode(ANSWER_ENCODING, errors="replace")

    def _hold(self, pid: int) -> None:
        """Note `pid` as the running command's; kill its tree at once after a `cancel`."""
        with self._lock:
            self._pid = pid
            canceled = self._canceled
        if canceled:
            # Started past `cancel` (its turn's stop check came first): end it now too.
            self._kill(pid)

    def cancel(self) -> None:
        """Kill the running command's tree, and the tree of any command started after."""
        with self._lock:
            self._canceled = True
            pid = self._pid
        if pid is not None:
            self._kill(pid)

    @staticmethod
    def _kill(pid: int) -> None:
        """Kill `pid`'s tree; a kill that cannot run leaves it to its command's timeout."""
        # OSError: a process-group kill failing other than for a gone or foreign group.
        # ValueError: a pid the tree kill refuses (one not leading its own group). Either
        # way nothing better is left to a stopping relay, and the stream's own deadline
        # still kills the tree while the relay lives. The relay runs on macOS only, where
        # no other exception is raised here.
        with contextlib.suppress(OSError, ValueError):
            kill_tree(pid)


def real_runner(
    env: Mapping[str, str] | None = None,
    *,
    max_bytes: int = MAX_ANSWER_BYTES,
) -> TreeRunner:
    """The real runner, starting each command with `env` (this process's when None)."""
    return TreeRunner(env, max_bytes=max_bytes)


def unjudged(tool: str, problem: str) -> PieceJson:
    """A piece with no usable answer: `cannot judge`, `problem` its summary, no rows."""
    name = dict(PIECES)[tool]
    return {"tool": tool, "name": name, "verdict": CANNOT_JUDGE, "summary": problem,
            "rows": []}  # fmt: skip


def _rows(value: object) -> list[list[str]] | None:
    """`value` as rows of two strings each, or None when it is not that."""
    if not isinstance(value, list):
        return None
    rows = []
    for row in value:
        if not (isinstance(row, list) and len(row) == 2):  # noqa: PLR2004 - a label and a value
            return None
        if not all(isinstance(part, str) for part in row):
            return None
        rows.append(list(row))
    return rows


def _decoded(output: str) -> dict[str, object] | None:
    """`output` as a status answer's object of this format, or None when it is not one."""
    if len(output) > MAX_ANSWER_CHARS:
        return None
    try:
        document = json.loads(output)
    except (ValueError, RecursionError):
        return None
    if not isinstance(document, dict) or document.get("format") != STATUS_FORMAT:
        return None
    return document


def piece_of(tool: str, code: int, output: str) -> PieceJson:
    """The piece `tool`'s command gave, exiting `code` with `output`, read as the Monitor does.

    SlowError when it is the tool's own answer that it only ran out of time.
    """
    document = _decoded(output)
    not_json = f"the answer was not status JSON (exit {code})"
    if document is None:
        return unjudged(tool, not_json)
    verdict, summary = document.get("verdict"), document.get("summary")
    exit_code, rows = document.get("exit_code"), _rows(document.get("rows"))
    if not (isinstance(verdict, str) and isinstance(summary, str)):
        return unjudged(tool, not_json)
    if type(exit_code) is not int or rows is None:
        return unjudged(tool, not_json)
    if document.get("tool") != tool:
        return unjudged(tool, f"the answer was for {document.get('tool')}, not {tool}")
    if exit_code != code:
        return unjudged(
            tool, f"the answer says exit {exit_code} but the command exited {code}"
        )
    if code == EXIT_TIMED_OUT:
        raise SlowError
    return {"tool": tool, "name": dict(PIECES)[tool], "verdict": verdict,
            "summary": summary, "rows": rows}  # fmt: skip


def ask(tool: str, argv: Sequence[str], run: Runner) -> PieceJson:
    """Run `tool`'s status command through `run` and read its answer.

    SlowError when the command, or the tool itself, only ran out of time.
    """
    try:
        code, output = run(argv, COMMAND_TIMEOUT_S)
    except subprocess.TimeoutExpired as error:
        raise SlowError from error
    except OSError as error:
        # The class only: an OSError's message can carry the interpreter's path.
        return unjudged(
            tool, f"the status command could not start: {type(error).__name__}"
        )
    except Exception as error:  # noqa: BLE001 - one command's failure is its piece's
        # Any other failure of this one command (a `SubprocessError`, a `ValueError`
        # decoding its output, a runner's defect) is that piece's, by class only, so
        # the refresher thread lives on to gather the next time.
        return unjudged(tool, f"the status command failed: {type(error).__name__}")
    return piece_of(tool, code, output)


def gather(
    commands: Sequence[Command],
    run: Runner,
    stopping: Callable[[], bool],
    answers: LastAnswers,
) -> list[PieceJson]:
    """Each piece in order, a slow one from `answers`; stops early once `stopping()`."""
    pieces = []
    for tool, argv in commands:
        if stopping():
            break
        try:
            piece = answers.answered(ask(tool, argv, run))
        except SlowError:
            piece = answers.slow(tool, dict(PIECES)[tool])
        pieces.append(piece)
    return pieces


class StatusBoard:
    """The newest gather of every piece's status, refreshed on its own thread."""

    def __init__(
        self,
        *,
        commands: Sequence[Command] = (),
        run: Runner | None = None,
        cancel: Callable[[], None] | None = None,
        clock: Callable[[], float] = time.time,
        awake: Callable[[], float] = time.monotonic,
        ttl_s: float = STATUS_TTL_S,
    ) -> None:
        """A board asking `commands` through `run` (the real runner when None).

        `cancel` kills the command `run` is running, for `close` to call on one it
        abandons; the real runner's own `cancel` when `run` is None, else nothing.
        `clock`, the wall clock, times the gathers and dates each answer; `awake` counts
        how long a piece is slow. With no commands it never starts a thread and answers no pieces.
        """
        self.commands = tuple(commands)
        if run is None:
            runner = real_runner()
            run, cancel = runner, runner.cancel
        self.run = run
        self.cancel = cancel
        self.clock = clock
        self.ttl_s = ttl_s
        # Only the refresher thread touches it.
        self._answers = LastAnswers(clock=clock, awake=awake)
        # Guards every field below; the refresher waits on it for a request or a stop.
        self._turn = threading.Condition()
        self._pieces: list[PieceJson] = []
        self._gathered_at: float | None = None
        self._wanted = False
        # True while the refresher gathers, so a request then asks for no second gather.
        self._gathering = False
        self._stopping = False
        self._thread: threading.Thread | None = None
        #: How many gathers have finished, for a test to wait on.
        self.gathers = 0

    @property
    def running(self) -> bool:
        """Whether the refresher thread is alive."""
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        """Start the refresher; nothing to do with no commands or one already started."""
        if not self.commands or self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._refresh_until_stopped,
            name="listensmith-relay-status",
            daemon=True,  # bounded by close(); never keeps a stopping process alive
        )
        self._thread.start()

    def close(self) -> None:
        """Stop the refresher after its current command, waiting at most `CLOSE_WAIT_S`, then kill.

        A command still running then is not waited out, so a stopping relay ends within
        launchd's grace: the thread is a daemon, and `cancel` kills the command's tree,
        which runs in a session of its own and so outlives the relay otherwise.
        """
        with self._turn:
            self._stopping = True
            self._turn.notify_all()
        if self._thread is None:
            return
        self._thread.join(timeout=CLOSE_WAIT_S)
        if self._thread.is_alive() and self.cancel is not None:
            self.cancel()

    def _is_stale(self) -> bool:
        """True when no gather is held, or it is `ttl_s` old, or the clock went back."""
        if self._gathered_at is None:
            return True
        return not 0 <= self.clock() - self._gathered_at < self.ttl_s

    def answer(self) -> StatusJson:
        """The newest gather at once; a stale one also asks the refresher for another."""
        with self._turn:
            if self._is_stale() and not self._gathering:
                self._wanted = True
                self._turn.notify_all()
            return {"format": FORMAT, "pieces": list(self._pieces)}

    def _next_turn(self) -> bool:
        """Wait for a request or a stop; True to gather, False to stop."""
        with self._turn:
            while not (self._stopping or self._wanted):
                self._turn.wait(IDLE_WAIT_S)
            self._wanted = False
            self._gathering = not self._stopping
            return self._gathering

    def _refresh_until_stopped(self) -> None:
        """The refresher: one gather per request for a stale result, until stopped."""
        while self._next_turn():
            pieces = None
            try:
                pieces = gather(
                    self.commands, self.run, lambda: self._stopping, self._answers
                )
            finally:
                # Reset even when a gather raises (only a defect can, since `ask` reads
                # every command's failure as a piece), so no flag outlives the thread.
                with self._turn:
                    if pieces is not None and not self._stopping:
                        self._pieces, self._gathered_at = pieces, self.clock()
                    self._gathering = False
                    self.gathers += 1
