using System;
using System.Diagnostics.CodeAnalysis;
using System.Globalization;
using System.IO;
using System.Threading;
using System.Threading.Tasks;
using WindowsAdapter.Core;

namespace WindowsAdapter.Host;

/// <summary>
/// Coordinates the live SMTC snapshot channel, config hot-reload polling, periodic heartbeats,
/// queue draining, and graceful shutdown for the foreground Windows host process.
/// </summary>
[ExcludeFromCodeCoverage(Justification = "Coordinates live SMTC channel, timers, and OS shutdown signals.")]
internal sealed class HostRuntime : IDisposable
{
    private const string SubmitListensPath = "1/submit-listens";

    private static readonly TimeSpan TickInterval = TimeSpan.FromSeconds(5);
    private static readonly TimeSpan DrainInterval = TimeSpan.FromSeconds(60);
    private static readonly TimeSpan ShutdownFlushTimeout = TimeSpan.FromSeconds(3);

    private readonly string configPath;
    private readonly string homeDir;
    private readonly SessionCoordinator coordinator;
    private readonly long startedAtUnix;
    private readonly int pid;
    private readonly object statusGate = new();
    private readonly CancellationTokenSource shutdownCts = new();
    private readonly ManualResetEventSlim shutdownDone = new(initialState: false);

    private AdapterConfig config;
    private QueueStore queueStore;
    private LoopbackHttpClient httpClient;
    private QueueDrainer queueDrainer;
    private NowPlayingSink nowPlayingSink;

    private long? lastStoreOkAt;
    private long? lastRelayOkAt;
    private string? lastConfigError;
    private string? lastStoreError;
    private string? lastRelayError;
    private long transportGeneration;
    private bool statusDirty;
    private DateTimeOffset lastDrainAt;
    private bool disposed;

    /// <summary>
    /// Initializes a new instance of the <see cref="HostRuntime"/> class.
    /// </summary>
    /// <param name="initialConfig">Initial validated adapter configuration.</param>
    /// <param name="configPath">Full path to <c>windows.json</c> for hot-reload watching.</param>
    /// <param name="homeDir">User home directory used for default config values on reload.</param>
    public HostRuntime(AdapterConfig initialConfig, string configPath, string homeDir)
    {
        this.configPath = configPath;
        this.homeDir = homeDir;
        config = initialConfig;
        coordinator = new SessionCoordinator(initialConfig, Guid.NewGuid);
        startedAtUnix = DateTimeOffset.UtcNow.ToUnixTimeSeconds();
        pid = Environment.ProcessId;
        lastDrainAt = DateTimeOffset.UtcNow;

        queueStore = new QueueStore(initialConfig.DataDir);
        httpClient = new LoopbackHttpClient(initialConfig.TokenPath, initialConfig.AllowNonLoopback, homeDir);
        queueDrainer = new QueueDrainer(
            queueStore,
            httpClient,
            BuildEndpointUri(initialConfig.StoreUrl, SubmitListensPath),
            () => DateTimeOffset.UtcNow,
            homeDir);
        long initialGeneration = transportGeneration;
        nowPlayingSink = new NowPlayingSink(
            httpClient,
            BuildEndpointUri(initialConfig.RelayUrl, SubmitListensPath),
            result => OnRelayResult(result, initialGeneration));
    }

    /// <summary>
    /// Connects to SMTC, runs the main async event and timer loop, and shuts down cleanly on signal.
    /// </summary>
    /// <returns>Process exit code (<c>0</c> on clean exit).</returns>
    public async Task<int> RunAsync()
    {
        ConsoleCancelEventHandler cancelHandler = (_, e) =>
        {
            e.Cancel = true;
            shutdownCts.Cancel();
        };
        EventHandler processExitHandler = (_, _) =>
        {
            shutdownCts.Cancel();
            shutdownDone.Wait(ShutdownFlushTimeout);
        };

        Console.CancelKeyPress += cancelHandler;
        AppDomain.CurrentDomain.ProcessExit += processExitHandler;

        try
        {
            using SmtcBridge bridge = await SmtcBridge.ConnectAsync(shutdownCts.Token).ConfigureAwait(false);
            using ConfigWatcher watcher = new(configPath, homeDir, OnConfigReloadedAsync, OnConfigError);

            WriteStatus(running: true);
            await RunLoopAsync(bridge, watcher, shutdownCts.Token).ConfigureAwait(false);
            await PerformShutdownAsync().ConfigureAwait(false);
            return 0;
        }
        catch (OperationCanceledException) when (shutdownCts.IsCancellationRequested)
        {
            await PerformShutdownAsync().ConfigureAwait(false);
            return 0;
        }
        finally
        {
            shutdownDone.Set();
            Console.CancelKeyPress -= cancelHandler;
            AppDomain.CurrentDomain.ProcessExit -= processExitHandler;
        }
    }

    /// <inheritdoc/>
    public void Dispose()
    {
        if (disposed)
        {
            return;
        }

        disposed = true;
        httpClient.Dispose();
        shutdownCts.Dispose();
        shutdownDone.Dispose();
    }

