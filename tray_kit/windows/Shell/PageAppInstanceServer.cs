using System;
using System.IO;
using System.IO.Pipes;
using System.Security;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using TrayKit.Core;

namespace TrayKit.Shell;

/// <summary>
/// Enforces single-instance execution per <c>page-app.json</c> using a per-user named mutex and
/// relays focus handoff payloads over a current-user-only local named pipe.
/// </summary>
internal sealed class PageAppInstanceServer : IDisposable
{
    private const int ClientConnectTimeoutMs = 1500;
    private const int ClientReadTimeoutMs = 2000;
    private const int ErrorBackoffMs = 50;
    private const int MaxIncomingLineBytes = 4096;

    private static readonly UTF8Encoding Utf8NoBom = new UTF8Encoding(encoderShouldEmitUTF8Identifier: false);

    private readonly string pipeName;
    private readonly Mutex instanceMutex;
    private readonly CancellationTokenSource cts = new CancellationTokenSource();

    private bool disposed;
    private bool started;
    private Task? acceptTask;

    private PageAppInstanceServer(string pipeName, Mutex instanceMutex)
    {
        this.pipeName = pipeName;
        this.instanceMutex = instanceMutex;
    }

    /// <summary>
    /// Claims the per-app single-instance mutex or notifies the already-running primary instance
    /// over its local named pipe.
    /// </summary>
    /// <param name="settingsPath">Path to the application's <c>page-app.json</c>.</param>
    /// <param name="focusJobId">Optional validated job identifier to forward on handoff.</param>
    /// <returns>
    /// A <see cref="PageAppInstanceServer"/> when this process is the primary instance, or
    /// <see langword="null"/> after notifying an existing instance.
    /// </returns>
    public static PageAppInstanceServer? TryAcquireOrNotify(string settingsPath, string? focusJobId)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(settingsPath);

        string canonicalPath;
        try
        {
            canonicalPath = Path.GetFullPath(settingsPath);
        }
        catch (Exception ex) when (ex is ArgumentException or NotSupportedException or PathTooLongException or SecurityException)
        {
            canonicalPath = settingsPath;
        }

        string pipeName = PageAppSingleInstance.PipeNameFor(canonicalPath);
        string mutexName = "Local\\" + pipeName + ".Mutex";
        Mutex mutex = new Mutex(initiallyOwned: true, name: mutexName, out bool createdNew);
        if (!createdNew)
        {
            mutex.Dispose();
            NotifyExistingInstance(pipeName, focusJobId);
            return null;
        }

        return new PageAppInstanceServer(pipeName, mutex);
    }

    /// <summary>
    /// Starts the background named-pipe accept loop and invokes <paramref name="onFocus"/> for each
    /// valid focus payload received from secondary launches.
    /// </summary>
    /// <param name="onFocus">Callback receiving the optional validated job identifier.</param>
    public void StartListening(Action<string?> onFocus)
    {
        ArgumentNullException.ThrowIfNull(onFocus);
        ObjectDisposedException.ThrowIf(disposed, this);
        if (started)
        {
            return;
        }

        started = true;
        acceptTask = Task.Run(() => AcceptLoopAsync(onFocus, cts.Token), cts.Token);
    }

    /// <inheritdoc />
    public void Dispose()
    {
        if (disposed)
        {
            return;
        }

        disposed = true;
        try
        {
            cts.Cancel();
        }
        catch (ObjectDisposedException)
        {
            // Already canceled and disposed.
        }

        try
        {
            acceptTask?.Wait(TimeSpan.FromMilliseconds(250));
        }
        catch (Exception ex) when (ex is AggregateException or OperationCanceledException or ObjectDisposedException)
        {
            // Accept loop exited or timed out during shutdown.
        }

        cts.Dispose();

        try
        {
            instanceMutex.ReleaseMutex();
        }
        catch (ApplicationException)
        {
            // Dispose may be called from a thread other than the acquiring UI thread.
        }

        instanceMutex.Dispose();
    }

    private static void NotifyExistingInstance(string pipeName, string? focusJobId)
    {
        try
        {
            string payload = PageAppSingleInstance.SerializeFocus(focusJobId);
            using NamedPipeClientStream client = new NamedPipeClientStream(
                ".",
                pipeName,
                PipeDirection.Out,
                PipeOptions.CurrentUserOnly);
            client.Connect(ClientConnectTimeoutMs);
            byte[] bytes = Utf8NoBom.GetBytes(payload + "\n");
            client.Write(bytes, 0, bytes.Length);
            client.Flush();
        }
        catch (Exception ex) when (ex is IOException or TimeoutException or UnauthorizedAccessException or ObjectDisposedException or InvalidOperationException)
        {
            // Best-effort handoff to an already-running instance; exit cleanly even if it is shutting down.
        }
    }

    private static async Task<string?> ReadBoundedLineAsync(Stream stream, CancellationToken cancellationToken)
    {
        byte[] buffer = new byte[MaxIncomingLineBytes];
        int totalRead = 0;

        while (totalRead < buffer.Length)
        {
            int read = await stream.ReadAsync(
                buffer.AsMemory(totalRead, buffer.Length - totalRead),
                cancellationToken).ConfigureAwait(false);
            if (read == 0)
            {
                break;
            }

            int newlineIndex = Array.IndexOf(buffer, (byte)'\n', totalRead, read);
            if (newlineIndex >= 0)
            {
                int length = newlineIndex;
                if (length > 0 && buffer[length - 1] == (byte)'\r')
                {
                    length--;
                }

                return Encoding.UTF8.GetString(buffer, 0, length);
            }

            totalRead += read;
        }

        return totalRead > 0 && totalRead < buffer.Length
            ? Encoding.UTF8.GetString(buffer, 0, totalRead).TrimEnd('\r')
            : null;
    }

    private async Task AcceptLoopAsync(Action<string?> onFocus, CancellationToken cancellationToken)
    {
        while (!cancellationToken.IsCancellationRequested)
        {
            try
            {
                using NamedPipeServerStream server = new NamedPipeServerStream(
                    pipeName,
                    PipeDirection.In,
                    maxNumberOfServerInstances: 1,
                    PipeTransmissionMode.Byte,
                    PipeOptions.CurrentUserOnly | PipeOptions.Asynchronous);

                await server.WaitForConnectionAsync(cancellationToken).ConfigureAwait(false);

                using CancellationTokenSource readCts = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
                readCts.CancelAfter(ClientReadTimeoutMs);

                string? line = await ReadBoundedLineAsync(server, readCts.Token).ConfigureAwait(false);
                if (line is not null && PageAppSingleInstance.TryParseFocus(line, out string? jobId))
                {
                    onFocus(jobId);
                }
            }
            catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
            {
                break;
            }
            catch (OperationCanceledException)
            {
                // Per-client read timeout expired; continue accepting subsequent connections.
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ObjectDisposedException or InvalidOperationException)
            {
                if (cancellationToken.IsCancellationRequested || ex is ObjectDisposedException)
                {
                    break;
                }

                try
                {
                    await Task.Delay(ErrorBackoffMs, cancellationToken).ConfigureAwait(false);
                }
                catch (Exception delayEx) when (delayEx is OperationCanceledException or ObjectDisposedException)
                {
                    break;
                }
            }
        }
    }
}
