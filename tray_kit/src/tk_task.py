"""Hold a tray's old task still while its copy is replaced, and put it back on failure.

`tk_install` switches the task off and stops its copy with `stop_old_copy`, and switches it
on again with `switch_back_on` when a later step fails. The stop is decided from a read taken
after the switch, because until then the task's timer can start the tray at any moment.

Entry point assumptions: imported with ``src/``, ``agent_scheduler`` and ``schtasks_agent``
on ``sys.path`` (arranged by ``tray_kit.py``).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Final, TextIO

import agent_scheduler
import schtasks_agent

#: What a scheduler call can raise: a job or file it refuses, as well as its own error.
SCHEDULER_FAILURES: Final = (agent_scheduler.SchedulerError, ValueError, OSError)


def unreadable(
    scheduler: agent_scheduler.Scheduler, reading: agent_scheduler.JobReading
) -> str | None:
    """The error for a *reading* with no known state, or None when it has one."""
    if reading.state is not agent_scheduler.JobState.UNKNOWN:
        return None
    return f"cannot read current {scheduler.label}: {reading.why or 'unknown state'}"


def stop_old_copy(
    scheduler: agent_scheduler.Scheduler,
    stop_task: Callable[[str], None],
    job_name: str,
    reading: agent_scheduler.JobReading,
    *,
    was_on: bool,
) -> str | None:
    """Switch the old task off if it *was_on*, and stop its copy; return an error or None.

    A task that was already off can still have a copy running, which *reading* shows.
    """
    if was_on:
        try:
            scheduler.set_enabled(job_name, False)
        except SCHEDULER_FAILURES as error:
            return f"could not switch off the old task: {error}"
        # The timer may have started the tray since *reading*, and Windows refuses to rename
        # a running tray's folder, so only a read taken now shows what to stop.
        reading = scheduler.read(job_name)
        failure = unreadable(scheduler, reading)
        if failure is not None:
            return failure
    if reading.running is True:
        try:
            stop_task(job_name)
        except (schtasks_agent.SchtasksError, OSError) as error:
            return f"could not stop running tray: {error}"
    return None


def switch_back_on(
    scheduler: agent_scheduler.Scheduler, job_name: str, err: TextIO
) -> None:
    """Switch the old task on again after a failed update; a failure only warns."""
    try:
        scheduler.set_enabled(job_name, True)
    except SCHEDULER_FAILURES as error:
        print(
            f"WARNING: could not switch {scheduler.label} {job_name} back on: {error}",
            file=err,
        )
