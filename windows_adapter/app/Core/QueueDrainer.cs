using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Threading;
using System.Threading.Tasks;

namespace WindowsAdapter.Core;

/// <summary>
/// Summary of a single queue drain pass.
/// </summary>
/// <param name="SentCount">Number of queued payloads accepted with HTTP 200 and deleted.</param>
/// <param name="RefusedCount">Number of queued payloads refused with HTTP 400 or 413 and moved to <c>refused/</c>.</param>
/// <param name="BackoffTriggered">Whether a transient or authentication error halted the batch and scheduled backoff.</param>
/// <param name="LastOkAtUnix">Unix timestamp in seconds of the most recent HTTP 200 delivery in this pass, or <see langword="null"/>.</param>
/// <param name="LastError">Error message from the failure that triggered backoff, or <see langword="null"/>.</param>
internal sealed record DrainResult(
    int SentCount,
    int RefusedCount,
    bool BackoffTriggered,
    long? LastOkAtUnix,
    string? LastError);

/// <summary>
/// Drains queued scrobble payloads sequentially with refusal handling and escalating retry backoff.
/// </summary>
internal sealed class QueueDrainer
{
    private const int MaxQueueFileBytes = 64 * 1024;
    private const int HResultSharingViolation = unchecked((int)0x80070020);
    private const int HResultLockViolation = unchecked((int)0x80070021);
    private static readonly TimeSpan RequestTimeout = TimeSpan.FromSeconds(10.0);
    private static readonly int[] BackoffScheduleSeconds = [5, 15, 60, 300];

    private readonly QueueStore store;
    private readonly IHubPoster poster;
    private readonly Uri storeEndpoint;
    private readonly Func<DateTimeOffset> clock;
    private readonly string? homeDir;
    private int backoffStep;

    /// <summary>
    /// Initializes a new instance of the <see cref="QueueDrainer"/> class.
    /// </summary>
    /// <param name="store">Persistent queue store holding pending and refused files.</param>
    /// <param name="poster">HTTP client used to submit payloads to the Listensmith store.</param>
    /// <param name="storeEndpoint">Full endpoint URI for listen submissions.</param>
    /// <param name="clock">Clock delegate returning the current UTC time.</param>
    /// <param name="homeDir">Optional user home directory boundary for symlink checks.</param>
    public QueueDrainer(
        QueueStore store,
        IHubPoster poster,
        Uri storeEndpoint,
        Func<DateTimeOffset> clock,
        string? homeDir = null)
    {
        ArgumentNullException.ThrowIfNull(store);
        ArgumentNullException.ThrowIfNull(poster);
        ArgumentNullException.ThrowIfNull(storeEndpoint);
        ArgumentNullException.ThrowIfNull(clock);

        this.store = store;
        this.poster = poster;
        this.storeEndpoint = storeEndpoint;
        this.clock = clock;
        this.homeDir = homeDir;
    }

    /// <summary>
    /// Gets the earliest timestamp at which the next drain attempt is permitted, or <see langword="null"/> when not backing off.
    /// </summary>
    public DateTimeOffset? NextAllowedAttemptAt { get; private set; }

    /// <summary>
    /// Attempts to deliver pending queued payloads in chronological order until empty or a retryable failure occurs.
    /// </summary>
    /// <param name="cancellationToken">Cancellation token controlled by the caller.</param>
    /// <returns>A <see cref="DrainResult"/> summarizing deliveries, refusals, and backoff state.</returns>
    public async Task<DrainResult> DrainOnceAsync(CancellationToken cancellationToken)
    {
        if (NextAllowedAttemptAt.HasValue && clock() < NextAllowedAttemptAt.Value)
        {
            return new DrainResult(0, 0, false, null, null);
        }

        IReadOnlyList<string> pendingFiles;
        try
        {
            pendingFiles = store.ListPendingFiles();
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            ScheduleBackoff(clock());
            return new DrainResult(0, 0, true, null, ex.Message);
        }

        int sentCount = 0;
        int refusedCount = 0;
        bool backoffTriggered = false;
        long? lastOkAtUnix = null;
        string? lastError = null;

        foreach (string filePath in pendingFiles)
        {
            cancellationToken.ThrowIfCancellationRequested();

            PayloadReadResult readResult = await TryReadBoundedPayloadAsync(filePath, homeDir, cancellationToken)
                .ConfigureAwait(false);
            if (readResult.PermanentRefusalStatusCode.HasValue)
            {
                try
                {
                    store.MoveToRefused(
                        filePath,
                        readResult.PermanentRefusalStatusCode.Value,
                        readResult.Error!,
                        clock());
                    refusedCount++;
                    continue;
                }
                catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
                {
                    ScheduleBackoff(clock());
                    backoffTriggered = true;
                    lastError = ex.Message;
                    break;
                }
            }

            if (readResult.Payload is null)
            {
                ScheduleBackoff(clock());
                backoffTriggered = true;
                lastError = readResult.Error;
                break;
            }

            HttpPostResult response = await poster
                .PostJsonAsync(storeEndpoint, readResult.Payload, RequestTimeout, cancellationToken)
                .ConfigureAwait(false);

            DateTimeOffset completedAt = clock();
            if (response.StatusCode == 200)
            {
                try
                {
                    store.DeleteQueued(filePath);
                }
                catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
                {
                    ScheduleBackoff(completedAt);
                    backoffTriggered = true;
                    lastError = ex.Message;
                    break;
                }

                sentCount++;
                backoffStep = 0;
                NextAllowedAttemptAt = null;
                lastOkAtUnix = completedAt.ToUnixTimeSeconds();
                continue;
            }

            if (response.StatusCode is 400 or 413)
            {
                string reason = FormatRefusalReason(response, response.StatusCode.Value);
                try
                {
                    store.MoveToRefused(filePath, response.StatusCode.Value, reason, completedAt);
                }
                catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
                {
                    ScheduleBackoff(completedAt);
                    backoffTriggered = true;
                    lastError = ex.Message;
                    break;
                }

                refusedCount++;
                continue;
            }

            ScheduleBackoff(completedAt);
            backoffTriggered = true;
            lastError = FormatBackoffError(response);
            break;
        }

        return new DrainResult(sentCount, refusedCount, backoffTriggered, lastOkAtUnix, lastError);
    }

