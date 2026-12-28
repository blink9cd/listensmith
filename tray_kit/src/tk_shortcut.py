r"""Windows Start-menu .lnk creation and removal for WinRT toast AUMID registration.

Windows silently drops WinRT toast notifications whose AppUserModelID (AUMID) is not
registered on a Start-menu shortcut. This module creates
``%APPDATA%\Microsoft\Windows\Start Menu\Programs\<display_name>.lnk`` with
``PKEY_AppUserModel_ID`` set to the tray's ``job_name`` via a constant PowerShell 5.1
``-EncodedCommand`` script, passing every variable field strictly through
``TRAY_KIT_SHORTCUT_*`` environment variables so hostile characters never enter ``argv``.

Entry point assumptions: imported with ``src/`` and the shared libraries
(``atomic_write``, ``bounded_run``) on ``sys.path`` (arranged by ``tray_kit.py``).
"""

from __future__ import annotations

import base64
import os
import stat
import subprocess
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path, PurePath, PureWindowsPath
from typing import Final, Protocol

import atomic_write
import bounded_run
from tk_layout import is_absolute_local_path, is_valid_windows_segment

#: Runs one PowerShell argv under a timeout in seconds, in an environment.
RunShortcutCmd = Callable[
    [Sequence[str], float, Mapping[str, str]], subprocess.CompletedProcess[str]
]

#: Bound on PowerShell shortcut creation (cold start plus Add-Type compilation).
SHORTCUT_TIMEOUT_S: Final = 30.0

#: SYSTEMROOT lookup and fallback, mirroring desktop_notify.py.
SYSTEM_ROOT_VARIABLE: Final = "SYSTEMROOT"
SYSTEM_ROOT_FALLBACK: Final = "C:\\Windows"
_POWERSHELL_PARTS: Final = ("System32", "WindowsPowerShell", "v1.0", "powershell.exe")
_DRIVE_LENGTH: Final = 2
#: Uppercase environment variable names forwarded to the PowerShell shortcut child.
_ALLOWED_PARENT_ENV: Final = frozenset(
    {
        "COMSPEC",
        "PATHEXT",
        "TEMP",
        "TMP",
        "USERPROFILE",
        "WINDIR",
    }
)

#: Environment variable names carrying shortcut fields into the constant PowerShell script.
PATH_VARIABLE: Final = "TRAY_KIT_SHORTCUT_PATH"
TARGET_VARIABLE: Final = "TRAY_KIT_SHORTCUT_TARGET"
WORKDIR_VARIABLE: Final = "TRAY_KIT_SHORTCUT_WORKDIR"
APP_ID_VARIABLE: Final = "TRAY_KIT_SHORTCUT_APP_ID"
DESCRIPTION_VARIABLE: Final = "TRAY_KIT_SHORTCUT_DESCRIPTION"
ARGUMENTS_VARIABLE: Final = "TRAY_KIT_SHORTCUT_ARGUMENTS"
ICON_ENV: Final = "TRAY_KIT_LNK_ICON"

#: Asks the tray program to open the tray whose settings file follows; the C# shell's
#: ``OpenRequest.OpenFlag``.
OPEN_FLAG: Final = "--open"

#: Start-menu Programs path components relative to %APPDATA%.
_START_MENU_PARTS: Final = ("Microsoft", "Windows", "Start Menu", "Programs")

