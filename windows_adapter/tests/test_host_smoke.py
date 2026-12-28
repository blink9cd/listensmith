"""Black-box smoke tests for the compiled ``WindowsAdapter.Host.exe`` binary.

Locates the built host executable via ``wa_ops.locate_host_exe`` and invokes it
directly with ``--help`` and invalid CLI arguments to verify exit codes, usage
formatting, and runtime-derived program name without touching SMTC or host state.

Entry point assumptions: loaded via ``test_windows_adapter.py`` or ``unittest``
after ``dotnet build app/WindowsAdapter.slnx -c Release -warnaserror``.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_TESTS_DIR = Path(__file__).resolve().parent
_ADAPTER_DIR = _TESTS_DIR.parent
if str(_ADAPTER_DIR) not in sys.path:
    sys.path.insert(0, str(_ADAPTER_DIR))

import windows_adapter  # noqa: E402, F401 - bootstraps src/ and store_libs on sys.path
import store_libs  # noqa: E402 - locates shared bounded_run utility
import wa_ops  # noqa: E402 - locates compiled host executable

_BOUNDED_RUN_DIR = str(
    store_libs.root_library("bounded_run", Path(store_libs.__file__).resolve())
)
if _BOUNDED_RUN_DIR not in sys.path:
    sys.path.append(_BOUNDED_RUN_DIR)

import bounded_run  # noqa: E402 - tree-killing bounded subprocess runner

_SMOKE_TIMEOUT_S = 15


@unittest.skipUnless(
    sys.platform == "win32", "WindowsAdapter.Host.exe only runs on Windows"
)
class HostExecutableSmokeTest(unittest.TestCase):
    """Black-box CLI smoke checks against the built ``WindowsAdapter.Host.exe``."""

    def _host_exe(self) -> Path:
        exe = wa_ops.locate_host_exe(_ADAPTER_DIR)
        self.assertIsNotNone(
            exe,
            "WindowsAdapter.Host.exe was not found; build app/WindowsAdapter.slnx first.",
        )
        assert exe is not None
        return exe

    def test_help_exits_zero_and_prints_options_and_prerequisites(self) -> None:
        exe = self._host_exe()
        completed = bounded_run.run_bounded(
            [str(exe), "--help"],
            timeout=_SMOKE_TIMEOUT_S,
        )
        self.assertEqual(completed.returncode, 0, msg=completed.stderr)
        self.assertIn("--config", completed.stdout)
        self.assertIn("Prerequisites:", completed.stdout)
        self.assertIn(wa_ops.DEFAULT_CONFIG_DISPLAY, completed.stdout)
        self.assertIn(exe.name, completed.stdout)

    def test_unknown_flag_exits_two(self) -> None:
        exe = self._host_exe()
        completed = bounded_run.run_bounded(
            [str(exe), "--unknown-flag"],
            timeout=_SMOKE_TIMEOUT_S,
        )
        self.assertEqual(completed.returncode, 2)
        self.assertIn("ERROR:", completed.stderr)

    def test_missing_config_value_exits_two(self) -> None:
        exe = self._host_exe()
        completed = bounded_run.run_bounded(
            [str(exe), "--config"],
            timeout=_SMOKE_TIMEOUT_S,
        )
        self.assertEqual(completed.returncode, 2)
        self.assertIn("ERROR:", completed.stderr)
