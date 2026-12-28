using System;
using System.IO;
using System.Security;
using System.Text.Json;
using System.Windows;
using TrayKit.Core;

namespace TrayKit.Shell;

/// <summary>
/// Watches a single local file for fingerprint changes and dispatches notifications onto the WPF UI thread,
/// recovering automatically when the underlying <see cref="FileSystemWatcher"/> raises an error.
/// </summary>
internal sealed class TrayFileWatcher : IDisposable
{
    private readonly Action onChanged;
    private readonly PageReloadTracker reloadTracker = new PageReloadTracker();
    private FileSystemWatcher? watcher;
    private string? watchedPath;
    private bool disposed;

    /// <summary>
    /// Initializes a new instance of the <see cref="TrayFileWatcher"/> class.
    /// </summary>
    /// <param name="onChanged">Callback invoked on the WPF UI thread when the watched file changes or recovers.</param>
    public TrayFileWatcher(Action onChanged)
    {
        ArgumentNullException.ThrowIfNull(onChanged);
        this.onChanged = onChanged;
    }

    /// <summary>
    /// Gets a value indicating whether an active <see cref="FileSystemWatcher"/> is currently attached.
    /// </summary>
    public bool IsWatching => watcher is not null;

    /// <summary>
    /// Resets the change tracker for <paramref name="filePath"/> and starts watching it.
    /// </summary>
    /// <param name="filePath">Absolute path to the file to watch.</param>
    public void ResetAndWatch(string filePath)
    {
        ArgumentNullException.ThrowIfNull(filePath);
        reloadTracker.Reset(filePath, ReadFingerprint(filePath));
        StartWatching(filePath);
    }

    /// <summary>
    /// Begins watching <paramref name="filePath"/> if not already watching it.
    /// </summary>
    /// <param name="filePath">Absolute path to the file to watch.</param>
    public void StartWatching(string filePath)
    {
        ArgumentNullException.ThrowIfNull(filePath);

        if (disposed)
        {
            return;
        }

        if (watcher is not null && string.Equals(watchedPath, filePath, StringComparison.OrdinalIgnoreCase))
        {
            return;
        }

        DisposeWatcher();
        watchedPath = filePath;

        string? directory = Path.GetDirectoryName(filePath);
        string fileName = Path.GetFileName(filePath);
        if (string.IsNullOrEmpty(directory)
            || string.IsNullOrEmpty(fileName)
            || !Directory.Exists(directory))
        {
            return;
        }

        try
        {
            FileSystemWatcher candidate = new FileSystemWatcher(directory)
            {
                Filter = fileName,
                NotifyFilter = NotifyFilters.FileName | NotifyFilters.LastWrite | NotifyFilters.Size,
                IncludeSubdirectories = false,
            };
            candidate.Changed += OnWatcherEvent;
            candidate.Created += OnWatcherEvent;
            candidate.Renamed += OnWatcherRenamed;
            candidate.Deleted += OnWatcherEvent;
            candidate.Error += OnWatcherError;
            candidate.EnableRaisingEvents = true;
            watcher = candidate;
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException)
        {
            DisposeWatcher();
        }
    }

    /// <summary>
    /// Stops watching and releases the underlying <see cref="FileSystemWatcher"/>.
    /// </summary>
    public void DisposeWatcher()
    {
        if (watcher is null)
        {
            return;
        }

        watcher.EnableRaisingEvents = false;
        watcher.Changed -= OnWatcherEvent;
        watcher.Created -= OnWatcherEvent;
        watcher.Renamed -= OnWatcherRenamed;
        watcher.Deleted -= OnWatcherEvent;
        watcher.Error -= OnWatcherError;
        watcher.Dispose();
        watcher = null;
    }

    /// <inheritdoc />
    public void Dispose()
    {
        if (disposed)
        {
            return;
        }

        disposed = true;
        DisposeWatcher();
        watchedPath = null;
    }

    /// <summary>
    /// Reads and evaluates <see cref="TraySettings.TrayFile"/> without following reparse points,
    /// returning both the <see cref="TraySummary"/> and whether the file was freshly readable.
    /// </summary>
    /// <param name="activeSettings">Validated tray settings.</param>
    /// <returns>The evaluated summary and a flag indicating whether the file was validly read and not stale.</returns>
    internal static (TraySummary Summary, bool Readable) ReadTraySummary(TraySettings activeSettings)
    {
        using NativeFileOpener.OpenedFile opened = NativeFileOpener.OpenForRead(activeSettings.TrayFile);
        if (opened.Stream is null)
        {
            return (TrayReader.Read(opened.Facts, Stream.Null, DateTimeOffset.UtcNow, activeSettings), false);
        }

        TraySummary summary = TrayReader.Read(opened.Facts, opened.Stream, DateTimeOffset.UtcNow, activeSettings);
        return (summary, !summary.Stale && IsValidEnvelope(opened.Stream, summary, activeSettings.AttentionKey));
    }

    // Re-check the JSON envelope only when TrayReader returns a single Unknown row, so transient
    // parse failures never wipe persisted acknowledgments.
    private static bool IsValidEnvelope(Stream stream, TraySummary summary, string attentionKey)
    {
        if (summary.Count != 1 || summary.Worst != Light.Unknown || summary.Rows.Count != 1)
        {
            return true;
        }

        try
        {
            if (!stream.CanSeek)
            {
                return false;
            }

            stream.Position = 0;
            using JsonDocument doc = JsonDocument.Parse(stream);
            JsonElement root = doc.RootElement;
            return root.ValueKind == JsonValueKind.Object
                && root.TryGetProperty("format", out JsonElement fmt)
                && fmt.ValueKind == JsonValueKind.Number
                && fmt.TryGetInt32(out int v)
                && v == 1
                && root.TryGetProperty("built", out JsonElement built)
                && built.ValueKind == JsonValueKind.String
                && root.TryGetProperty(attentionKey, out JsonElement items)
                && items.ValueKind == JsonValueKind.Array;
        }
        catch (Exception ex) when (ex is IOException or JsonException or NotSupportedException)
        {
            return false;
        }
    }

    private static FileFingerprint? ReadFingerprint(string path)
    {
        try
        {
            FileInfo info = new FileInfo(path);
            return info.Exists ? new FileFingerprint(info.LastWriteTimeUtc.Ticks, info.Length) : null;
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException or SecurityException)
        {
            return null;
        }
    }

    private void OnWatcherEvent(object sender, FileSystemEventArgs e)
    {
        ScheduleWatchedRefresh();
    }

    private void OnWatcherRenamed(object sender, RenamedEventArgs e)
    {
        ScheduleWatchedRefresh();
    }

    private void OnWatcherError(object sender, ErrorEventArgs e)
    {
        Application? app = Application.Current;
        if (disposed || app is null)
        {
            return;
        }

        _ = app.Dispatcher.BeginInvoke(() =>
        {
            if (disposed)
            {
                return;
            }

            string? pathToResume = watchedPath;
            DisposeWatcher();
            if (pathToResume is not null)
            {
                StartWatching(pathToResume);
                onChanged();
            }
        });
    }

    private void ScheduleWatchedRefresh()
    {
        Application? app = Application.Current;
        if (disposed || app is null)
        {
            return;
        }

        _ = app.Dispatcher.BeginInvoke(() =>
        {
            if (disposed || watchedPath is null)
            {
                return;
            }

            if (reloadTracker.Observe(ReadFingerprint(watchedPath)) != PageReloadAction.None)
            {
                onChanged();
            }
        });
    }
}
