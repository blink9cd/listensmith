"""OS subprocess and process-liveness seams for ``windows_adapter``.

Holds the bounded build runner, foreground host runner with graceful interrupt
escalation, and Windows/POSIX PID liveness probe so ``wa_ops`` stays focused on
workflow logic and config/status handling.

Entry point assumptions: imported by ``wa_ops`` after ``store_libs`` puts
``bounded_run`` on ``sys.path``.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from collections.abc import Sequence
from typing import Final, TypeGuard

import bounded_run

#: Upper bound for a ``dotnet build`` or ``dotnet publish`` invocation in seconds.
BUILD_TIMEOUT_S: Final = 300
#: Grace period after ``terminate()`` before escalating to ``kill()`` on Ctrl-C.
_HOST_SHUTDOWN_TIMEOUT_S: Final = 5.0
#: Maximum valid 32-bit Windows PID accepted before probing the OS.
MAX_PID: Final = 0xFFFFFFFF

#: Windows API constants for process liveness probing.
_PROCESS_QUERY_LIMITED_INFORMATION: Final = 0x1000
_STILL_ACTIVE: Final = 259
_ERROR_ACCESS_DENIED: Final = 5


def is_valid_pid(raw_pid: object) -> TypeGuard[int]:
    """Return True when ``raw_pid`` is a non-bool integer in ``1..0xFFFFFFFF``."""
    return (
        isinstance(raw_pid, int)
        and not isinstance(raw_pid, bool)
        and 0 < raw_pid <= MAX_PID
    )


def default_run_command(
    argv: Sequence[str],
) -> int:  # pragma: no cover - real subprocess seam
    """Execute a bounded build/publish command with tree-kill on timeout."""
    completed = bounded_run.run_bounded(
        argv, timeout=BUILD_TIMEOUT_S, inherit_stderr=True
    )
    if completed.stdout:
        sys.stdout.write(completed.stdout)
    return int(completed.returncode)


def default_run_host(
    argv: Sequence[str],
) -> int:  # pragma: no cover - real subprocess seam
    """Run the foreground Windows SMTC host until it exits or is interrupted."""
    with subprocess.Popen(list(argv)) as proc:
        try:
            return int(proc.wait())
        except KeyboardInterrupt:
            proc.terminate()
            try:
                return int(proc.wait(timeout=_HOST_SHUTDOWN_TIMEOUT_S))
            except subprocess.TimeoutExpired:
                proc.kill()
                return int(proc.wait(timeout=_HOST_SHUTDOWN_TIMEOUT_S))


def default_is_pid_alive(
    pid: int,
) -> bool:  # pragma: no cover - real OS liveness seam
    """Return True if process ``pid`` is currently running on this host."""
    if not is_valid_pid(pid):
        return False
    if sys.platform == "win32":
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        open_process = kernel32.OpenProcess
        open_process.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        open_process.restype = ctypes.c_void_p
        get_exit_code = kernel32.GetExitCodeProcess
        get_exit_code.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        get_exit_code.restype = ctypes.c_int
        close_handle = kernel32.CloseHandle
        close_handle.argtypes = [ctypes.c_void_p]
        close_handle.restype = ctypes.c_int
        handle = open_process(_PROCESS_QUERY_LIMITED_INFORMATION, 0, pid)
        if not handle:
            return ctypes.get_last_error() == _ERROR_ACCESS_DENIED
        try:
            exit_code = ctypes.c_uint32(0)
            if not get_exit_code(handle, ctypes.byref(exit_code)):
                return False
            return exit_code.value == _STILL_ACTIVE
        finally:
            close_handle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True
