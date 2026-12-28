"""Core operations for the Listensmith Spotify adapter CLI.

Holds the path layout, bundle metadata, injectable ``AdapterOps`` seams, build/install/
uninstall workflows, and ``status.json`` reader/formatter. Separated from
``spotify_adapter.py`` so the CLI parser and entry point stay small and easy to audit.

Entry point assumptions: imported by ``spotify_adapter.py`` after ``store_libs`` and
``signed_app`` are on ``sys.path``.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Protocol, TextIO

import app_bundle
import app_host
import app_icon
import app_install
import app_location
import app_plist
import atomic_write
import launchd_agent
import swgate_model

#: Bundle identifier and launchd agent label.
BUNDLE_ID: Final = "local.listensmith.spotify"
LAUNCHD_LABEL: Final = "local.listensmith.spotify"
DISPLAY_NAME: Final = "Listensmith Spotify"
APP_NAME: Final = "Listensmith Spotify.app"
#: SwiftPM executable product name in ``app/Package.swift``.
EXECUTABLE: Final = "SpotifyApp"
#: Adapter version matching ``AdapterConfig.adapterVersion`` in ``Config.swift``.
VERSION: Final = "0.1.0"
#: Committed SVG drawings rendered into ``Contents/Resources/AppIcon.icns``.
ICON_DIR: Final = Path(__file__).resolve().parents[1] / "icon"
_APP_ICON_SVG: Final = ICON_DIR / "app-icon.svg"
_APP_ICON_SMALL_SVG: Final = ICON_DIR / "app-icon-small.svg"
#: Hardened Runtime entitlements signed into ``Listensmith Spotify.app``.
ENTITLEMENTS: Final = Path(__file__).resolve().parents[1] / "entitlements.plist"

#: Default loopback ports matching ``AdapterConfig`` in ``Config.swift``.
DEFAULT_STORE_PORT: Final = 47831
DEFAULT_RELAY_PORT: Final = 47832
MIN_PORT: Final = 1
MAX_PORT: Final = 65535

#: Maximum size of ``status.json`` read into memory.
MAX_STATUS_BYTES: Final = 64 * 1024
#: Maximum size of ``spotify.json`` read into memory.
MAX_CONFIG_BYTES: Final = 64 * 1024
#: Config file permissions: owner read/write only; config directory: owner only.
_CONFIG_MODE: Final = 0o600
_CONFIG_DIR_MODE: Final = 0o700
#: macOS read-only root symlinks stopped before during ancestor link walks.
_SYSTEM_ROOT_LINKS: Final = frozenset({"/var", "/tmp", "/etc"})
#: Minimal PATH passed to the launchd agent.
_AGENT_PATH: Final = "/usr/bin:/bin"
#: macOS Automation consent prompt embedded in ``Info.plist``.
_AUTOMATION_PROMPT: Final = (
    "Listensmith Spotify reads playback state, track metadata, and artwork URLs from "
    "Spotify so your listens are logged locally."
)

#: Exit codes shared with the CLI entry point.
EXIT_OK: Final = 0
EXIT_FAILED: Final = 1
EXIT_REFUSED: Final = 2


@dataclass(frozen=True)
class BundleInfo:
    """Static bundle metadata satisfying ``app_bundle.BundleSpec``."""

    bundle_id: str = BUNDLE_ID
    display_name: str = DISPLAY_NAME
    executable: str = EXECUTABLE
    version: str = VERSION
    app_name: str = APP_NAME


BUNDLE_INFO: Final = BundleInfo()


@dataclass(frozen=True)
class AdapterPaths:
    """Runtime file and directory paths derived from a user's home folder."""

    app_dir: Path
    app_bundle: Path
    data_dir: Path
    queue_dir: Path
    refused_dir: Path
    state_dir: Path
    logs_dir: Path
    status_file: Path
    config_file: Path
    plist_path: Path
    signing_config: Path
    scratch_dir: Path

    @classmethod
    def for_home(cls, home: Path) -> AdapterPaths:
        """Resolve every adapter path under ``home``."""
        app_dir = home / "Applications"
        data_dir = home / "Library" / "Application Support" / "listensmith" / "spotify"
        state_dir = data_dir / "state"
        return cls(
            app_dir=app_dir,
            app_bundle=app_dir / APP_NAME,
            data_dir=data_dir,
            queue_dir=data_dir / "queue",
            refused_dir=data_dir / "refused",
            state_dir=state_dir,
            logs_dir=data_dir / "logs",
            status_file=state_dir / "status.json",
            config_file=home / ".config" / "listensmith" / "spotify.json",
            plist_path=home / "Library" / "LaunchAgents" / f"{LAUNCHD_LABEL}.plist",
            signing_config=home / ".config" / "swift_gate" / "signing.toml",
            scratch_dir=data_dir / ".scratch",
        )


