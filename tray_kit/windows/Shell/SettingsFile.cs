using System;
using System.IO;
using System.Security;
using TrayKit.Core;

namespace TrayKit.Shell;

/// <summary>
/// Reads a tool's <c>settings.json</c> from disk, refusing anything but a regular file.
/// </summary>
internal static class SettingsFile
{
    /// <summary>
    /// What the tray shows when the settings cannot be used.
    /// </summary>
    internal const string InvalidText = "Settings could not be read.";

    /// <summary>
    /// Opens and validates the settings at <paramref name="settingsPath"/>.
    /// </summary>
    /// <param name="settingsPath">The file to read, or <see langword="null"/> when there is none.</param>
    /// <returns>A <see cref="Result{T}"/> holding either the parsed settings or a failure reason.</returns>
    internal static Result<TraySettings> Read(string? settingsPath)
    {
        using NativeFileOpener.OpenedFile opened = NativeFileOpener.OpenForRead(settingsPath);
        if (!opened.Facts.Exists
            || !opened.Facts.IsRegularFile
            || opened.Facts.IsReparsePoint
            || opened.Stream is null)
        {
            return new Result<TraySettings>(null, InvalidText);
        }

        try
        {
            return SettingsReader.Read(opened.Stream, opened.Stream.Length);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException or SecurityException)
        {
            return new Result<TraySettings>(null, InvalidText);
        }
    }
}