#: Constant PowerShell 5.1 script that writes a .lnk with PKEY_AppUserModel_ID via COM.
SHORTCUT_SCRIPT: Final = """\
$ErrorActionPreference = 'Stop'
$code = @'
using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;

public static class TrayKitShortcut
{
    [ComImport, Guid("00021401-0000-0000-C000-000000000046")]
    private class ShellLink { }

    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown),
     Guid("000214F9-0000-0000-C000-000000000046")]
    private interface IShellLinkW
    {
        void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder pszFile,
            int cch, IntPtr pfd, uint fFlags);
        void GetIDList(out IntPtr ppidl);
        void SetIDList(IntPtr pidl);
        void GetDescription([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder pszName,
            int cch);
        void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string pszName);
        void GetWorkingDirectory(
            [Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder pszDir, int cch);
        void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string pszDir);
        void GetArguments([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder pszArgs,
            int cch);
        void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string pszArgs);
        void GetHotkey(out ushort pwHotkey);
        void SetHotkey(ushort wHotkey);
        void GetShowCmd(out int piShowCmd);
        void SetShowCmd(int iShowCmd);
        void GetIconLocation(
            [Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder pszIconPath,
            int cch, out int piIcon);
        void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string pszIconPath,
            int iIcon);
        void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string pszPathRel,
            uint dwReserved);
        void Resolve(IntPtr hwnd, uint fFlags);
        void SetPath([MarshalAs(UnmanagedType.LPWStr)] string pszFile);
    }

    // Matches Win32 PROPERTYKEY (16-byte GUID + 4-byte PID, 4-byte aligned).
    [StructLayout(LayoutKind.Sequential, Pack = 4)]
    private struct PropertyKey
    {
        public Guid fmtid;
        public uint pid;
    }

    // Matches Win32 PROPVARIANT for VT_LPWSTR (31) without pulling in Windows.Storage.
    [StructLayout(LayoutKind.Sequential)]
    private struct PropVariant
    {
        public ushort vt;
        public ushort r1;
        public ushort r2;
        public ushort r3;
        public IntPtr ptr;
        public IntPtr r4;
    }

    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown),
     Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")]
    private interface IPropertyStore
    {
        void GetCount(out uint cProps);
        void GetAt(uint iProp, out PropertyKey pkey);
        void GetValue(ref PropertyKey key, out PropVariant pv);
        void SetValue(ref PropertyKey key, ref PropVariant pv);
        void Commit();
    }

    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown),
     Guid("0000010B-0000-0000-C000-000000000046")]
    private interface IPersistFile
    {
        void GetClassID(out Guid pClassID);
        [PreserveSig]
        int IsDirty();
        void Load([MarshalAs(UnmanagedType.LPWStr)] string pszFileName, uint dwMode);
        void Save([MarshalAs(UnmanagedType.LPWStr)] string pszFileName,
            [MarshalAs(UnmanagedType.Bool)] bool fRemember);
        void SaveCompleted([MarshalAs(UnmanagedType.LPWStr)] string pszFileName);
        void GetCurFile([MarshalAs(UnmanagedType.LPWStr)] out string ppszFileName);
    }

    [DllImport("ole32.dll")]
    private static extern int PropVariantClear(ref PropVariant pvar);

    private const ushort VtLpwstr = 31;

    private static void RefuseReparsePoint(string path)
    {
        if (File.Exists(path) || Directory.Exists(path))
        {
            FileAttributes attrs = File.GetAttributes(path);
            if ((attrs & FileAttributes.ReparsePoint) != 0)
            {
                throw new IOException("Refused reparse point: " + path);
            }
        }
    }

    public static void Write(
        string lnkPath,
        string target,
        string workingDir,
        string appId,
        string description,
        string arguments)
    {
        string parent = Path.GetDirectoryName(lnkPath);
        if (!string.IsNullOrEmpty(parent))
        {
            RefuseReparsePoint(parent);
            Directory.CreateDirectory(parent);
            RefuseReparsePoint(parent);
        }
        RefuseReparsePoint(lnkPath);
        IShellLinkW link = null;
        try
        {
            link = (IShellLinkW)new ShellLink();
            link.SetPath(target);
            link.SetWorkingDirectory(workingDir);
            link.SetDescription(description);
            link.SetArguments(arguments);
            string iconPath = Environment.GetEnvironmentVariable("TRAY_KIT_LNK_ICON");
            if (!string.IsNullOrEmpty(iconPath))
            {
                link.SetIconLocation(iconPath, 0);
            }
            IPropertyStore store = (IPropertyStore)link;
            // PKEY_AppUserModel_ID ({9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}, 5) registers
            // the tray's AUMID so Windows delivers WinRT toast notifications.
            PropertyKey key = new PropertyKey
            {
                fmtid = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"),
                pid = 5
            };
            // CoTaskMem-allocated UTF-16 buffer required so PropVariantClear frees it.
            PropVariant pv = new PropVariant
            {
                vt = VtLpwstr,
                ptr = Marshal.StringToCoTaskMemUni(appId)
            };
            try
            {
                store.SetValue(ref key, ref pv);
                store.Commit();
            }
            finally
            {
                PropVariantClear(ref pv);
            }
            IPersistFile persist = (IPersistFile)link;
            persist.Save(lnkPath, true);
        }
        finally
        {
            if (link != null)
            {
                Marshal.FinalReleaseComObject(link);
            }
        }
    }
}
'@
try {
    Add-Type -TypeDefinition $code -Language CSharp
    [TrayKitShortcut]::Write(
        [string]$env:TRAY_KIT_SHORTCUT_PATH,
        [string]$env:TRAY_KIT_SHORTCUT_TARGET,
        [string]$env:TRAY_KIT_SHORTCUT_WORKDIR,
        [string]$env:TRAY_KIT_SHORTCUT_APP_ID,
        [string]$env:TRAY_KIT_SHORTCUT_DESCRIPTION,
        [string]$env:TRAY_KIT_SHORTCUT_ARGUMENTS
    )
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
exit 0
"""


