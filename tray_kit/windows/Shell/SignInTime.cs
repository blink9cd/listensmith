using System;
using System.Runtime.InteropServices;

namespace TrayKit.Shell;

/// <summary>
/// Reads when the user of the current session signed in. Locking the screen or sleeping does not
/// change that time, so it tells one sign-in from the next.
/// </summary>
internal static class SignInTime
{
    private const int CurrentSession = -1;

    // WTS_INFO_CLASS.WTSSessionInfo, which returns one WTSINFOW structure.
    private const int SessionInfoClass = 24;

    // The size of WTSINFOW, and the offset of its LogonTime: eight 32-bit values, 70 UTF-16
    // characters of names, 4 bytes of padding, then ConnectTime, DisconnectTime, LastInputTime,
    // LogonTime, and CurrentTime at 8 bytes each. The layout is the same for x64 and Arm64.
    private const int SessionInfoSize = 216;
    private const int LogonTimeOffset = 200;

    /// <summary>
    /// Asks Windows for the sign-in time of the current session.
    /// </summary>
    /// <returns>The time as a <c>FILETIME</c> count, or <see langword="null"/> when Windows cannot give one.</returns>
    internal static long? Read()
    {
        IntPtr buffer = IntPtr.Zero;
        try
        {
            if (!NativeMethods.WTSQuerySessionInformationW(
                    IntPtr.Zero,
                    CurrentSession,
                    SessionInfoClass,
                    out buffer,
                    out uint byteCount)
                || buffer == IntPtr.Zero
                || byteCount < SessionInfoSize)
            {
                return null;
            }

            long signInTime = Marshal.ReadInt64(buffer, LogonTimeOffset);
            return signInTime > 0 ? signInTime : null;
        }
        catch (TypeLoadException)
        {
            // The base of the exceptions for a missing DLL and a missing entry point.
            return null;
        }
        finally
        {
            if (buffer != IntPtr.Zero)
            {
                NativeMethods.WTSFreeMemory(buffer);
            }
        }
    }

    private static class NativeMethods
    {
        [DllImport("wtsapi32.dll", SetLastError = true, CharSet = CharSet.Unicode, ExactSpelling = true)]
        [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
        [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool WTSQuerySessionInformationW(
            IntPtr hServer,
            int sessionId,
            int wtsInfoClass,
            out IntPtr ppBuffer,
            out uint pBytesReturned);

        [DllImport("wtsapi32.dll", ExactSpelling = true)]
        [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
        internal static extern void WTSFreeMemory(IntPtr pMemory);
    }
}