class AssembleFn(Protocol):
    """Callable matching ``app_bundle.assemble``."""

    def __call__(
        self,
        bundle_info: app_bundle.BundleSpec,
        out_dir: Path,
        built: Path,
        plist: bytes,
        *,
        resources: Mapping[str, Path] = ...,
    ) -> Path:
        """Assemble the bundle with optional resources."""


class BuildIcnsFn(Protocol):
    """Callable matching ``app_icon.build_icns``."""

    def __call__(
        self,
        svg: Path,
        out_dir: Path,
        *,
        run: swgate_model.RunFn,
        small_svg: Path | None = None,
    ) -> Path:
        """Build ``AppIcon.icns`` from the committed SVG drawings."""


class SignBundleFn(Protocol):
    """Callable matching ``app_bundle.sign_bundle``."""

    def __call__(
        self,
        host: app_host.Host,
        bundle: Path,
        identity: str,
        /,
        *,
        hardened_runtime: bool = False,
        entitlements: Path | None = None,
    ) -> None:
        """Sign and strictly verify the assembled bundle."""


@dataclass(frozen=True)
class AdapterOps:
    """Injectable seams for ``signed_app`` and ``launchd_agent`` operations."""

    swift_build: Callable[[app_host.Host, Path, Path, str], Path] = (
        app_bundle.swift_build
    )
    build_icns: BuildIcnsFn = app_icon.build_icns
    assemble: AssembleFn = app_bundle.assemble
    read_identity: Callable[[app_host.Host, Path], str] = app_bundle.read_identity
    sign_bundle: SignBundleFn = app_bundle.sign_bundle
    make_private: Callable[[Path], None] = app_install.make_private
    refuse_linked_worktree: Callable[[app_host.Host], None] = (
        app_install.refuse_linked_worktree
    )
    sweep_stale_work: Callable[[Path, int, TextIO], list[Path]] = (
        app_install.sweep_stale_work
    )
    swap_in: Callable[[Path, Path], None] = app_install.swap_in
    require_app_folder: Callable[[Path, Path, int], Path] = (
        app_location.require_app_folder
    )
    register_app: Callable[[app_host.Host, Path], None] = app_location.register
    unregister_app: Callable[[app_host.Host, Path], None] = app_location.unregister
    install_agent: Callable[..., None] = launchd_agent.install_agent
    uninstall_agent: Callable[..., None] = launchd_agent.uninstall_agent


DEFAULT_OPS: Final = AdapterOps()


def validate_port(name: str, value: int) -> int:
    """Ensure ``value`` is a valid TCP port in ``1..65535``."""
    if not (MIN_PORT <= value <= MAX_PORT):
        raise app_bundle.Refused(
            f"{name} must be between {MIN_PORT} and {MAX_PORT}, got {value}"
        )
    return value


def build_info_plist() -> bytes:
    """Build ``Info.plist`` bytes for ``Listensmith Spotify.app``."""
    return app_plist.info_plist(
        BUNDLE_INFO,
        automation_prompt=_AUTOMATION_PROMPT,
        ui_element=True,
        extra={
            "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
            "CFBundleIconFile": app_icon.ICON_FILE_KEY,
        },
    )


def _has_linked_path(path: Path, *, under: Path | None = None) -> bool:
    """Return True if ``path`` has ``..`` segments or a linked non-system ancestor."""
    if ".." in path.parts or (under is not None and ".." in under.parts):
        return True
    norm_path = Path(os.path.normpath(path))
    if norm_path.is_symlink():
        return True
    stop: Path | None = None
    if under is not None:
        norm_under = Path(os.path.normpath(under))
        try:
            norm_path.relative_to(norm_under)
            stop = norm_under
        except ValueError:
            stop = None
    current = norm_path.parent
    while True:
        if stop is not None and current == stop:
            return False
        if current == current.parent or str(current) in _SYSTEM_ROOT_LINKS:
            return False
        if current.is_symlink():
            return True
        current = current.parent