class ShortcutError(RuntimeError):
    """Creating or removing a Start-menu shortcut failed or was refused."""


class WriteShortcut(Protocol):
    """Callable that creates or updates a Start-menu .lnk with an AUMID."""

    def __call__(
        self,
        *,
        lnk_path: Path,
        target: Path,
        working_dir: Path,
        app_id: str,
        description: str,
        arguments: str,
        icon_path: Path | None = None,
    ) -> None:
        """Write *lnk_path* pointing at *target* with ``PKEY_AppUserModel_ID``."""
        ...


#: Callable that removes a Start-menu .lnk when present.
RemoveShortcut = Callable[[Path], None]


def shortcut_path(app_data: Path, display_name: str) -> Path:
    """Return ``<app_data>/Microsoft/Windows/Start Menu/Programs/<display_name>.lnk``."""
    if not is_valid_windows_segment(display_name):
        raise ValueError(
            f"display_name must be a valid Windows filename: {display_name!r}"
        )
    return app_data.joinpath(*_START_MENU_PARTS, f"{display_name}.lnk")


def open_arguments(settings_file: PurePath) -> str:
    """The Windows command line that opens the tray whose settings are *settings_file*.

    Naming the file keeps the program from trusting whatever folder it is started in.
    """
    return subprocess.list2cmdline([OPEN_FLAG, str(settings_file)])


def is_link_if_present(path: Path) -> bool:
    """True when *path* exists as a symlink or Windows reparse point."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return atomic_write.is_link_like(
        info.st_mode, getattr(info, "st_file_attributes", 0)
    )


def has_link_under(root: Path, target: Path) -> bool:
    """True when *target* or any directory between *root* and *target* is a link."""
    current = target
    while True:
        if is_link_if_present(current):
            return True
        if current == root or current.parent == current:
            return False
        current = current.parent


def _root_keys(environ: Mapping[str, str]) -> list[str]:
    """Each key in *environ* naming SYSTEMROOT, case-insensitively."""
    return [key for key in environ if key.upper() == SYSTEM_ROOT_VARIABLE]


def _local_root(environ: Mapping[str, str]) -> PureWindowsPath | None:
    """The caller's SYSTEMROOT when it is a safe local drive path, else None."""
    keys = _root_keys(environ)
    raw = environ[keys[0]] if keys else ""
    if not raw or not is_absolute_local_path(raw):
        return None
    root = PureWindowsPath(raw)
    if root.is_absolute() and len(root.drive) == _DRIVE_LENGTH:
        return root
    return None


def _system_root(environ: Mapping[str, str]) -> PureWindowsPath:
    """The Windows folder: local SYSTEMROOT when present, else SYSTEM_ROOT_FALLBACK."""
    return _local_root(environ) or PureWindowsPath(SYSTEM_ROOT_FALLBACK)


def _powershell_path(environ: Mapping[str, str]) -> str:
    """Full path to Windows PowerShell 5.1 under the resolved SYSTEMROOT."""
    return str(_system_root(environ).joinpath(*_POWERSHELL_PARTS))


