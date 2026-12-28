using System;

namespace TrayKit.Core;

/// <summary>
/// Recognizes a tray opened by its user, from the Start menu, rather than by its scheduled task. The
/// Start-menu entry names the settings file, because the settings name a command to run: a file found
/// in whatever folder the program was started in could belong to someone else.
/// </summary>
public static class OpenRequest
{
    /// <summary>
    /// Precedes the settings path when the Start-menu entry starts the program. The installer writes
    /// the same flag, so it is part of the tray contract.
    /// </summary>
    public const string OpenFlag = "--open";

    /// <summary>
    /// Precedes the settings path when the scheduled task starts the program as the tray itself.
    /// </summary>
    public const string SettingsFlag = "--settings";

    // The length of a drive root such as C:\.
    private const int DriveRootLength = 3;

    /// <summary>
    /// Finds the settings of the tray that the arguments ask to open.
    /// </summary>
    /// <param name="args">Command-line arguments passed to the process.</param>
    /// <returns>
    /// The path after <see cref="OpenFlag"/>, or <see langword="null"/> when there is none or when
    /// <see cref="SettingsFlag"/> appears too, so that the scheduled task can never be redirected.
    /// </returns>
    public static string? SettingsToOpen(string[] args)
    {
        ArgumentNullException.ThrowIfNull(args);

        if (Array.IndexOf(args, SettingsFlag) >= 0)
        {
            return null;
        }

        int flag = Array.IndexOf(args, OpenFlag);
        return flag >= 0 && flag + 1 < args.Length && args[flag + 1].Length > 0 ? args[flag + 1] : null;
    }

    /// <summary>
    /// Whether a path starts at the root of a drive, so that it means the same file whatever folder the
    /// program was started in. Windows looks a relative path up in the current directory or drive, which
    /// someone else may have prepared, and a network path (<c>\\server\share</c>) names a file that
    /// another computer controls. A device path (<c>\\?\</c>) can stand for either.
    /// </summary>
    /// <param name="path">The settings path to judge.</param>
    /// <returns>
    /// <see langword="true"/> for a drive letter, a colon, and a separator, whatever follows them.
    /// </returns>
    public static bool NamesOneFile(string path)
    {
        ArgumentNullException.ThrowIfNull(path);

        return path.Length >= DriveRootLength
            && char.IsAsciiLetter(path[0])
            && path[1] == ':'
            && path[2] is '\\' or '/';
    }
}
