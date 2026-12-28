"""Listensmith Relay.app: a stable, signed copy of the interpreter the relay's agent starts.

Why it exists. The macOS application firewall judges the process that owns the listening
socket, and TCC (the iCloud Drive grant among its privacy grants) charges the process
launchd starts. Run under a virtual environment's `python`, both are Homebrew's
Python.app, ad hoc signed at a version-stamped path, so every Homebrew Python upgrade,
a patch one included, brought both prompts back. The app is one identity that is both:
the agent starts its executable, and that executable is the relay's interpreter.

What it is. The small launcher inside the interpreter build's own `Python.app`
(`<sys.base_prefix>/Resources/Python.app/Contents/MacOS/Python`), copied into a bundle of
its own, relinked with `install_name_tool -change` from the version-stamped framework
path `otool -L` names to the stable `<sys.base_prefix>/Python`, and signed with the
signing setting's identity, the one swift_gate's `--sign` and the Monitor read. Within one
minor version its code never changes, so neither should its signature; a move to a new
minor version needs a reinstall. It finds the installing environment's packages through
`PYTHONPATH` (`agent_environment`), set in the agent's plist, which keeps
`sys.executable` the app's; a `pyvenv.cfg` in the bundle would make it a virtual
environment of its own, with none of them.

How it is built. `install_app` refuses an interpreter that is not a framework build, or
whose launcher is missing, and an absent signing setting, before anything is written;
removes the work folders a dead install left; stages the bundle in `.staging-<pid>` in
the relay's folder (`stage_app`: assemble, relink, sign and verify, then a confirm run
importing `CONFIRM_MODULES` under the agent's environment, bounded); and swaps it in, in
one atomic step. A failure removes the staging folder; one before the swap leaves any
installed app as it was. The generic steps are signed_app's; the identity never reaches any output.

Entry point assumptions: imported only, with `src/`, signed_app's `src/` and the shared
libraries on `sys.path`, as `rl_libs` arranges.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import subprocess
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Final

import rl_libs  # noqa: F401 - puts signed_app, the store and linernotes on sys.path
import app_bundle
import app_host
import app_icon
import app_location
import ln_paths
from app_install import make_private, swap_in, sweep_stale_work
from rl_host import Host, Interpreter

#: The app's icon drawings, committed beside the entry script.
ICON_DIR: Final = Path(__file__).resolve().parents[1] / "icon"
#: Hardened Runtime entitlements signed into `Listensmith Relay.app`.
ENTITLEMENTS: Final = Path(__file__).resolve().parents[1] / "entitlements.plist"
#: The agent's whole PATH: launchd's own is minimal, and the relay needs nothing more.
AGENT_PATH: Final = "/usr/bin:/bin"
#: Where Listensmith Relay.app installs, under the home: an Applications folder, where
#: macOS keeps an app record, and so a Login Items row, for it (toolkit item 314). The
#: relay's own folder in the store's data folder keeps its logs and work folders.
APP_DIR: Final = Path("Applications")
#: The relay's folder inside the store's data folder; it holds staging and `logs/`.
RELAY_NAME: Final = "relay"
#: The signing setting, under the home: the file swift_gate's `--sign` reads.
SIGNING_CONFIG: Final = PurePosixPath(".config/swift_gate/signing.toml")
#: The launcher inside an interpreter build's `sys.base_prefix`.
LAUNCHER: Final = PurePosixPath("Resources/Python.app/Contents/MacOS/Python")
#: The framework library at a build's `sys.base_prefix`, where the copy is relinked to.
FRAMEWORK_LIBRARY: Final = "Python"
#: The modules the confirm run imports: the relay's two packages and two of the
#: standard library's that load the framework's own libraries.
CONFIRM_MODULES: Final = ("mutagen", "referencing", "ssl", "sqlite3")
#: The bounds on one otool, one install_name_tool, and one confirm run.
OTOOL_TIMEOUT_S: Final = 30.0
RELINK_TIMEOUT_S: Final = 30.0
CONFIRM_TIMEOUT_S: Final = 60.0
#: The copy is written by install_name_tool, so it is made writable; Homebrew's is not.
EXECUTABLE_MODE: Final = 0o755
#: One library line of `otool -L`: a tab, the path, then its versions in parentheses.
_LIBRARY_LINE: Final = re.compile(r"^\s+(\S.*?) \(")


class InstallError(Exception):
    """The relay's agent, or its app, cannot be installed as asked; safe to print."""