    private static Uri BuildEndpointUri(Uri baseUrl, string relativePath)
    {
        string trimmed = baseUrl.AbsoluteUri.TrimEnd('/');
        return new Uri(string.Create(CultureInfo.InvariantCulture, $"{trimmed}/{relativePath}"), UriKind.Absolute);
    }

    private async Task RunLoopAsync(SmtcBridge bridge, ConfigWatcher watcher, CancellationToken token)
    {
        using PeriodicTimer tickTimer = new(TickInterval);
        Task<bool> readTask = bridge.Reader.WaitToReadAsync(token).AsTask();
        Task<bool> tickTask = tickTimer.WaitForNextTickAsync(token).AsTask();

        while (!token.IsCancellationRequested)
        {
            Task completed = await Task.WhenAny(readTask, tickTask).ConfigureAwait(false);
            if (ReferenceEquals(completed, readTask))
            {
                if (!await readTask.ConfigureAwait(false))
                {
                    break;
                }

                while (bridge.Reader.TryRead(out SmtcSnapshot? snapshot))
                {
                    CoordinatorOutput output = coordinator.HandleSnapshot(snapshot);
                    await ProcessOutputAsync(output, token).ConfigureAwait(false);
                }

                FlushDirtyStatus();
                readTask = bridge.Reader.WaitToReadAsync(token).AsTask();
            }
            else
            {
                if (!await tickTask.ConfigureAwait(false))
                {
                    break;
                }

                await HandleTickAsync(watcher, token).ConfigureAwait(false);
                tickTask = tickTimer.WaitForNextTickAsync(token).AsTask();
            }
        }
    }

    private async Task HandleTickAsync(ConfigWatcher watcher, CancellationToken token)
    {
        await watcher.PollAsync(token).ConfigureAwait(false);

        DateTimeOffset now = DateTimeOffset.UtcNow;
        CoordinatorOutput tickOutput = coordinator.Tick(now);
        await ProcessOutputAsync(tickOutput, token).ConfigureAwait(false);

        if (now - lastDrainAt >= DrainInterval)
        {
            lastDrainAt = now;
            await DrainQueueAsync(token).ConfigureAwait(false);
        }

        WriteStatus(running: true);
    }

    private async Task ProcessOutputAsync(CoordinatorOutput output, CancellationToken token)
    {
        bool enqueuedAny = false;
        foreach (ClosedPlay play in output.ClosedPlays)
        {
            if (TryEnqueueClosedPlay(play))
            {
                enqueuedAny = true;
            }
        }

        foreach (NowPlayingEvent evt in output.NowPlayingEvents)
        {
            TrySubmitNowPlaying(evt);
        }

        if (enqueuedAny)
        {
            await DrainQueueAsync(token).ConfigureAwait(false);
        }

        if (output.StatusChanged || enqueuedAny)
        {
            WriteStatus(running: true);
        }
    }

    private bool TryEnqueueClosedPlay(ClosedPlay play)
    {
        try
        {
            byte[] json = RecordBuilder.BuildSingleListenJson(play, config);
            queueStore.EnqueueAtomic(play.ListenedAtUnix, play.PlayId, play.Piece, json);
            return true;
        }
        catch (InvalidDataException ex)
        {
            lock (statusGate)
            {
                lastStoreError = ex.Message;
            }

            WriteStatus(running: true);
            return false;
        }
    }

    private void TrySubmitNowPlaying(NowPlayingEvent evt)
    {
        try
        {
            byte[] json = RecordBuilder.BuildNowPlayingJson(evt, config);
            nowPlayingSink.Submit(json, evt.State == PlaybackState.Stopped);
        }
        catch (InvalidDataException ex)
        {
            lock (statusGate)
            {
                lastRelayError = ex.Message;
            }

            WriteStatus(running: true);
        }
    }

    private async Task DrainQueueAsync(CancellationToken token)
    {
        DrainResult result;
        try
        {
            result = await queueDrainer.DrainOnceAsync(token).ConfigureAwait(false);
        }
        catch (Exception ex) when (ex is InvalidDataException or IOException or UnauthorizedAccessException)
        {
            lock (statusGate)
            {
                lastStoreError = ex.Message;
            }

            WriteStatus(running: true);
            return;
        }

        bool changed = result.SentCount > 0 || result.RefusedCount > 0 || result.BackoffTriggered;

        lock (statusGate)
        {
            if (result.LastOkAtUnix.HasValue)
            {
                lastStoreOkAt = result.LastOkAtUnix.Value;
            }

            if (result.BackoffTriggered)
            {
                lastStoreError = result.LastError;
            }
            else if (result.SentCount > 0)
            {
                lastStoreError = null;
            }
        }

        if (changed)
        {
            WriteStatus(running: true);
        }
    }

