"""`switch_login`: switch a Windows tray's login task on or off.

Mirrors `menubar_kit`'s `mk_switch.switch_own`:
- Switching off disables the task without killing the running tray process (the tray
  itself may invoke this command).
- Switching on deletes the record a Quit left, then enables the task and starts it when it
  is not already running. A record that cannot be deleted leaves the task as it was,
  because a tray started with it there would exit at once.
- Prints one outcome line to `host.out` (``<display_name>: switched on|off``, exit 0; or
  ``<display_name>: could not switch on|off: <reason>`` plus ``ERROR: <reason>`` on
  `host.err`, exit 2).

Entry point assumptions: imported with ``src/`` and ``agent_scheduler`` on ``sys.path``
(arranged by ``tray_kit.py``).
"""

from __future__ import annotations

from typing import Final

import agent_scheduler
from tk_install import TrayHost
from tk_layout import TrayLayout
from tk_swap import clear_closed_record

#: Exit code when the login switch could not be made.
EXIT_CANNOT: Final = 2


def _word(on: bool) -> str:
    """Human-readable switch direction."""
    return "on" if on else "off"


def switch_login(host: TrayHost, layout: TrayLayout, *, on: bool) -> int:
    """Switch *layout*'s login task on or off; returns 0 on success, 2 on failure."""
    direction = _word(on)
    try:
        reading = host.scheduler.read(layout.job_name)
        if reading.state is agent_scheduler.JobState.ABSENT:
            raise agent_scheduler.SchedulerError(
                f"{host.scheduler.label} {layout.job_name} is not installed"
            )
        if reading.state is agent_scheduler.JobState.UNKNOWN:
            raise agent_scheduler.SchedulerError(
                reading.why or f"cannot read {host.scheduler.label} {layout.job_name}"
            )
        if on:
            clear_closed_record(host.local_app_data, layout.paths(host.local_app_data))
        host.scheduler.set_enabled(layout.job_name, on)
        if on:
            after = host.scheduler.read(layout.job_name)
            if after.running is not True:
                host.scheduler.start(layout.job_name)
    except (agent_scheduler.SchedulerError, ValueError, OSError) as error:
        print(
            f"{layout.display_name}: could not switch {direction}: {error}",
            file=host.out,
        )
        print(f"ERROR: {error}", file=host.err)
        return EXIT_CANNOT
    print(f"{layout.display_name}: switched {direction}", file=host.out)
    return 0
