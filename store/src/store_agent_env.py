"""What every listensmith launchd agent's plist carries beyond PATH: here, nothing.

This is the one seam every role's installer calls: the store's two agents, linernotes'
two, the relay's, whose own PYTHONPATH it would be merged beside, and the Monitor's. Each
agent's environment is PATH alone (and the relay's PYTHONPATH), so the seam returns no
variables; it stays as the one place a further variable would be added.

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

from pathlib import Path

#: The fstab every role's real host hands `agent_environment`: none, as nothing is
#: routed here.
LIVE_FSTAB: Path | None = None


def agent_environment(home: Path, fstab: Path | None) -> dict[str, str]:
    """The variables an agent's plist sets beside PATH: none.

    `home` and `fstab` are the host's, handed in by every installer; neither is read.
    """
    return {}