    private static async Task<PayloadReadResult> TryReadBoundedPayloadAsync(
        string filePath,
        string? homeDir,
        CancellationToken cancellationToken)
    {
        try
        {
            string fullPath = Path.GetFullPath(filePath);
            string? parentDir = Path.GetDirectoryName(fullPath);
            if (!string.IsNullOrEmpty(parentDir))
            {
                // Directory-level symlink checks remain a retryable environment error rather than per-file refusal.
                PathSafety.ThrowIfLinkedPath(parentDir, "Queue parent directory", homeDir);
            }

            if (PathSafety.IsReparsePointOrLink(fullPath, isDirectory: false))
            {
                return new PayloadReadResult(
                    Payload: null,
                    PermanentRefusalStatusCode: 400,
                    Error: "Queue file must not be a symbolic link or reparse point.");
            }

            using FileStream stream = new(
                fullPath,
                FileMode.Open,
                FileAccess.Read,
                FileShare.Read,
                bufferSize: 4096,
                useAsync: true);
            byte[] buffer = new byte[MaxQueueFileBytes + 1];
            int totalRead = 0;
            while (totalRead < buffer.Length)
            {
                int read = await stream
                    .ReadAsync(buffer.AsMemory(totalRead, buffer.Length - totalRead), cancellationToken)
                    .ConfigureAwait(false);
                if (read == 0)
                {
                    break;
                }

                totalRead += read;
            }

            if (totalRead > MaxQueueFileBytes)
            {
                return new PayloadReadResult(
                    Payload: null,
                    PermanentRefusalStatusCode: 413,
                    Error: $"Queue file exceeds the {MaxQueueFileBytes}-byte limit.");
            }

            byte[] result = new byte[totalRead];
            Buffer.BlockCopy(buffer, 0, result, 0, totalRead);
            return new PayloadReadResult(result, PermanentRefusalStatusCode: null, Error: null);
        }
        catch (InvalidDataException ex)
        {
            return new PayloadReadResult(Payload: null, PermanentRefusalStatusCode: null, Error: ex.Message);
        }
        catch (Exception ex) when (IsTransientReadException(ex))
        {
            return new PayloadReadResult(Payload: null, PermanentRefusalStatusCode: null, Error: ex.Message);
        }
        catch (IOException ex)
        {
            // Quarantine corrupt/unopenable queue entries when movable; if MoveToRefused also fails with I/O,
            // the caller falls back to retry backoff.
            return new PayloadReadResult(Payload: null, PermanentRefusalStatusCode: 400, Error: ex.Message);
        }
    }

    private static bool IsTransientReadException(Exception ex)
    {
        return ex is UnauthorizedAccessException
            || (ex is IOException && ex.HResult is HResultSharingViolation or HResultLockViolation);
    }

    private static string FormatRefusalReason(HttpPostResult response, int statusCode)
    {
        if (!string.IsNullOrWhiteSpace(response.BodyExcerpt))
        {
            return response.BodyExcerpt;
        }

        return response.Error ?? string.Create(CultureInfo.InvariantCulture, $"HTTP {statusCode}");
    }

    private static string FormatBackoffError(HttpPostResult response)
    {
        if (response.Error is not null)
        {
            return response.Error;
        }

        if (response.BodyExcerpt is not null)
        {
            return response.BodyExcerpt;
        }

        return response.StatusCode.HasValue
            ? string.Create(CultureInfo.InvariantCulture, $"HTTP {response.StatusCode.Value}")
            : "unknown error";
    }

    private void ScheduleBackoff(DateTimeOffset now)
    {
        int delaySeconds = BackoffScheduleSeconds[backoffStep];
        if (backoffStep < BackoffScheduleSeconds.Length - 1)
        {
            backoffStep++;
        }

        NextAllowedAttemptAt = now.AddSeconds(delaySeconds);
    }

    private readonly record struct PayloadReadResult(byte[]? Payload, int? PermanentRefusalStatusCode, string? Error);
}
