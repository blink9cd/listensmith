"""What the store's endpoint and the relay's server share: log lines and stop signals.

`write_line` puts one whole line on a log stream under one process-wide lock, so threads
writing one stream never interleave its lines. `error_line` is the line an exception a
request met is logged as: its type name only, since its message may carry content.
`stop_on_signal` turns each of `STOP_SIGNALS` into a clean shutdown, and
`stopped_by_signals` holds that handler for a block, restoring the old ones after.

Entry point assumptions: imported only; no side effects until a function is called.
"""

from __future__ import annotations

import signal
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from types import FrameType
from typing import Final, Protocol, TextIO

#: One lock for every log line, whichever thread or module writes it.
_LOG_LOCK: Final = threading.Lock()
#: The signals that stop a server cleanly: launchd's stop, and Control-C.
STOP_SIGNALS: Final = (signal.SIGTERM, signal.SIGINT)


class Stoppable(Protocol):
    """A server `stop_on_signal` can stop: `socketserver.BaseServer`, say."""

    def shutdown(self) -> None:
        """Stop `serve_forever`, waiting until it returns."""


def write_line(log: TextIO, line: str) -> None:
    """One whole line on `log`, flushed, whichever thread writes it."""
    with _LOG_LOCK:
        log.write(line + "\n")
        log.flush()


def error_line(error: BaseException | None) -> str:
    """The log line for an exception a request met: its type name only.

    Its message may carry content, so it is never written. A client that went away (a
    reset, a broken pipe, an abort) is an expected event, not a fault, so it reads
    `client gone <type>`, apart from every other `error <type>`.
    """
    kind = "client gone" if isinstance(error, ConnectionError) else "error"
    return f"{kind} {type(error).__name__}"


def stop_on_signal(server: Stoppable) -> Callable[[int, FrameType | None], None]:
    """A signal handler that shuts `server` down from a helper thread.

    `shutdown` waits for `serve_forever` to return, and the handler runs on the thread
    serving, so calling it there would wait forever.
    """

    def handler(_signum: int, _frame: FrameType | None) -> None:
        threading.Thread(target=server.shutdown, daemon=True).start()

    return handler


@contextmanager
def stopped_by_signals(server: Stoppable) -> Iterator[None]:
    """Hold `stop_on_signal(server)` for each of `STOP_SIGNALS` inside the block.

    However the block ends, each signal's previous handler is back after it.
    """
    handler = stop_on_signal(server)
    previous = {number: signal.signal(number, handler) for number in STOP_SIGNALS}
    try:
        yield
    finally:
        for number, old in previous.items():
            signal.signal(number, old)
