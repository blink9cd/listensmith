"""macOS AppleScript execution with a bounded serial worker and clean wedge recovery.

On macOS, executes AppleScript via a dedicated-thread cached in-process `NSAppleScript`
runner (~5-10 ms per command), falling back to `/usr/bin/osascript` via `rl_health`.
An Apple Event `-1712` timeout (`subprocess.TimeoutExpired`) leaves the healthy worker
alive and keeps its compiled script cache; only a genuinely wedged worker (`queue.Empty`
after `RUNNER_WAIT_TIMEOUT_S`) raises `WorkerWedgedError`, signals the worker to exit
once its in-flight call returns, and drops the cached runner.

Entry point assumptions: imported only, with `src/` on `sys.path` via `rl_libs`.
"""

from __future__ import annotations

import queue
import subprocess
import sys
import threading
from collections.abc import Callable
from typing import Final, Protocol

import rl_health

#: Hard per-call timeout on `/usr/bin/osascript` and AppleScript `with timeout`.
CONTROL_TIMEOUT_S: Final = 5.0
#: Margin past `CONTROL_TIMEOUT_S` before declaring the worker thread wedged.
#: 5.0 + 0.5 = 5.5 s stays strictly below Monitor's 6.0 s HTTP timeout.
RUNNER_WAIT_MARGIN_S: Final = 0.5
#: Total wait on the serial worker reply queue before abandoning it as wedged.
RUNNER_WAIT_TIMEOUT_S: Final = CONTROL_TIMEOUT_S + RUNNER_WAIT_MARGIN_S

_AE_TIMEOUT_ERR: Final = -1712
_NS_SELECTORS: Final = (
    b"stringWithUTF8String:",
    b"alloc",
    b"initWithSource:",
    b"executeAndReturnError:",
    b"stringValue",
    b"UTF8String",
    b"release",
    b"objectForKey:",
    b"intValue",
)


class WorkerWedgedError(subprocess.TimeoutExpired):
    """Raised when the serial AppleScript worker thread fails to answer in time."""


class _ScriptRunner(Protocol):
    """Minimal protocol for a script runner cached by `RunnerPool`."""

    def run(self, script: str) -> tuple[int, str]:
        """Run `script` and return `(exit_code, stdout)`."""


