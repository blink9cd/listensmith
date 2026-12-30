using System;
using System.IO;
using System.Security;
using System.Text;
using TrayKit.Core;

namespace TrayKit.Shell;

/// <summary>
/// Persists <see cref="AcknowledgmentStore"/> in <c>acknowledged.json</c> beside <c>settings.json</c>.
/// Fails open on read errors and swallows write errors cleanly so the tray never crashes.
/// </summary>
internal static class AcknowledgmentFile
{
    private const string FileName = "acknowledged.json";
    private const string TemporarySuffix = ".tmp";

    /// <summary>
    /// Reads <c>acknowledged.json</c> beside <paramref name="settingsPath"/> without following
    /// symlinks or reparse points, returning <see cref="AcknowledgmentStore.Empty"/> on any defect.
    /// </summary>
    /// <param name="settingsPath">The tray's <c>--settings</c> path, or <see langword="null"/>.</param>
    /// <returns>The loaded <see cref="AcknowledgmentStore"/>, or <see cref="AcknowledgmentStore.Empty"/>.</returns>
    internal static AcknowledgmentStore Read(string? settingsPath)
    {
        try
        {
            if (RecordPath(settingsPath) is not string recordPath)
            {
                return AcknowledgmentStore.Empty;
            }

            using NativeFileOpener.OpenedFile opened = NativeFileOpener.OpenForRead(recordPath);
            if (opened.Stream is null)
            {
                return AcknowledgmentStore.Empty;
            }

            using StreamReader reader = new StreamReader(opened.Stream, Encoding.UTF8, detectEncodingFromByteOrderMarks: true);
            string json = reader.ReadToEnd();
            return AcknowledgmentStore.ParseJson(json);
        }
        catch (Exception ex) when (IsFileFailure(ex))
        {
            return AcknowledgmentStore.Empty;
        }
    }

    /// <summary>
    /// Atomically writes <paramref name="store"/> to <c>acknowledged.json</c> beside
    /// <paramref name="settingsPath"/> using a sibling temporary file and atomic move.
    /// </summary>
    /// <param name="settingsPath">The tray's <c>--settings</c> path, or <see langword="null"/>.</param>
    /// <param name="store">The acknowledgment store to persist.</param>
    internal static void Write(string? settingsPath, AcknowledgmentStore store)
    {
        ArgumentNullException.ThrowIfNull(store);

        string? recordPath = RecordPath(settingsPath);
        if (recordPath is null)
        {
            return;
        }

        string temporaryPath = $"{recordPath}.{Guid.NewGuid():N}{TemporarySuffix}";
        bool moved = false;
        try
        {
            WriteNewFile(temporaryPath, store.ToJson());
            File.Move(temporaryPath, recordPath, overwrite: true);
            moved = true;
        }
        catch (Exception ex) when (IsFileFailure(ex))
        {
            // Keep the tray running even when the state directory is read-only or unavailable.
        }
        finally
        {
            if (!moved)
            {
                TryDelete(temporaryPath);
            }
        }
    }

    private static void WriteNewFile(string path, string text)
    {
        using FileStream stream = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None);
        stream.Write(Encoding.UTF8.GetBytes(text));
        stream.Flush(flushToDisk: true);
    }

    private static void TryDelete(string path)
    {
        try
        {
            File.Delete(path);
        }
        catch (Exception ex) when (IsFileFailure(ex))
        {
            // Best-effort cleanup of the sibling temp file.
        }
    }

    private static string? RecordPath(string? settingsPath)
    {
        if (settingsPath is null || !OpenRequest.NamesOneFile(settingsPath))
        {
            return null;
        }

        string? folder = Path.GetDirectoryName(settingsPath);
        return folder is null ? null : Path.Combine(folder, FileName);
    }

    private static bool IsFileFailure(Exception ex) =>
        ex is IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException or SecurityException;
}