    private async Task OnConfigReloadedAsync(AdapterConfig newConfig, CancellationToken token)
    {
        bool transportChanged = !Uri.Equals(config.StoreUrl, newConfig.StoreUrl)
            || !Uri.Equals(config.RelayUrl, newConfig.RelayUrl)
            || !string.Equals(config.TokenPath, newConfig.TokenPath, StringComparison.Ordinal)
            || !string.Equals(config.DataDir, newConfig.DataDir, StringComparison.Ordinal)
            || config.AllowNonLoopback != newConfig.AllowNonLoopback;

        config = newConfig;
        long nextGeneration;
        lock (statusGate)
        {
            lastConfigError = null;
            if (transportChanged)
            {
                transportGeneration++;
                lastStoreError = null;
                lastRelayError = null;
            }

            nextGeneration = transportGeneration;
        }

        if (transportChanged)
        {
            NowPlayingSink previousSink = nowPlayingSink;
            LoopbackHttpClient previousClient = httpClient;
            queueStore = new QueueStore(newConfig.DataDir);
            httpClient = new LoopbackHttpClient(newConfig.TokenPath, newConfig.AllowNonLoopback, homeDir);
            queueDrainer = new QueueDrainer(
                queueStore,
                httpClient,
                BuildEndpointUri(newConfig.StoreUrl, SubmitListensPath),
                () => DateTimeOffset.UtcNow,
                homeDir);
            nowPlayingSink = new NowPlayingSink(
                httpClient,
                BuildEndpointUri(newConfig.RelayUrl, SubmitListensPath),
                result => OnRelayResult(result, nextGeneration));

            try
            {
                await previousSink.FlushAsync(token).ConfigureAwait(false);
            }
            finally
            {
                previousClient.Dispose();
            }
        }

        CoordinatorOutput reloadOutput = coordinator.ReloadConfig(newConfig, DateTimeOffset.UtcNow);
        foreach (NowPlayingEvent evt in reloadOutput.NowPlayingEvents)
        {
            TrySubmitNowPlaying(evt);
        }

        WriteStatus(running: true);
    }

    private void OnConfigError(string message)
    {
        lock (statusGate)
        {
            lastConfigError = message;
        }

        WriteStatus(running: true);
    }

    private void OnRelayResult(HttpPostResult result, long generation)
    {
        // Called from NowPlayingSink's background worker; update status fields only and let
        // RunLoopAsync flush status.json on the single-threaded coordinator loop.
        lock (statusGate)
        {
            if (generation != transportGeneration)
            {
                return;
            }

            if (result.Error is null && result.StatusCode is >= 200 and < 300)
            {
                lastRelayOkAt = DateTimeOffset.UtcNow.ToUnixTimeSeconds();
                lastRelayError = null;
            }
            else
            {
                lastRelayError = result.Error ?? "relay request failed";
            }

            statusDirty = true;
        }
    }

    private void FlushDirtyStatus()
    {
        bool shouldWrite;
        lock (statusGate)
        {
            shouldWrite = statusDirty;
        }

        if (shouldWrite)
        {
            WriteStatus(running: true);
        }
    }

    private async Task PerformShutdownAsync()
    {
        CoordinatorOutput shutdownOutput = coordinator.Shutdown(DateTimeOffset.UtcNow);
        foreach (ClosedPlay play in shutdownOutput.ClosedPlays)
        {
            TryEnqueueClosedPlay(play);
        }

        foreach (NowPlayingEvent evt in shutdownOutput.NowPlayingEvents)
        {
            TrySubmitNowPlaying(evt);
        }

        using CancellationTokenSource flushCts = new(ShutdownFlushTimeout);
        try
        {
            await nowPlayingSink.FlushAsync(flushCts.Token).ConfigureAwait(false);
        }
        catch (OperationCanceledException)
        {
            // Best-effort flush timed out during process exit.
        }

        WriteStatus(running: false);
    }

    private void WriteStatus(bool running)
    {
        QueueStore currentStore = queueStore;
        string targetDataDir = config.DataDir;
        int queueDepth = 0;
        int refusedCount = 0;
        string? queueIoError = null;

        try
        {
            queueDepth = currentStore.PendingCount();
            refusedCount = currentStore.RefusedCount();
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            queueIoError = ex.Message;
            Console.Error.WriteLine($"WARN: failed to read queue counts: {ex.Message}");
        }

        StatusSnapshot snapshot;
        lock (statusGate)
        {
            statusDirty = false;
            string? combinedError = lastConfigError ?? lastStoreError ?? lastRelayError ?? queueIoError;
            snapshot = new StatusSnapshot(
                Running: running,
                Pid: pid,
                Version: RecordBuilder.SubmissionClientVersion,
                StartedAt: startedAtUnix,
                UpdatedAt: DateTimeOffset.UtcNow.ToUnixTimeSeconds(),
                QueueDepth: queueDepth,
                RefusedCount: refusedCount,
                ActivePlayers: coordinator.ActivePlayers,
                UnknownPlayers: coordinator.UnknownPlayers,
                LastStoreOkAt: lastStoreOkAt,
                LastRelayOkAt: lastRelayOkAt,
                LastError: combinedError);
        }

        try
        {
            StatusStore.WriteAtomic(targetDataDir, snapshot);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            Console.Error.WriteLine($"WARN: failed to write status snapshot: {ex.Message}");
        }
    }
}