class SerialWorker:
    """Dedicated single-thread serial runner with clean stop when wedged."""

    def __init__(
        self,
        exec_fn: Callable[[str], tuple[int, str]],
        *,
        timeout_s: float = RUNNER_WAIT_TIMEOUT_S,
    ) -> None:
        """Start a daemon worker thread executing `exec_fn` serially."""
        self._exec_fn = exec_fn
        self._timeout_s = timeout_s
        self._stopped = threading.Event()
        self._jobs: queue.Queue[
            tuple[str, queue.Queue[tuple[int, str] | BaseException]] | None
        ] = queue.Queue()
        self._thread = threading.Thread(
            target=self._loop, name="rl-nsapplescript", daemon=True
        )
        self._thread.start()

    def _loop(self) -> None:
        """Run queued jobs until `stop()` is signaled."""
        while not self._stopped.is_set():
            item = self._jobs.get()
            if item is None:
                return
            script, reply = item
            try:
                reply.put(self._exec_fn(script))
            except BaseException as exc:
                reply.put(exc)

    def stop(self) -> None:
        """Signal the worker to exit once any in-flight job completes."""
        self._stopped.set()
        self._jobs.put(None)

    def is_alive(self) -> bool:
        """Whether the worker thread is still running."""
        return self._thread.is_alive()

    def join(self, timeout: float | None = None) -> None:
        """Wait up to `timeout` seconds for the worker thread to exit."""
        self._thread.join(timeout=timeout)

    def run(self, script: str) -> tuple[int, str]:
        """Dispatch `script` to the worker; raise `WorkerWedgedError` if it stalls."""
        reply: queue.Queue[tuple[int, str] | BaseException] = queue.Queue(maxsize=1)
        self._jobs.put((script, reply))
        try:
            outcome = reply.get(timeout=self._timeout_s)
        except queue.Empty as exc:
            self.stop()
            raise WorkerWedgedError(["NSAppleScript"], CONTROL_TIMEOUT_S) from exc
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class _NSAppleScriptRunner:  # pragma: no cover - macOS Objective-C runtime host seam
    """Dedicated-thread cached in-process `NSAppleScript` runner (~5-10 ms per command)."""

    def __init__(self) -> None:
        """Load libobjc/Foundation and start a single serial worker with autorelease pools."""
        import ctypes
        from ctypes import POINTER, c_char_p, c_int, c_void_p

        objc = ctypes.cdll.LoadLibrary("/usr/lib/libobjc.dylib")
        ctypes.cdll.LoadLibrary(
            "/System/Library/Frameworks/Foundation.framework/Foundation"
        )
        objc.objc_getClass.argtypes = objc.sel_registerName.argtypes = [c_char_p]
        objc.objc_getClass.restype = objc.sel_registerName.restype = c_void_p
        objc.objc_autoreleasePoolPush.argtypes = []
        objc.objc_autoreleasePoolPush.restype = c_void_p
        objc.objc_autoreleasePoolPop.argtypes = [c_void_p]
        self._objc, self._c_void_p, self._byref = objc, c_void_p, ctypes.byref
        self._cls_str = objc.objc_getClass(b"NSString")
        self._cls_script = objc.objc_getClass(b"NSAppleScript")
        self._sel = {n: objc.sel_registerName(n) for n in _NS_SELECTORS}
        msg = ("objc_msgSend", objc)
        self._send_0 = ctypes.CFUNCTYPE(c_void_p, c_void_p, c_void_p)(msg)
        self._send_void = ctypes.CFUNCTYPE(None, c_void_p, c_void_p)(msg)
        self._send_1 = ctypes.CFUNCTYPE(c_void_p, c_void_p, c_void_p, c_void_p)(msg)
        self._send_s = ctypes.CFUNCTYPE(c_void_p, c_void_p, c_void_p, c_char_p)(msg)
        self._send_e = ctypes.CFUNCTYPE(
            c_void_p, c_void_p, c_void_p, POINTER(c_void_p)
        )(msg)
        self._send_cstr = ctypes.CFUNCTYPE(c_char_p, c_void_p, c_void_p)(msg)
        self._send_int = ctypes.CFUNCTYPE(c_int, c_void_p, c_void_p)(msg)
        self._cache: dict[str, object] = {}
        self._worker = SerialWorker(self._exec_pooled)

    def _error_code(self, err_dict: object) -> int | None:
        """Extract `NSAppleScriptErrorNumber` from `err_dict`, or None."""
        if not err_dict:
            return None
        key = self._send_s(
            self._cls_str,
            self._sel[b"stringWithUTF8String:"],
            b"NSAppleScriptErrorNumber",
        )
        num = self._send_1(err_dict, self._sel[b"objectForKey:"], key) if key else None
        return int(self._send_int(num, self._sel[b"intValue"])) if num else None

    def _exec_pooled(self, script: str) -> tuple[int, str]:
        """Run `script` on the worker thread inside an active autorelease pool."""
        pool = self._objc.objc_autoreleasePoolPush()
        try:
            return self._exec_on_worker(script)
        finally:
            self._objc.objc_autoreleasePoolPop(pool)

    def _exec_on_worker(self, script: str) -> tuple[int, str]:
        """Compile/cache and execute `script` on the worker thread."""
        cached = self._cache.get(script)
        ephemeral = False
        if cached is None:
            ns_src = self._send_s(
                self._cls_str,
                self._sel[b"stringWithUTF8String:"],
                script.encode("utf-8"),
            )
            alloc = (
                self._send_0(self._cls_script, self._sel[b"alloc"]) if ns_src else None
            )
            obj = (
                self._send_1(alloc, self._sel[b"initWithSource:"], ns_src)
                if alloc
                else None
            )
            if not obj:
                return 1, ""
            if len(self._cache) < 8 and "set player position" not in script:
                self._cache[script] = obj
            else:
                ephemeral = True
            cached = obj
        err = self._c_void_p()
        desc = self._send_e(
            cached, self._sel[b"executeAndReturnError:"], self._byref(err)
        )
        if ephemeral:
            self._send_void(cached, self._sel[b"release"])
        if not desc:
            if self._error_code(err.value) == _AE_TIMEOUT_ERR:
                raise subprocess.TimeoutExpired(["NSAppleScript"], CONTROL_TIMEOUT_S)
            return 1, ""
        ns_val = self._send_0(desc, self._sel[b"stringValue"])
        raw = self._send_cstr(ns_val, self._sel[b"UTF8String"]) if ns_val else None
        return 0, (raw.decode("utf-8", errors="replace") if raw else "")

    def run(self, script: str) -> tuple[int, str]:
        """Dispatch `script` to the serial worker thread and return `(code, stdout)`."""
        return self._worker.run(script)


class RunnerPool:
    """Caches an in-process macOS runner, dropping it only when wedged."""

    def __init__(
        self,
        *,
        factory: Callable[[], _ScriptRunner],
        fallback: Callable[[str], tuple[int, str]],
        is_darwin: Callable[[], bool] = lambda: sys.platform == "darwin",
    ) -> None:
        """Manage one lazy runner from `factory` on macOS, else `fallback`."""
        self._factory = factory
        self._fallback = fallback
        self._is_darwin = is_darwin
        self._runner: _ScriptRunner | None = None
        self._unavailable = False

    def run(self, script: str) -> tuple[int, str]:
        """Run `script` via the cached runner, dropping it only on `WorkerWedgedError`."""
        if self._is_darwin() and not self._unavailable:
            try:
                if self._runner is None:
                    self._runner = self._factory()
                return self._runner.run(script)
            except WorkerWedgedError:
                # Abandon a wedged worker thread so future clicks do not queue behind it.
                self._runner = None
                raise
            except OSError:
                self._unavailable = True
        return self._fallback(script)


def _fallback_osascript(
    script: str,
) -> tuple[int, str]:  # pragma: no cover - real host osascript seam
    """Execute `script` via `/usr/bin/osascript` bounded by `CONTROL_TIMEOUT_S`."""
    return rl_health.real_runner()(
        ["/usr/bin/osascript", "-e", script], CONTROL_TIMEOUT_S
    )


_DEFAULT_POOL: Final = RunnerPool(
    factory=_NSAppleScriptRunner, fallback=_fallback_osascript
)


def run_osascript(
    script: str,
) -> tuple[int, str]:  # pragma: no cover - real host osascript seam
    """Execute `script` via cached in-process NSAppleScript on macOS, else `/usr/bin/osascript`."""
    return _DEFAULT_POOL.run(script)