@dataclass(frozen=True)
class RelayApp:
    """The app's names and version, as signed_app's `BundleSpec` reads them."""

    bundle_id: str = "local.listensmith.relay"
    display_name: str = "Listensmith Relay"
    #: Named for the app, so a prompt that names the process names the app too.
    executable: str = "Listensmith Relay"
    version: str = "1.0.0"
    app_name: str = "Listensmith Relay.app"


APP: Final = RelayApp()


def relay_dir(home: Path) -> Path:
    """The relay's folder in the store's data folder: staging, work folders, and `logs/`."""
    return ln_paths.store_data_dir(home) / RELAY_NAME


def app_path(home: Path) -> Path:
    """Listensmith Relay.app, in the home's Applications folder."""
    return home / APP_DIR / APP.app_name


def legacy_path(home: Path) -> Path:
    """Where the app lived before toolkit item 314: the relay's own folder."""
    return relay_dir(home) / APP.app_name


def launch_agents_dir(home: Path) -> Path:  # pragma: only-on posix
    """The user's LaunchAgents folder, where agent plists live."""
    return home / "Library" / "LaunchAgents"


def app_executable(home: Path) -> Path:
    """The installed app's executable, which the agent starts."""
    return app_bundle.bundle_executable(app_path(home), APP)


def signing_config(home: Path) -> Path:
    """The signing setting the app is signed with."""
    return home.joinpath(*SIGNING_CONFIG.parts)


def python_path(interpreter: Interpreter) -> str:
    """The app's PYTHONPATH: the installing environment's site-packages, in order."""
    return os.pathsep.join(str(folder) for folder in interpreter.site_packages)


def agent_environment(interpreter: Interpreter) -> dict[str, str]:
    """What the agent's plist sets beside PATH for the app itself.

    `rl_agents` merges the store's `store_agent_env` beside it; the confirm run, which
    only checks the app starts, does without that.
    """
    return {"PYTHONPATH": python_path(interpreter)}


def confirm_environment(
    interpreter: Interpreter,
) -> dict[str, str]:  # pragma: only-on posix
    """The confirm run's whole environment: PATH and what the app itself needs."""
    return {"PATH": AGENT_PATH, **agent_environment(interpreter)}


def launcher(interpreter: Interpreter) -> Path:
    """The launcher inside the build's own Python.app."""
    return interpreter.base_prefix.joinpath(*LAUNCHER.parts)


def require_launcher(
    interpreter: Interpreter,
) -> Path:  # pragma: only-on posix
    """The build's launcher; InstallError for a build with none to copy."""
    if not interpreter.framework:
        raise InstallError(
            "install runs under an interpreter that is not a framework build, so there "
            "is no Python.app launcher to copy; run it with Homebrew's Python"
        )
    found = launcher(interpreter)
    if not found.is_file():
        raise InstallError(f"no launcher to copy at {found}")
    return found


def app_host_of(host: Host) -> app_host.Host:  # pragma: only-on posix
    """signed_app's Host, from the relay's: the same home, script, tools and streams."""
    return app_host.Host(
        home=host.home,
        uid=host.uid,
        pid=host.pid,
        script=host.script,
        now=host.clock,
        clock=host.launchctl.clock,
        sleep=host.launchctl.sleep,
        launchctl=host.launchctl,
        run=host.run_tool,
        out=host.out,
        err=host.err,
        fstab=host.fstab,
    )


def framework_link(listing: str, version: str) -> str:
    """The one framework path in `otool -L`'s `listing` ending in this `version`'s library.

    The first line names the file read, never a library, so only indented lines count.
    """
    suffix = f"Python.framework/Versions/{version}/{FRAMEWORK_LIBRARY}"
    found = [
        match.group(1)
        for match in map(_LIBRARY_LINE.match, listing.splitlines())
        if match is not None and match.group(1).endswith(suffix)
    ]
    if not found:
        raise InstallError(f"the launcher links no Python {version} framework")
    if len(found) > 1:
        raise InstallError(
            f"the launcher links {len(found)} Python {version} frameworks"
        )
    return found[0]


