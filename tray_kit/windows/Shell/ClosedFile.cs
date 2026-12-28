using System;
using System.IO;
using System.Security;
using System.Text;
using TrayKit.Core;

namespace TrayKit.Shell;

/// <summary>
/// Keeps the <see cref="ClosedRecord"/> file beside <c>settings.json</c>. Neither method throws: a
/// record that cannot be read or written only means that the tray shows itself.
/// </summary>
internal static class ClosedFile
{
    private const string TemporarySuffix = ".tmp";

    /// <summary>
    /// Returns whether the user quit the tray during the current sign-in, and deletes a record that
    /// does not say so.
    /// </summary>
    /// <param name="settingsPath">The tray's <c>--settings</c> path, or <see langword="null"/>.</param>
    /// <returns><see langword="true"/> when the tray must stay closed.</returns>
    internal static bool KeepsClosed(string? settingsPath)
    {
        try
        {
            if (RecordPath(settingsPath) is not string recordPath)
            {
                return false;
            }

            if (HoldsCurrentSignIn(recordPath))
            {
                return true;
            }

            File.Delete(recordPath);
            return false;
        }
        catch (Exception ex) when (IsFileFailure(ex))
        {
            return false;
        }
    }

    /// <summary>
    /// Records that the user quit the tray, unless Windows cannot give the sign-in time.
    /// </summary>
    /// <param name="settingsPath">The tray's <c>--settings</c> path, or <see langword="null"/>.</param>
    internal static void Write(string? settingsPath)
    {
        try
        {
            if (RecordPath(settingsPath) is not string recordPath || SignInTime.Read() is not long signInTime)
            {
                return;
            }

            // Moving a finished file into place means that a starting tray never reads half a record.
            string temporaryPath = recordPath + TemporarySuffix;
            WriteNewFile(temporaryPath, ClosedRecord.Format(signInTime));
            File.Move(temporaryPath, recordPath, overwrite: true);
        }
        catch (Exception ex) when (IsFileFailure(ex))
        {
            // Quit must still close the tray, which then returns at its next scheduled start.
        }
    }

    // Deleting removes a link itself, and creating the file new refuses one put back in between, so the
    // write never lands in a file that a link names.
    private static void WriteNewFile(string path, string text)
    {
        File.Delete(path);
        using FileStream stream = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None);
        stream.Write(Encoding.ASCII.GetBytes(text));
    }

    // A path that does not name one file gives no record: a relative one would put it in the current
    // directory.
    private static string? RecordPath(string? settingsPath)
    {
        if (settingsPath is null || !OpenRequest.NamesOneFile(settingsPath))
        {
            return null;
        }

        string? folder = Path.GetDirectoryName(settingsPath);
        return folder is null ? null : Path.Combine(folder, ClosedRecord.FileName);
    }

    // The file is closed again before the caller deletes it.
    private static bool HoldsCurrentSignIn(string recordPath)
    {
        using NativeFileOpener.OpenedFile opened = NativeFileOpener.OpenForRead(recordPath);
        return opened.Stream is not null
            && ClosedRecord.KeepsClosed(opened.Stream, opened.Facts.Length, SignInTime.Read());
    }

    private static bool IsFileFailure(Exception ex) =>
        ex is IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException or SecurityException;
}