def _read_existing_config(
    config_file: Path, *, under: Path | None = None
) -> dict[str, object]:
    """Read and validate an existing JSON object config, or return ``{}`` if absent."""
    if _has_linked_path(config_file, under=under):
        raise app_bundle.Refused(
            f"{config_file} or an ancestor is a symbolic link; refusing to overwrite it"
        )
    if not config_file.exists():
        return {}
    try:
        raw = atomic_write.read_bytes_nofollow(
            config_file, max_bytes=MAX_CONFIG_BYTES
        ).data
        loaded = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError) as err:
        raise app_bundle.Refused(
            f"{config_file} could not be read as JSON ({err}); refusing to overwrite it"
        ) from None
    if not isinstance(loaded, dict):
        raise app_bundle.Refused(
            f"{config_file} must contain a JSON object; refusing to overwrite it"
        )
    return loaded


def write_config(
    config_file: Path,
    store_port: int,
    relay_port: int,
    *,
    under: Path | None = None,
) -> None:
    """Add ``spotify.json`` (mode 0600), preserving existing keys."""
    merged = _read_existing_config(config_file, under=under)
    merged["relay_port"] = relay_port
    merged["store_port"] = store_port
    config_file.parent.mkdir(parents=True, exist_ok=True, mode=_CONFIG_DIR_MODE)
    if sys.platform != "win32":  # pragma: no branch - macOS-only adapter
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        try:
            dir_fd = os.open(config_file.parent, flags)
        except OSError as error:
            raise app_bundle.Refused(
                f"{config_file.parent} cannot be opened as a private directory ({error})"
            ) from None
        try:
            os.fchmod(dir_fd, _CONFIG_DIR_MODE)
        finally:
            os.close(dir_fd)
    payload = json.dumps(merged, indent=2, sort_keys=True)
    atomic_write.replace_text(config_file, f"{payload}\n", mode=_CONFIG_MODE)


def build_bundle(
    host: app_host.Host,
    paths: AdapterPaths,
    out_dir: Path,
    *,
    sign: bool,
    ops: AdapterOps,
    identity: str | None = None,
) -> Path:
    """Compile the Swift package in release and assemble (and optionally sign) the app."""
    ops.make_private(paths.data_dir)
    ops.make_private(paths.scratch_dir)
    package_dir = host.script.parent / "app"
    built = ops.swift_build(host, package_dir, paths.scratch_dir, EXECUTABLE)
    icns = ops.build_icns(
        _APP_ICON_SVG, paths.scratch_dir, run=host.run, small_svg=_APP_ICON_SMALL_SVG
    )
    bundle = ops.assemble(
        BUNDLE_INFO,
        out_dir,
        built,
        build_info_plist(),
        resources={app_icon.ICNS_NAME: icns},
    )
    if sign:
        chosen = (
            identity
            if identity is not None
            else ops.read_identity(host, paths.signing_config)
        )
        ops.sign_bundle(
            host, bundle, chosen, hardened_runtime=True, entitlements=ENTITLEMENTS
        )
    return bundle


def install_adapter(
    host: app_host.Host,
    paths: AdapterPaths,
    *,
    store_port: int,
    relay_port: int,
    ops: AdapterOps,
) -> int:
    """Build, sign, install the app and config, and load the launchd user agent."""
    validated_store = validate_port("store_port", store_port)
    validated_relay = validate_port("relay_port", relay_port)
    ops.refuse_linked_worktree(host)
    identity = ops.read_identity(host, paths.signing_config)
    _read_existing_config(paths.config_file, under=host.home)
    folders = (paths.data_dir, paths.queue_dir, paths.refused_dir, paths.state_dir)
    for folder in (*folders, paths.logs_dir):
        ops.make_private(folder)
    ops.require_app_folder(paths.app_dir, paths.data_dir, host.uid)
    ops.sweep_stale_work(paths.data_dir, host.pid, host.err)

    staging = paths.data_dir / f".staging-{host.pid}"
    ops.make_private(staging)
    try:
        staged = build_bundle(
            host, paths, staging, sign=True, ops=ops, identity=identity
        )
        ops.swap_in(staged, paths.app_bundle)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    ops.register_app(host, paths.app_bundle)
    write_config(paths.config_file, validated_store, validated_relay, under=host.home)

    exe = str(app_bundle.bundle_executable(paths.app_bundle, BUNDLE_INFO))
    logs = (str(paths.logs_dir / "out.log"), str(paths.logs_dir / "err.log"))
    plist = launchd_agent.build_keepalive_plist(
        label=LAUNCHD_LABEL,
        program_arguments=[exe],
        working_directory=str(paths.data_dir),
        log_paths=logs,
        path_value=_AGENT_PATH,
        keep_alive=launchd_agent.RESTART_AFTER_FAILURE,
        process_type=launchd_agent.PROCESS_TYPE_STANDARD,
        apps=(BUNDLE_ID,),
    )
    ops.install_agent(
        host.launchctl, label=LAUNCHD_LABEL, plist_path=paths.plist_path, plist=plist
    )
    print(f"installed {paths.app_bundle} ({LAUNCHD_LABEL})", file=host.out)
    return EXIT_OK