def _run(
    host: Host, argv: Sequence[str], cwd: Path, timeout: float
) -> subprocess.CompletedProcess[str]:  # pragma: only-on posix
    """Run one build tool; one that cannot run is InstallError naming its class."""
    try:
        return host.run_tool(argv, cwd=cwd, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise InstallError(
            f"could not run {argv[0]} ({type(error).__name__})"
        ) from None


def relink(host: Host, executable: Path) -> None:  # pragma: only-on posix
    """Point the copy at the build's stable framework path instead of the stamped one."""
    stable = host.interpreter.base_prefix / FRAMEWORK_LIBRARY
    if not stable.exists():
        raise InstallError(f"no framework library at {stable}")
    listed = _run(
        host, ["otool", "-L", str(executable)], stable.parent, OTOOL_TIMEOUT_S
    )
    if listed.returncode != 0:
        raise InstallError(
            f"otool could not list the launcher's libraries (exit {listed.returncode})"
        )
    stamped = framework_link(listed.stdout, host.interpreter.version)
    argv = ["install_name_tool", "-change", stamped, str(stable), str(executable)]
    done = _run(host, argv, stable.parent, RELINK_TIMEOUT_S)
    if done.returncode != 0:
        raise InstallError(
            f"install_name_tool could not relink the copy (exit {done.returncode})"
        )


def _last_line(text: str) -> str:  # pragma: only-on posix
    """The last line of `text`, or "no output"."""
    lines = text.strip().splitlines()
    return lines[-1] if lines else "no output"


def confirm(host: Host, executable: Path, cwd: Path) -> None:  # pragma: only-on posix
    """Run the staged copy as the agent will, importing `CONFIRM_MODULES`; InstallError if not.

    It runs in `cwd`, the private staging folder, since `-c` puts the working folder on
    the module path.
    """
    argv = [str(executable), "-c", f"import {', '.join(CONFIRM_MODULES)}"]
    try:
        done = host.run_tool(
            argv,
            cwd=cwd,
            timeout=CONFIRM_TIMEOUT_S,
            env=confirm_environment(host.interpreter),
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise InstallError(
            f"the new app could not be run ({type(error).__name__})"
        ) from None
    if done.returncode != 0:
        raise InstallError(
            f"the new app could not import its modules (exit {done.returncode}): "
            f"{_last_line(done.stderr or done.stdout)}"
        )


def stage_app(
    host: Host, out_dir: Path, identity: str
) -> Path:  # pragma: only-on posix
    """Assemble, relink, sign, verify and confirm the app in `out_dir`; return the bundle.

    `out_dir` must exist and hold no app yet. signed_app's refusals and failures are
    InstallError, with their safe messages.
    """
    source = require_launcher(host.interpreter)
    plist = app_bundle.info_plist(
        APP,
        extra=MappingProxyType(
            {
                "CFBundleIconFile": app_icon.ICON_FILE_KEY,
                "NSAppleEventsUsageDescription": (
                    "Listensmith Relay sends play, pause, skip, and seek commands to "
                    "Music when you use the live page or Monitor player controls."
                ),
                "NSFileProviderDomainUsageDescription": (
                    "Listensmith Relay reads artwork and lyrics from your music "
                    "library in iCloud Drive. It only reads; it never changes your "
                    "files."
                ),
            }
        ),
    )
    adapted = app_host_of(host)
    try:
        with _private_icon_folder(host, out_dir.parent) as scratch:
            icns = app_icon.build_icns(
                ICON_DIR / "app-icon.svg",
                scratch,
                run=adapted.run,
                small_svg=ICON_DIR / "app-icon-small.svg",
            )
            bundle = app_bundle.assemble(
                APP, out_dir, source, plist, resources={app_icon.ICNS_NAME: icns}
            )
        executable = app_bundle.bundle_executable(bundle, APP)
        executable.chmod(EXECUTABLE_MODE)
        relink(host, executable)
        app_bundle.sign_bundle(
            adapted,
            bundle,
            identity,
            hardened_runtime=True,
            entitlements=ENTITLEMENTS,
        )
    except (app_bundle.Refused, app_bundle.BuildFailed) as error:
        raise InstallError(str(error)) from None
    confirm(host, executable, out_dir)
    return bundle


def icon_scratch(parent: Path, pid: int) -> Path:  # pragma: only-on posix
    """The folder in `parent` where install `pid` builds the icon.

    Its name is one `sweep_stale_work` removes once its pid is gone, so an install killed
    mid-build leaves nothing a later install would not clear.
    """
    return parent / f".old-{pid}-icon"


@contextlib.contextmanager
def _private_icon_folder(
    host: Host, parent: Path
) -> Iterator[Path]:  # pragma: only-on posix
    """A private, emptied-on-exit icon folder in `parent`; its failures are InstallError."""
    folder = icon_scratch(parent, host.pid)
    try:
        make_private(folder)
    except app_bundle.Refused as error:
        raise InstallError(str(error)) from None
    except OSError as error:
        raise InstallError(
            f"could not make the icon folder {folder} ({type(error).__name__})"
        ) from None
    try:
        yield folder
    finally:
        try:
            shutil.rmtree(folder)
        except OSError as error:
            raise InstallError(
                f"could not remove the icon folder {folder} ({type(error).__name__})"
            ) from None


def _read_identity(host: Host) -> str:  # pragma: only-on posix
    """The signing setting's identity; its refusals are InstallError."""
    try:
        return app_bundle.read_identity(app_host_of(host), signing_config(host.home))
    except app_bundle.Refused as error:
        raise InstallError(str(error)) from None


def _make_private(folder: Path) -> None:  # pragma: only-on posix
    """signed_app's `make_private`, its refusals (a link, another user's) InstallError."""
    try:
        make_private(folder)
    except app_bundle.Refused as error:
        raise InstallError(str(error)) from None


def _require_app_folder(
    folder: Path, data_dir: Path, uid: int
) -> None:  # pragma: only-on posix
    """Validate `folder` for the app swap; signed_app's refusals are InstallError."""
    try:
        app_location.require_app_folder(folder, data_dir, uid)
    except app_bundle.Refused as error:
        raise InstallError(str(error)) from None


def _fresh_staging(host: Host, folder: Path) -> Path:  # pragma: only-on posix
    """This process's staging folder in `folder`, emptied and private.

    A link where it should be is refused, never followed or removed: only an install
    makes that folder, so a link there is not one.
    """
    staging = folder / f".staging-{host.pid}"
    if staging.is_symlink():
        raise InstallError(
            f"the staging folder {staging} is a symbolic link; remove it, then run "
            "install again"
        )
    try:
        if staging.exists():
            shutil.rmtree(staging)
    except OSError as error:
        raise InstallError(
            f"could not empty the staging folder {staging} ({type(error).__name__})"
        ) from None
    _make_private(staging)
    return staging


def _swap(host: Host, staged: Path) -> None:  # pragma: only-on posix
    """Swap the staged app in, in one step, then remove the staging folder.

    After an upgrade the staging folder holds the old app, so removing it removes that
    too; a failure to remove it is a warning, since the new app is in place.
    """
    final = app_path(host.home)
    try:
        swap_in(staged, final)
    except OSError as error:
        raise InstallError(
            f"could not swap the new app into {final} ({type(error).__name__}); "
            "run install again"
        ) from None
    try:
        shutil.rmtree(staged.parent)
    except OSError as error:
        print(
            f"WARNING: the new app is in place, but could not remove the staging folder "
            f"{staged.parent} ({type(error).__name__}); remove it by hand",
            file=host.err,
        )


def install_app(host: Host) -> Path:  # pragma: only-on posix
    """Build the app and put it in place; return it.

    A failure before the swap leaves any installed app as it was.
    """
    require_launcher(host.interpreter)
    identity = _read_identity(host)
    folder = relay_dir(host.home)
    _make_private(folder)
    sweep_stale_work(folder, host.pid, host.err)
    _require_app_folder(host.home / APP_DIR, folder, host.uid)
    staging = _fresh_staging(host, folder)
    try:
        _swap(host, stage_app(host, staging, identity))
    except BaseException:
        # A failure before the exchange moved nothing, so the staging folder holds the
        # new app. swap_in can also fail after it, giving the entry its exact name: then
        # the new app is in place and the staging folder holds the old one. Either way
        # it holds no app this install keeps.
        shutil.rmtree(staging, ignore_errors=True)
        raise
    final = app_path(host.home)
    app_location.register(app_host_of(host), final)
    return final


def retire_legacy(host: Host) -> app_location.Retirement:  # pragma: only-on posix
    """Retire the earlier app copy in `relay_dir` when nothing names it, and report it."""
    adapted = app_host_of(host)
    legacy = legacy_path(host.home)
    plists = app_location.agent_plists(launch_agents_dir(host.home))
    result = app_location.retire_legacy(adapted, legacy, APP.bundle_id, plists)
    app_location.report_retirement(adapted, legacy, result)
    return result


def remove_app(home: Path) -> bool:  # pragma: only-on posix
    """Remove the installed app; whether there was one. A link is removed, never followed."""
    final = app_path(home)
    try:
        if final.is_symlink():
            final.unlink()
            return True
        if not final.exists():
            return False
        shutil.rmtree(final)
    except OSError as error:
        raise InstallError(
            f"could not remove the app at {final} ({type(error).__name__})"
        ) from None
    return True
