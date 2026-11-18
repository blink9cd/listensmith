"""The process-level facts the Monitor's commands read: signed_app's injectable `Host`.

The `Host`, its pure `tool_environment` helper, and `real_host` live in signed_app's
`app_host`, shared with every signed app built here; this module names them for the
Monitor's modules, so each reads its host from here.

Entry point assumptions: imported by the Monitor's modules, with `src/`, signed_app's
``src/``, and the shared libraries on `sys.path`, as `mon_libs` arranges.
"""

from __future__ import annotations

from app_host import Host, real_host, tool_environment

__all__ = ["Host", "real_host", "tool_environment"]