def _child_env(environ: Mapping[str, str]) -> dict[str, str]:
    """Build a minimal allowlisted environment with one deduplicated SYSTEMROOT."""
    kept: dict[str, str] = {}
    for key, value in environ.items():
        upper = key.upper()
        if upper in _ALLOWED_PARENT_ENV and upper not in kept:
            kept[upper] = value
    kept[SYSTEM_ROOT_VARIABLE] = str(_system_root(environ))
    return kept


def _encoded_shortcut_script() -> str:
    """``SHORTCUT_SCRIPT`` encoded as PowerShell ``-EncodedCommand`` expects."""
    return base64.b64encode(SHORTCUT_SCRIPT.encode("utf-16-le")).decode("ascii")


def build_shortcut_argv(
    *,
    lnk_path: Path,
    target: Path,
    working_dir: Path,
    app_id: str,
    description: str,
    arguments: str,
    environ: Mapping[str, str],
    icon_path: Path | None = None,
) -> tuple[list[str], dict[str, str]]:
    """Build the PowerShell 5.1 argv and env for writing one AUMID-tagged ``.lnk``."""
    env = _child_env(environ) | {
        PATH_VARIABLE: str(lnk_path),
        TARGET_VARIABLE: str(target),
        WORKDIR_VARIABLE: str(working_dir),
        APP_ID_VARIABLE: app_id,
        DESCRIPTION_VARIABLE: description,
        ARGUMENTS_VARIABLE: arguments,
        ICON_ENV: str(icon_path) if icon_path is not None else "",
    }
    argv = [
        _powershell_path(environ),
        "-NoProfile",
        "-NonInteractive",
        "-EncodedCommand",
        _encoded_shortcut_script(),
    ]
    return argv, env


def _real_run_shortcut(
    argv: Sequence[str], timeout: float, env: Mapping[str, str]
) -> subprocess.CompletedProcess[str]:  # pragma: no cover - real host seam
    """Run PowerShell with a tree-killing timeout and no console window."""
    return bounded_run.run_bounded(argv, timeout=timeout, env=env, hide_window=True)


def real_write_shortcut(
    *,
    lnk_path: Path,
    target: Path,
    working_dir: Path,
    app_id: str,
    description: str,
    arguments: str,
    icon_path: Path | None = None,
    environ: Mapping[str, str] | None = None,
    run: RunShortcutCmd | None = None,
    timeout_s: float = SHORTCUT_TIMEOUT_S,
) -> None:
    """Create or update *lnk_path* with ``PKEY_AppUserModel_ID = app_id``.

    Refuses a symlink or reparse point at *lnk_path* and raises `ShortcutError` on any
    subprocess launch error, timeout, or non-zero exit.
    """
    if is_link_if_present(lnk_path):
        raise ShortcutError(
            f"shortcut path is a symbolic link or reparse point: {lnk_path}"
        )
    env_in = os.environ if environ is None else environ
    runner = _real_run_shortcut if run is None else run
    argv, env = build_shortcut_argv(
        lnk_path=lnk_path,
        target=target,
        working_dir=working_dir,
        app_id=app_id,
        description=description,
        arguments=arguments,
        icon_path=icon_path,
        environ=env_in,
    )
    try:
        done = runner(argv, timeout_s, env)
    except subprocess.TimeoutExpired as error:
        raise ShortcutError(
            f"shortcut creation timed out after {timeout_s:g} s"
        ) from error
    except OSError as error:
        raise ShortcutError(f"shortcut creation could not run: {error}") from error
    if done.returncode != 0:
        detail = (done.stderr or done.stdout).strip() or f"exit {done.returncode}"
        raise ShortcutError(
            f"shortcut creation failed (exit {done.returncode}): {detail}"
        )


def real_remove_shortcut(lnk_path: Path) -> None:
    """Remove *lnk_path* when it is a regular file; succeed if missing, refuse links."""
    try:
        info = lnk_path.lstat()
    except FileNotFoundError:
        return
    if atomic_write.is_link_like(info.st_mode, getattr(info, "st_file_attributes", 0)):
        raise ShortcutError(
            f"shortcut path is a symbolic link or reparse point: {lnk_path}"
        )
    if not stat.S_ISREG(info.st_mode):
        raise ShortcutError(f"shortcut path is not a regular file: {lnk_path}")
    lnk_path.unlink()
