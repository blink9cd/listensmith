"""`store_serving`: the log lines and stop signals both servers share."""

from __future__ import annotations

import io
import signal
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _store_fixtures as fixtures  # noqa: E402, F401 - the suite's bootstrap
import store_serving  # noqa: E402 - on sys.path once fixtures is imported

#: How many threads write at once, and how many lines each, in the whole-lines test.
WRITERS = 8
LINES_EACH = 200
#: How long the stop test waits for the helper thread to call `shutdown`.
STOP_WAIT_S = 5.0


class ErrorLineTest(unittest.TestCase):
    """`error_line`: a client that went away is apart from a fault."""

    def test_every_connection_error_reads_client_gone(self) -> None:
        for error in (
            ConnectionResetError(),
            BrokenPipeError(),
            ConnectionAbortedError(),
            ConnectionError(),
        ):
            with self.subTest(error=type(error).__name__):
                self.assertEqual(
                    store_serving.error_line(error),
                    f"client gone {type(error).__name__}",
                )

    def test_any_other_exception_reads_error_and_never_its_message(self) -> None:
        self.assertEqual(store_serving.error_line(OSError(5, "x")), "error OSError")
        self.assertEqual(store_serving.error_line(ValueError("x")), "error ValueError")

    def test_no_exception_reads_error(self) -> None:
        self.assertEqual(store_serving.error_line(None), "error NoneType")


class WriteLineTest(unittest.TestCase):
    """`write_line`: one whole line per call, flushed, whichever thread writes it."""

    def test_a_line_is_written_with_its_newline_and_flushed(self) -> None:
        flushed: list[str] = []

        class Log(io.StringIO):
            def flush(self) -> None:
                flushed.append(self.getvalue())

        log = Log()
        store_serving.write_line(log, "GET / 200")
        self.assertEqual(flushed, ["GET / 200\n"])

    def test_lines_from_many_threads_are_never_interleaved(self) -> None:
        log = io.StringIO()

        def write(number: int) -> None:
            for _ in range(LINES_EACH):
                store_serving.write_line(log, f"writer {number} line")

        threads = [threading.Thread(target=write, args=(n,)) for n in range(WRITERS)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(STOP_WAIT_S)
        lines = log.getvalue().splitlines()
        self.assertEqual(len(lines), WRITERS * LINES_EACH)
        expected = {f"writer {n} line" for n in range(WRITERS)}
        self.assertTrue(set(lines) <= expected)


class StopOnSignalTest(unittest.TestCase):
    """`stop_on_signal`: the handler shuts the server down from another thread."""

    def test_the_handler_calls_shutdown_off_the_signaled_thread(self) -> None:
        called = threading.Event()
        callers: list[threading.Thread] = []

        class Server:
            def shutdown(self) -> None:
                callers.append(threading.current_thread())
                called.set()

        handler = store_serving.stop_on_signal(Server())
        handler(signal.SIGTERM, None)
        self.assertTrue(called.wait(STOP_WAIT_S))
        self.assertIsNot(callers[0], threading.current_thread())

    def test_sigterm_and_sigint_each_stop_the_server(self) -> None:
        self.assertEqual(store_serving.STOP_SIGNALS, (signal.SIGTERM, signal.SIGINT))


class StoppedBySignalsTest(unittest.TestCase):
    """`stopped_by_signals`: the stop handler holds inside the block, and only there."""

    def test_the_handlers_are_set_inside_and_restored_after(self) -> None:
        before = {
            number: signal.getsignal(number) for number in store_serving.STOP_SIGNALS
        }

        class Server:
            def shutdown(self) -> None:
                """Never called: no signal is sent."""

        with store_serving.stopped_by_signals(Server()):
            inside = [signal.getsignal(n) for n in store_serving.STOP_SIGNALS]
        for number, handler in zip(store_serving.STOP_SIGNALS, inside):
            with self.subTest(signal=number):
                self.assertNotEqual(handler, before[number])
                self.assertEqual(signal.getsignal(number), before[number])

    def test_the_handlers_are_restored_when_the_block_raises(self) -> None:
        before = {
            number: signal.getsignal(number) for number in store_serving.STOP_SIGNALS
        }

        class Server:
            def shutdown(self) -> None:
                """Never called: no signal is sent."""

        with (
            self.assertRaises(RuntimeError),
            store_serving.stopped_by_signals(Server()),
        ):
            raise RuntimeError
        for number in store_serving.STOP_SIGNALS:
            self.assertEqual(signal.getsignal(number), before[number])


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest discovery
    unittest.main()
