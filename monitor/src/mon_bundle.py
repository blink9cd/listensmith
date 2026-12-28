"""`build`: compile the Monitor's package, assemble the `.app` bundle, and sign and verify it.

The build runs ``swift build -c release`` on the package under ``app/`` beside the entry
script, into a private scratch folder inside the Monitor's data folder (never into the
checkout, as swift_gate builds, and never under a shared temporary folder where another
user could swap the product before it is signed), and assembles
``<out>/<app name>/Contents/{MacOS/<executable>, Info.plist, Resources/AppIcon.icns}``.
With an identity it then signs the bundle and verifies the signature.

The kit's `mk_bundle` builds, signs, and verifies; a signed build's `--out` folder is
made 0700 when missing and judged before the compile. This module supplies the Monitor's
values: its package and `OPTIONS`, the one set of bundle options `build` and `install`
both pass, so the two never build differently. The Info.plist marks a menu-bar app
(`LSUIElement`, which `app_bundle.info_plist` sets by default), allows plain http to local
addresses only (`NSAllowsLocalNetworking`), since the app reads the relay on 127.0.0.1,
and gives the iCloud Drive prompt its reason (`NSFileProviderDomainUsageDescription`).
The Monitor drives no other app, so its Automation prompt is a plain statement of that,
which macOS never shows unless the app sends an Apple event. `icon_resources` draws the
app's icon into the build's scratch folder, for the bundle's ``Resources/``.

The signing identity is a local setting, read by swift_gate's own reader from a file that
must live outside every checkout. It is never printed: it is shown only by
`render_identity`, and every codesign output passes through `redact` first.

A refusal is `Refused` (exit 2); a build, sign, or verify that fails is `BuildFailed`
(exit 1). Both carry a message that is safe to print.

Entry point assumptions: imported by the Monitor's modules, with `src/`, the kit's
``src/``, signed_app's ``src/``, and the shared libraries on `sys.path`.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Final

import app_icon
import mk_bundle
from app_bundle import BuildFailed, Refused
from app_host import Host
from mk_layout import Layout

__all__ = [
    "APP_PACKAGE_DIRNAME",
    "AUTOMATION_PROMPT",
    "ICLOUD_DRIVE_PROMPT",
    "OPTIONS",
    "BuildFailed",
    "Refused",
    "app_package",
    "icon_resources",
    "info_plist",
    "run_build",
]

#: The Swift package's folder, beside the entry script.
APP_PACKAGE_DIRNAME: Final = "app"
#: The app's icon drawings, committed beside the entry script.
ICON_DIR: Final = Path(__file__).resolve().parents[1] / "icon"
#: The Automation prompt the Info.plist carries: the Monitor sends no Apple event, so
#: macOS has no reason to show it.
AUTOMATION_PROMPT: Final = "Listensmith Monitor does not control other apps; it shows what Listensmith is doing."
#: The iCloud Drive prompt's reason: macOS charges a status
#: check's read of the music library in iCloud Drive (a file provider) to the app that
#: ran it, so without this key the prompt names the Monitor and gives no reason.
ICLOUD_DRIVE_PROMPT: Final = (
    "Listensmith Monitor checks the health of your Listensmith tools, and some of those"
    " checks read your music library in iCloud Drive. They only read; they never change"
    " your files."
)


def app_package(host: Host) -> Path:  # pragma: only-on posix
    """The Swift package beside this checkout's entry script."""
    return host.script.parent / APP_PACKAGE_DIRNAME


def icon_resources(
    host: Host, scratch: Path
) -> Mapping[str, Path]:  # pragma: only-on posix
    """The app's icon, built in the build's scratch folder from the committed drawings."""
    icns = app_icon.build_icns(
        ICON_DIR / "app-icon.svg",
        scratch,
        run=host.run,
        small_svg=ICON_DIR / "app-icon-small.svg",
    )
    return {app_icon.ICNS_NAME: icns}


#: How the Monitor's bundle is built, for `build` and `install` alike: its Automation
#: prompt, plain http to loopback and local addresses only (never an arbitrary insecure
#: load), the iCloud Drive prompt's reason, and its icon. The transport rule is a plain
#: dict, since plistlib refuses a mapping proxy nested as a value; nothing mutates it.
OPTIONS: Final[mk_bundle.BundleOptions] = mk_bundle.BundleOptions(
    automation_prompt=AUTOMATION_PROMPT,
    plist_extra=MappingProxyType(
        {
            "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
            "NSFileProviderDomainUsageDescription": ICLOUD_DRIVE_PROMPT,
            "CFBundleIconFile": app_icon.ICON_FILE_KEY,
        }
    ),
    resources=icon_resources,
    hardened_runtime=True,
)


def info_plist(layout: Layout) -> bytes:
    """The bundle's Info.plist: names, version, menu-bar app, local http, iCloud reason."""
    return mk_bundle.info_plist(layout, OPTIONS)


def run_build(
    host: Host, layout: Layout, out_dir: Path, *, sign: bool
) -> int:  # pragma: only-on posix
    """`build --out DIR [--sign]`: 0 built, and with --sign signed and verified."""
    return mk_bundle.run_build(
        host, layout, app_package(host), out_dir, sign=sign, options=OPTIONS
    )
