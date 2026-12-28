using System;

namespace TrayKit.Core;

/// <summary>
/// Tracks the last observed fingerprint of a watched file (used by <c>TrayIcon</c> to filter
/// <c>FileSystemWatcher</c> bursts on <c>settings.TrayFile</c>), mirroring
/// <c>MenubarKitCore.PageReloadTracker</c>.
/// </summary>
public sealed class PageReloadTracker
{
    private FileFingerprint? lastFingerprint;

    /// <summary>
    /// Gets the path currently being watched, or <see langword="null"/> before <see cref="Reset"/> is called.
    /// </summary>
    public string? WatchedPath { get; private set; }

    /// <summary>
    /// Starts tracking <paramref name="path"/> with its initial <paramref name="fingerprint"/>.
    /// </summary>
    /// <param name="path">The file path to watch.</param>
    /// <param name="fingerprint">The initial fingerprint, or <see langword="null"/> if the file is missing.</param>
    public void Reset(string path, FileFingerprint? fingerprint)
    {
        ArgumentNullException.ThrowIfNull(path);
        WatchedPath = path;
        lastFingerprint = fingerprint;
    }

    /// <summary>
    /// Compares <paramref name="now"/> against the last observed fingerprint and updates the tracker.
    /// </summary>
    /// <param name="now">The current file fingerprint, or <see langword="null"/> if the file is missing.</param>
    /// <returns>The <see cref="PageReloadAction"/> to take.</returns>
    public PageReloadAction Observe(FileFingerprint? now)
    {
        if (Equals(now, lastFingerprint))
        {
            return PageReloadAction.None;
        }

        lastFingerprint = now;
        return now is null ? PageReloadAction.BecameMissing : PageReloadAction.Reload;
    }
}
