using System;
using System.Diagnostics.CodeAnalysis;
using System.IO;
using System.Threading;
using System.Threading.Tasks;
using WindowsAdapter.Core;

namespace WindowsAdapter.Host;

/// <summary>
/// Watches <c>windows.json</c> for changes using a <see cref="FileSystemWatcher"/> hint
/// paired with last-write timestamp polling, handling missing directories and transient save locks.
/// </summary>
[ExcludeFromCodeCoverage(Justification = "Filesystem watcher integration for the live Windows host process.")]
internal sealed class ConfigWatcher : IDisposable
{
    private readonly string rawConfigPath;
    private readonly string fullConfigPath;
    private readonly string configDirectory;
    private readonly string configFileName;
    private readonly string homeDir;
    private readonly Func<AdapterConfig, CancellationToken, Task> onReloadAsync;
    private readonly Action<string>? onError;

    private FileSystemWatcher? watcher;
    private bool lastExists;
    private DateTime lastWriteUtc;
    private int dirtyFlag;
    private bool disposed;

    /// <summary>
    /// Initializes a new instance of the <see cref="ConfigWatcher"/> class.
    /// </summary>
    /// <param name="configPath">Path to <c>windows.json</c>.</param>
    /// <param name="homeDir">User home directory used for default config values.</param>
    /// <param name="onReloadAsync">Async callback invoked when a new configuration is loaded.</param>
    /// <param name="onError">Optional callback invoked when a changed config file is malformed.</param>
    public ConfigWatcher(
        string configPath,
        string homeDir,
        Func<AdapterConfig, CancellationToken, Task> onReloadAsync,
        Action<string>? onError = null)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(configPath);
        ArgumentException.ThrowIfNullOrWhiteSpace(homeDir);
        ArgumentNullException.ThrowIfNull(onReloadAsync);

        PathSafety.ThrowIfLinkedPath(configPath, "Configuration", homeDir);
        rawConfigPath = configPath;
        fullConfigPath = Path.GetFullPath(configPath);
        configDirectory = Path.GetDirectoryName(fullConfigPath) ?? ".";
        configFileName = Path.GetFileName(fullConfigPath);
        this.homeDir = homeDir;
        this.onReloadAsync = onReloadAsync;
        this.onError = onError;

        (lastExists, lastWriteUtc) = ProbeFileState();
        TryAttachWatcher();
    }

    /// <summary>
    /// Checks whether the configuration file has changed since the last load and reloads it when needed.
    /// </summary>
    /// <param name="cancellationToken">Cancellation token forwarded to the reload callback.</param>
    /// <returns>A task that completes when polling and any triggered reload finish.</returns>
    public async Task PollAsync(CancellationToken cancellationToken)
    {
        if (disposed)
        {
            return;
        }

        if (watcher is null)
        {
            TryAttachWatcher();
        }

        bool hintTriggered = Interlocked.Exchange(ref dirtyFlag, 0) != 0;
        (bool exists, DateTime writeUtc) = ProbeFileState();

        bool stateChanged = exists != lastExists || (exists && writeUtc != lastWriteUtc);
        if (!hintTriggered && !stateChanged)
        {
            return;
        }

        AdapterConfig reloaded;
        try
        {
            reloaded = AdapterConfigLoader.Load(rawConfigPath, homeDir);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            // Transient lock during an editor or atomic rename save; retry on the next poll tick.
            Interlocked.Exchange(ref dirtyFlag, 1);
            return;
        }
        catch (InvalidDataException ex)
        {
            // Record the timestamp so the same malformed file is not reported repeatedly until edited.
            lastExists = exists;
            lastWriteUtc = writeUtc;
            onError?.Invoke($"config reload failed: {ex.Message}");
            return;
        }

        lastExists = exists;
        lastWriteUtc = writeUtc;
        await onReloadAsync(reloaded, cancellationToken).ConfigureAwait(false);
    }

    /// <inheritdoc/>
    public void Dispose()
    {
        if (disposed)
        {
            return;
        }

        disposed = true;
        DetachWatcher();
    }

    private void DetachWatcher()
    {
        if (watcher is not null)
        {
            watcher.EnableRaisingEvents = false;
            watcher.Changed -= OnWatcherEvent;
            watcher.Created -= OnWatcherEvent;
            watcher.Deleted -= OnWatcherEvent;
            watcher.Renamed -= OnWatcherRenamed;
            watcher.Error -= OnWatcherError;
            watcher.Dispose();
            watcher = null;
        }
    }

    private (bool Exists, DateTime WriteUtc) ProbeFileState()
    {
        try
        {
            if (!File.Exists(fullConfigPath))
            {
                return (false, DateTime.MinValue);
            }

            return (true, File.GetLastWriteTimeUtc(fullConfigPath));
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            return (lastExists, lastWriteUtc);
        }
    }

    private void TryAttachWatcher()
    {
        if (!Directory.Exists(configDirectory))
        {
            return;
        }

        try
        {
            watcher = new FileSystemWatcher(configDirectory, configFileName)
            {
                NotifyFilter = NotifyFilters.LastWrite
                    | NotifyFilters.FileName
                    | NotifyFilters.CreationTime
                    | NotifyFilters.Size,
                IncludeSubdirectories = false,
            };
            watcher.Changed += OnWatcherEvent;
            watcher.Created += OnWatcherEvent;
            watcher.Deleted += OnWatcherEvent;
            watcher.Renamed += OnWatcherRenamed;
            watcher.Error += OnWatcherError;
            watcher.EnableRaisingEvents = true;
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ArgumentException)
        {
            DetachWatcher();
        }
    }

    private void OnWatcherEvent(object sender, FileSystemEventArgs e)
    {
        Interlocked.Exchange(ref dirtyFlag, 1);
    }

    private void OnWatcherRenamed(object sender, RenamedEventArgs e)
    {
        Interlocked.Exchange(ref dirtyFlag, 1);
    }

    private void OnWatcherError(object sender, ErrorEventArgs e)
    {
        Interlocked.Exchange(ref dirtyFlag, 1);
    }
}
