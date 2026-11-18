"""`build`: compile the Monitor's package, assemble the `.app` bundle, and sign and verify it.

`build_bundle` runs ``swift build -c release`` on the package under ``app/`` beside the
entry script, into a private scratch folder inside the Monitor's data folder (never into
the checkout, as swift_gate builds, and never under a shared temporary folder where
another user could swap the product before it is signed), and assembles
``<out>/<app name>/Contents/{MacOS/<executable>, Info.plist}``. With an identity it then
signs the bundle and verifies the signature.

The steps themselves are signed_app's (`app_bundle` builds, assembles, and signs,
`app_install.make_private` makes each private folder), as they are the scrobbler's; this
module supplies the Monitor's values: its package, its scratch folder, its Info.plist and
the signing setting its layout names. The Info.plist marks a menu-bar app
(`LSUIElement`, which `app_bundle.info_plist` always sets) and allows plain http to local
addresses only (`NSAllowsLocalNetworking`), since the app reads the relay on 127.0.0.1,
and gives the iCloud Drive prompt its reason (`NSFileProviderDomainUsageDescription`).
`info_plist` requires an Automation prompt; the Monitor drives no other app, so its text
is a plain statement of that, which macOS never shows unless the app sends an Apple event.

The signing identity is a local setting, read by swift_gate's own reader from a file that
must live outside every checkout. It is never printed: it is shown only by
`render_identity`, and every codesign output passes through `redact` first.

A refusal is `Refused` (exit 2); a build, sign, or verify that fails is `BuildFailed`
(exit 1). Both carry a message that is safe to print.

Entry point assumptions: imported by the Monitor's modules, with `src/`, signed_app's
``src/``, and the shared libraries on `sys.path`.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Final

import app_bundle
import swgate_signing
from app_bundle import BuildFailed, Refused, bundle_executable, verify_argv
from app_install import make_private
from mon_host import Host
from mon_layout import Layout

__all__ = [
    "APP_PACKAGE_DIRNAME",
    "AUTOMATION_PROMPT",
    "SCRATCH_DIRNAME",
    "BuildFailed",
    "Refused",
    "app_package",
    "build_bundle",
    "bundle_executable",
    "info_plist",
    "read_identity",
    "run_build",
    "scratch_path",
    "verify_argv",
]

#: The Swift package's folder, beside the entry script.
APP_PACKAGE_DIRNAME: Final = "app"
#: The folder inside the data folder every build scratches into.
SCRATCH_DIRNAME: Final = ".scratch"
#: How many hex digits of the package path's digest name its scratch folder.
_SCRATCH_HASH_CHARS: Final = 16
#: The Automation prompt `info_plist` requires: the Monitor sends
#: no Apple event, so macOS has no reason to show it.
AUTOMATION_PROMPT: Final = "Listensmith Monitor does not control other apps; it shows what Listensmith is doing."
#: The iCloud Drive prompt's reason: macOS charges a status
#: check's read of the music library in iCloud Drive (a file provider) to the app that
#: ran it, so without this key the prompt names the Monitor and gives no reason.
ICLOUD_DRIVE_PROMPT: Final = (
    "Listensmith Monitor checks the health of your Listensmith tools, and some of those"
    " checks read your music library in iCloud Drive. They only read; they never change"
    " your files."
)
#: The App Transport Security rule: plain http to loopback and local addresses only,
#: never an arbitrary insecure load. Read-only at rest; `info_plist` hands plistlib a
#: plain-dict copy, since plistlib refuses a mapping proxy nested as a value.
_LOCAL_NETWORKING: Final[Mapping[str, object]] = MappingProxyType(
    {"NSAllowsLocalNetworking": True}
)


def app_package(host: Host) -> Path:
    """The Swift package beside this checkout's entry script."""
    return host.script.parent / APP_PACKAGE_DIRNAME


def scratch_path(host: Host, layout: Layout) -> Path:
    """The package's own scratch folder in the data folder, keyed on the package's path."""
    resolved = str(app_package(host).resolve()).encode("utf-8")
    digest = hashlib.sha256(resolved).hexdigest()[:_SCRATCH_HASH_CHARS]
    return layout.paths(host.home).data_dir / SCRATCH_DIRNAME / digest


def _prepare_scratch(host: Host, layout: Layout) -> Path:
    """The scratch folder, made private along with the two folders that hold it."""
    scratch = scratch_path(host, layout)
    for folder in (scratch.parent.parent, scratch.parent, scratch):
        make_private(folder)
    return scratch


def info_plist(layout: Layout) -> bytes:
    """The bundle's Info.plist: names, version, menu-bar app, local http, iCloud reason."""
    return app_bundle.info_plist(
        layout,
        automation_prompt=AUTOMATION_PROMPT,
        extra=MappingProxyType(
            {
                "NSAppTransportSecurity": dict(_LOCAL_NETWORKING),
                "NSFileProviderDomainUsageDescription": ICLOUD_DRIVE_PROMPT,
            }
        ),
    )


def read_identity(host: Host, layout: Layout) -> str:
    """The configured signing identity; Refused when absent, inside a checkout, or malformed."""
    return app_bundle.read_identity(host, layout.paths(host.home).signing_config)


def build_bundle(
    host: Host, layout: Layout, out_dir: Path, identity: str | None
) -> Path:
    """Build, assemble, and, with an `identity`, sign and verify; return the bundle."""
    scratch = _prepare_scratch(host, layout)
    built = app_bundle.swift_build(host, app_package(host), scratch, layout.executable)
    bundle = app_bundle.assemble(layout, out_dir, built, info_plist(layout))
    if identity is not None:
        app_bundle.sign_bundle(host, bundle, identity)
    return bundle


def run_build(host: Host, layout: Layout, out_dir: Path, *, sign: bool) -> int:
    """`build --out DIR [--sign]`: 0 built, and with --sign signed and verified."""
    identity = read_identity(host, layout) if sign else None
    bundle = build_bundle(host, layout, out_dir, identity)
    note = ""
    if identity is not None:
        note = f", signed and verified with {swgate_signing.render_identity(identity)}"
    print(f"built {bundle}{note}", file=host.out)
    return 0
