using System;
using System.Threading;
using System.Threading.Tasks;

namespace WindowsAdapter.Core;

/// <summary>
/// Coalescing single-flight sender for ephemeral now-playing updates to the Listensmith relay.
/// </summary>
internal sealed class NowPlayingSink
{
    private static readonly TimeSpan RequestTimeout = TimeSpan.FromSeconds(2.0);
    private static readonly TimeSpan CancelDrainGrace = TimeSpan.FromSeconds(2.0);

    private readonly IHubPoster poster;
    private readonly Uri relayEndpoint;
    private readonly Action<HttpPostResult> onResult;
    private readonly object gate = new();

    private PendingSnapshot? pending;
    private Task? activeWorker;
    private CancellationTokenSource? activeCts;

    /// <summary>
    /// Initializes a new instance of the <see cref="NowPlayingSink"/> class.
    /// </summary>
    /// <param name="poster">HTTP client used to deliver now-playing payloads.</param>
    /// <param name="relayEndpoint">Full endpoint URI for relay updates.</param>
    /// <param name="onResult">Callback invoked after each HTTP POST completes.</param>
    public NowPlayingSink(IHubPoster poster, Uri relayEndpoint, Action<HttpPostResult> onResult)
    {
        ArgumentNullException.ThrowIfNull(poster);
        ArgumentNullException.ThrowIfNull(relayEndpoint);
        ArgumentNullException.ThrowIfNull(onResult);

        this.poster = poster;
        this.relayEndpoint = relayEndpoint;
        this.onResult = onResult;
    }

    /// <summary>
    /// Enqueues a now-playing snapshot for single-flight delivery, coalescing older waiting snapshots
    /// without allowing a non-stopped snapshot to overwrite a pending stopped snapshot.
    /// </summary>
    /// <param name="utf8Json">UTF-8 encoded JSON payload bytes.</param>
    /// <param name="isStopped">Whether this snapshot signals playback has stopped.</param>
    public void Submit(byte[] utf8Json, bool isStopped)
    {
        ArgumentNullException.ThrowIfNull(utf8Json);

        lock (gate)
        {
            if (pending is null || !pending.IsStopped || isStopped)
            {
                pending = new PendingSnapshot(utf8Json, isStopped);
            }

            if (activeWorker is null)
            {
                CancellationTokenSource cts = new();
                activeCts = cts;
                activeWorker = Task.Run(() => DrainLoopAsync(cts));
            }
        }
    }

    /// <summary>
    /// Waits until any in-flight and coalesced pending now-playing updates have finished sending.
    /// If <paramref name="cancellationToken"/> fires, cancels the in-flight send and waits briefly
    /// for the worker to unwind before rethrowing so callers can safely dispose shared transports.
    /// </summary>
    /// <param name="cancellationToken">Cancellation token limiting how long to wait.</param>
    /// <returns>A task that completes when the sink is idle.</returns>
    public async Task FlushAsync(CancellationToken cancellationToken)
    {
        while (true)
        {
            Task? worker;
            CancellationTokenSource? workerCts;
            lock (gate)
            {
                worker = activeWorker;
                workerCts = activeCts;
            }

            if (worker is null)
            {
                return;
            }

            try
            {
                await worker.WaitAsync(cancellationToken).ConfigureAwait(false);
            }
            catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
            {
                lock (gate)
                {
                    if (ReferenceEquals(activeWorker, worker))
                    {
                        pending = null;
                    }
                }

                if (workerCts is not null)
                {
                    try
                    {
                        await workerCts.CancelAsync().ConfigureAwait(false);
                    }
                    catch (ObjectDisposedException)
                    {
                        // Worker already completed and disposed its token source.
                    }
                }

                try
                {
                    await worker.WaitAsync(CancelDrainGrace, CancellationToken.None).ConfigureAwait(false);
                }
                catch (Exception ex) when (ex is TimeoutException or OperationCanceledException)
                {
                    // Best-effort wait for canceled worker to unwind before caller disposes resources.
                }

                throw;
            }
        }
    }

    private async Task DrainLoopAsync(CancellationTokenSource cts)
    {
        CancellationToken workerToken = cts.Token;
        bool completedNormally = false;
        try
        {
            while (true)
            {
                PendingSnapshot? next;
                lock (gate)
                {
                    if (workerToken.IsCancellationRequested)
                    {
                        pending = null;
                        activeWorker = null;
                        activeCts = null;
                        completedNormally = true;
                        return;
                    }

                    next = pending;
                    pending = null;
                    if (next is null)
                    {
                        activeWorker = null;
                        activeCts = null;
                        completedNormally = true;
                        return;
                    }
                }

                HttpPostResult result = await poster
                    .PostJsonAsync(relayEndpoint, next.Utf8Json, RequestTimeout, workerToken)
                    .ConfigureAwait(false);
                if (!workerToken.IsCancellationRequested)
                {
                    onResult(result);
                }
            }
        }
        catch (OperationCanceledException) when (workerToken.IsCancellationRequested)
        {
            // Aborted by FlushAsync cancellation; exit cleanly without invoking onResult.
        }
        finally
        {
            if (!completedNormally)
            {
                lock (gate)
                {
                    if (ReferenceEquals(activeCts, cts))
                    {
                        activeWorker = null;
                        activeCts = null;
                    }
                }
            }

            cts.Dispose();
        }
    }

    private sealed record PendingSnapshot(byte[] Utf8Json, bool IsStopped);
}
