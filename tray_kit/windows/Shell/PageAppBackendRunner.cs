using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Security;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using TrayKit.Core;

namespace TrayKit.Shell;

/// <summary>
/// Executes backend <see cref="PageAppActionSpec"/> commands for a page app with single-flight
/// concurrency protection, bounded stdout/stderr capture, timeout enforcement, and cancellation.
/// </summary>
internal sealed class PageAppBackendRunner
{
    /// <summary>
    /// Maximum UTF-8 byte count captured from backend standard output (16 MiB).
    /// </summary>
    internal const int MaxReplyBytes = 16 * 1024 * 1024;

    private const int MaxErrorTailLength = 200;
    private const int ReadBufferBytes = 64 * 1024;
    private static readonly TimeSpan OutputDrainTimeout = TimeSpan.FromMilliseconds(250);
    private static readonly TimeSpan NormalOutputDrainTimeout = TimeSpan.FromSeconds(5);

    private readonly PageAppSettings settings;
    private readonly string requestsDirectory;
    private readonly object gate = new object();

    private bool busy;
    private bool currentCancelable;
    private Action? currentCancelAction;
    private bool closed;

    /// <summary>
    /// Initializes a new instance of the <see cref="PageAppBackendRunner"/> class and cleans up
    /// any stale request files left from prior runs.
    /// </summary>
    /// <param name="settings">Validated <c>page-app.json</c> settings for the application.</param>
    public PageAppBackendRunner(PageAppSettings settings)
    {
        ArgumentNullException.ThrowIfNull(settings);
        this.settings = settings;
        requestsDirectory = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "TrayKit",
            "PageApp",
            settings.Name,
            "requests");
        CleanStaleRequestFiles();
    }

    /// <summary>
    /// Outcome of attempting to cancel the currently running backend action.
    /// </summary>
    internal enum CancelResult
    {
        /// <summary>No backend action was running.</summary>
        NotRunning,

        /// <summary>The running backend action was signaled to cancel.</summary>
        Canceled,

        /// <summary>The running backend action is marked non-cancelable.</summary>
        NotCancelable,
    }

    /// <summary>
    /// Gets a value indicating whether a backend action is currently executing.
    /// </summary>
    public bool IsBusy
    {
        get
        {
            lock (gate)
            {
                return busy;
            }
        }
    }

    /// <summary>
    /// Requests cancellation of the currently running backend action if it is cancelable.
    /// </summary>
    /// <returns>A <see cref="CancelResult"/> describing whether cancellation was signaled.</returns>
    public CancelResult TryCancel()
    {
        Action? toCancel;
        lock (gate)
        {
            if (!busy)
            {
                return CancelResult.NotRunning;
            }

            if (!currentCancelable)
            {
                return CancelResult.NotCancelable;
            }

            toCancel = currentCancelAction;
        }

        toCancel?.Invoke();
        return CancelResult.Canceled;
    }

    /// <summary>
    /// Marks the runner closed and cancels any in-flight backend process.
    /// </summary>
    public void CloseAndCancelActive()
    {
        Action? toCancel;
        lock (gate)
        {
            if (closed)
            {
                return;
            }

            closed = true;
            toCancel = currentCancelAction;
        }

        toCancel?.Invoke();
    }

    /// <summary>
    /// Runs a backend action asynchronously and returns a shaped JSON reply envelope.
    /// </summary>
    /// <param name="id">Correlation identifier from the web view message.</param>
    /// <param name="spec">The action specification from <c>page-app.json</c>.</param>
    /// <param name="requestJson">Raw JSON object string to write to the temporary request file.</param>
    /// <returns>A shaped JSON reply envelope ready to send back to the web view.</returns>
    public async Task<string> RunAsync(string id, PageAppActionSpec spec, string requestJson)
    {
        ArgumentNullException.ThrowIfNull(id);
        ArgumentNullException.ThrowIfNull(spec);
        ArgumentNullException.ThrowIfNull(requestJson);

        using CancellationTokenSource cancelCts = new CancellationTokenSource();
        lock (gate)
        {
            if (closed)
            {
                return PageAppReplyShaper.Error(id, "canceled", "The window is closing.");
            }

            if (busy)
            {
                return PageAppReplyShaper.Error(id, "busy", "Another action is already running.");
            }

            busy = true;
            currentCancelable = spec.Cancelable;
            currentCancelAction = () => TrySignalCancel(cancelCts);
        }

        string? requestFile = null;
        try
        {
            requestFile = WriteRequestFile(requestJson);
            IReadOnlyList<string> argv = PageAppArgvBuilder.Build(spec, settings.Python, requestFile);
            return await ExecuteProcessAsync(id, spec, argv, cancelCts.Token).ConfigureAwait(false);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or SecurityException or Win32Exception or InvalidOperationException)
        {
            string detail = DisplayTextSanitizer.Sanitize(ex.Message, MaxErrorTailLength);
            return PageAppReplyShaper.Error(
                id,
                "backend",
                detail.Length > 0 ? detail : "Backend command could not be started.");
        }
        finally
        {
            TryDeleteFile(requestFile);
            lock (gate)
            {
                busy = false;
                currentCancelable = false;
                currentCancelAction = null;
            }
        }
    }

    private static async Task<(string Text, bool Truncated)> ReadBoundedStdoutAsync(Stream stream)
    {
        using MemoryStream collected = new MemoryStream();
        byte[] buffer = new byte[ReadBufferBytes];
        bool truncated = false;

        while (true)
        {
            int bytesRead = await stream.ReadAsync(buffer).ConfigureAwait(false);
            if (bytesRead == 0)
            {
                break;
            }

            if (truncated)
            {
                continue;
            }

            long remaining = MaxReplyBytes - collected.Length;
            if (bytesRead > remaining)
            {
                if (remaining > 0)
                {
                    await collected.WriteAsync(buffer.AsMemory(0, (int)remaining)).ConfigureAwait(false);
                }

                truncated = true;
            }
            else
            {
                await collected.WriteAsync(buffer.AsMemory(0, bytesRead)).ConfigureAwait(false);
            }
        }

        return (Encoding.UTF8.GetString(collected.GetBuffer(), 0, (int)collected.Length), truncated);
    }

    private static async Task<string?> ReadStderrTailAsync(StreamReader reader)
    {
        const int chunkSize = 1024;
        const int maxBufferedChars = 4096;
        char[] chunk = new char[chunkSize];
        StringBuilder currentLine = new StringBuilder();
        string? lastLine = null;

        int read;
        while ((read = await reader.ReadAsync(chunk, 0, chunk.Length).ConfigureAwait(false)) > 0)
        {
            for (int i = 0; i < read; i++)
            {
                char ch = chunk[i];
                if (ch is '\r' or '\n')
                {
                    if (currentLine.Length > 0)
                    {
                        string candidate = currentLine.ToString();
                        if (!string.IsNullOrWhiteSpace(candidate))
                        {
                            lastLine = candidate;
                        }

                        currentLine.Clear();
                    }

                    continue;
                }

                if (currentLine.Length < maxBufferedChars)
                {
                    currentLine.Append(ch);
                }
            }
        }

        if (currentLine.Length > 0)
        {
            string trailing = currentLine.ToString();
            if (!string.IsNullOrWhiteSpace(trailing))
            {
                lastLine = trailing;
            }
        }

        if (string.IsNullOrWhiteSpace(lastLine))
        {
            return null;
        }

        string sanitized = DisplayTextSanitizer.Sanitize(lastLine, MaxErrorTailLength);
        return sanitized.Length > 0 ? sanitized : null;
    }

    private static void TrySignalCancel(CancellationTokenSource? cts)
    {
        if (cts is null)
        {
            return;
        }

        try
        {
            cts.Cancel();
        }
        catch (ObjectDisposedException)
        {
            // Action finished before cancellation was dispatched.
        }
    }

    private static void TryKillTree(Process process)
    {
        try
        {
            if (!process.HasExited)
            {
                process.Kill(entireProcessTree: true);
            }
        }
        catch (InvalidOperationException)
        {
            // Process exited between the check and Kill.
        }
        catch (Win32Exception)
        {
            // Process handle was already released by the OS.
        }
        catch (AggregateException)
        {
            // One or more descendant processes exited before Kill completed.
        }
    }

    private static void TryDeleteFile(string? path)
    {
        if (string.IsNullOrEmpty(path))
        {
            return;
        }

        try
        {
            File.Delete(path);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or SecurityException)
        {
            // Best-effort cleanup; stale files are also swept on next startup.
        }
    }

    private async Task<string> ExecuteProcessAsync(
        string id,
        PageAppActionSpec spec,
        IReadOnlyList<string> argv,
        CancellationToken cancelToken)
    {
        if (argv.Count == 0)
        {
            return PageAppReplyShaper.Error(id, "backend", "Action command is empty.");
        }

        string? executableDirectory = Path.GetDirectoryName(settings.Python);
        string safeWorkingDirectory = !string.IsNullOrEmpty(executableDirectory) && Directory.Exists(executableDirectory)
            ? executableDirectory
            : Environment.SystemDirectory;

        ProcessStartInfo startInfo = new ProcessStartInfo
        {
            FileName = argv[0],
            WorkingDirectory = safeWorkingDirectory,
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8,
        };

        for (int i = 1; i < argv.Count; i++)
        {
            startInfo.ArgumentList.Add(argv[i]);
        }

        using Process process = new Process { StartInfo = startInfo };
        if (!process.Start())
        {
            return PageAppReplyShaper.Error(id, "backend", "Backend command could not be started.");
        }

        Task<(string Text, bool Truncated)> stdoutTask = ReadBoundedStdoutAsync(process.StandardOutput.BaseStream);
        Task<string?> stderrTask = ReadStderrTailAsync(process.StandardError);

        using CancellationTokenSource timeoutCts = new CancellationTokenSource(TimeSpan.FromSeconds(spec.TimeoutSeconds));
        using CancellationTokenSource linkedCts = CancellationTokenSource.CreateLinkedTokenSource(cancelToken, timeoutCts.Token);

        bool timedOut = false;
        bool canceled = false;
        try
        {
            await process.WaitForExitAsync(linkedCts.Token).ConfigureAwait(false);
        }
        catch (OperationCanceledException)
        {
            canceled = cancelToken.IsCancellationRequested;
            timedOut = !canceled && timeoutCts.IsCancellationRequested;
            TryKillTree(process);
        }

        string stdoutText = string.Empty;
        bool stdoutTruncated = false;
        string? stderrTail = null;
        TimeSpan drainTimeout = !timedOut && !canceled ? NormalOutputDrainTimeout : OutputDrainTimeout;
        try
        {
            await Task.WhenAll(stdoutTask, stderrTask).WaitAsync(drainTimeout, CancellationToken.None).ConfigureAwait(false);
        }
        catch (TimeoutException)
        {
            // A descendant process kept an inherited pipe open; harvest whichever stream completed.
        }
        catch (IOException)
        {
            // Pipe closed abruptly while killing the process tree.
        }

        if (stdoutTask.IsCompletedSuccessfully)
        {
            (stdoutText, stdoutTruncated) = await stdoutTask.ConfigureAwait(false);
        }

        if (stderrTask.IsCompletedSuccessfully)
        {
            stderrTail = await stderrTask.ConfigureAwait(false);
        }

        int? exitCode = !timedOut && !canceled && process.HasExited ? process.ExitCode : null;
        return PageAppReplyShaper.ShapeBackendReply(
            id,
            stdoutText,
            stdoutTruncated,
            stderrTail,
            exitCode,
            timedOut,
            canceled,
            MaxReplyBytes);
    }

    private string WriteRequestFile(string requestJson)
    {
        if (NativeFileOpener.HasReparsePointInPath(requestsDirectory))
        {
            throw new IOException("Request directory path contains a reparse point.");
        }

        Directory.CreateDirectory(requestsDirectory);
        string filePath = Path.Combine(requestsDirectory, Guid.NewGuid().ToString("N") + ".json");
        try
        {
            using FileStream stream = new FileStream(filePath, FileMode.CreateNew, FileAccess.Write, FileShare.None);
            byte[] bytes = Encoding.UTF8.GetBytes(requestJson);
            stream.Write(bytes, 0, bytes.Length);
        }
        catch
        {
            TryDeleteFile(filePath);
            throw;
        }

        return filePath;
    }

    private void CleanStaleRequestFiles()
    {
        try
        {
            if (NativeFileOpener.HasReparsePointInPath(requestsDirectory) || !Directory.Exists(requestsDirectory))
            {
                return;
            }

            foreach (string file in Directory.EnumerateFiles(requestsDirectory, "*.json"))
            {
                TryDeleteFile(file);
            }
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or SecurityException)
        {
            // Startup cleanup is best-effort.
        }
    }
}