def uninstall_adapter(
    host: app_host.Host,
    paths: AdapterPaths,
    *,
    ops: AdapterOps,
) -> int:
    """Unload the launchd agent and remove the app bundle; preserve data and config."""
    ops.uninstall_agent(
        host.launchctl, label=LAUNCHD_LABEL, plist_path=paths.plist_path
    )
    if paths.app_bundle.is_symlink():
        paths.app_bundle.unlink()
    elif paths.app_bundle.exists():
        ops.unregister_app(host, paths.app_bundle)
        shutil.rmtree(paths.app_bundle)
    print(f"uninstalled {LAUNCHD_LABEL} (preserved data and config)", file=host.out)
    return EXIT_OK


def _normalize_status(raw: dict[str, object]) -> dict[str, object]:
    """Normalize ``StatusStore`` JSON fields for display and JSON output."""
    return {
        "status_file_present": True,
        "running": bool(raw.get("running", False)),
        "automation_state": str(raw.get("automation_state", "unknown")),
        "spotify_running": bool(raw.get("spotify_running", False)),
        "queue_depth": raw.get("queue_depth", 0),
        "refused_count": raw.get("refused_count", 0),
        "dropped_notices": raw.get("dropped_notices", 0),
        "last_store_ok_at": raw.get("last_store_ok_at"),
        "last_relay_ok_at": raw.get("last_relay_ok_at"),
        "last_error": raw.get("last_error"),
        "updated_at": raw.get("updated_at"),
    }


def _is_healthy(status: dict[str, object]) -> bool:
    """Return True when the adapter is running without errors, denials, or refusals."""
    return (
        status["running"] is True
        and status["automation_state"] != "denied"
        and status["refused_count"] == 0
        and status["last_error"] is None
    )


def _format_status_lines(status: dict[str, object], *, healthy: bool) -> list[str]:
    """Format a human-readable status summary."""
    verdict = "HEALTHY" if healthy else "DEGRADED"
    keys = (
        "running automation_state spotify_running queue_depth refused_count "
        "dropped_notices last_store_ok_at last_relay_ok_at last_error"
    ).split()
    return [f"listensmith spotify: {verdict}", *(f"  {k}: {status[k]}" for k in keys)]


def _report_status_error(as_json: bool, host: app_host.Host, reason: str) -> int:
    """Emit an unreadable/corrupt status error in JSON or text form and return exit 1."""
    if as_json:
        doc = {"status_file_present": True, "error": reason}
        print(json.dumps(doc), file=host.out)
    else:
        print(f"ERROR: status file is unreadable: {reason}", file=host.err)
    return EXIT_FAILED


def report_status(host: app_host.Host, paths: AdapterPaths, *, as_json: bool) -> int:
    """Read ``status.json`` and print human-readable or JSON output."""
    try:
        raw_bytes = atomic_write.read_bytes_nofollow(
            paths.status_file, max_bytes=MAX_STATUS_BYTES
        ).data
    except FileNotFoundError:
        if as_json:
            missing = {"status_file_present": False, "error": "status file not found"}
            print(json.dumps(missing), file=host.out)
        else:
            msg = "listensmith spotify: not running (status file not found)"
            print(msg, file=host.out)
        return EXIT_REFUSED
    except OSError as error:
        return _report_status_error(as_json, host, str(error))

    try:
        loaded = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as error:
        return _report_status_error(as_json, host, str(error))
    if not isinstance(loaded, dict):
        return _report_status_error(as_json, host, "status JSON must be an object")

    status = _normalize_status(loaded)
    healthy = _is_healthy(status)
    if as_json:
        print(json.dumps(status, sort_keys=True), file=host.out)
    else:
        for line in _format_status_lines(status, healthy=healthy):
            print(line, file=host.out)
    return EXIT_OK if healthy else EXIT_FAILED
