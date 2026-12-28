using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using TrayKit.Core;

namespace TrayKit.Shell;

/// <summary>
/// Runs a tool's tray helper or action command out of process with a per-call timeout and no console window.
/// </summary>
internal static class CommandRunner
{
    private const int MaxErrorTailLength = 200;
    private static readonly TimeSpan OutputDrainTimeout = TimeSpan.FromMilliseconds(250);

    /// <summary>
    /// Runs <paramref name="executable"/> with <paramref name="arguments"/> and waits up to
    /// <paramref name="timeout"/> for exit code 0.
    /// </summary>
    /// <param name="executable">Absolute path to the executable (for example, the tool's Python interpreter).</param>
    /// <param name="arguments">Ordered command arguments passed without shell expansion.</param>
    /// <param name="timeout">Per-call wall-clock timeout before terminating the process tree.</param>
    /// <returns><see langword="true"/> when the process exited with code 0 within <paramref name="timeout"/>.</returns>
    public static async Task<bool> RunAsync(
        string executable,
        IReadOnlyList<string> arguments,
        TimeSpan timeout)
    {
        CommandOutcome outcome = await RunDetailedAsync(executable, arguments, timeout).ConfigureAwait(false);
        return outcome.Succeeded;
    }

    /// <summary>
    /// Runs <paramref name="executable"/> with <paramref name="arguments"/> and captures a bounded
    /// output tail without blocking on full stdout/stderr pipe buffers.
    /// </summary>
    /// <param name="executable">Absolute path to the executable.</param>
    /// <param name="arguments">Ordered command arguments passed without shell expansion.</param>
    /// <param name="timeout">Per-call wall-clock timeout before terminating the process tree.</param>
    /// <returns>A <see cref="CommandOutcome"/> describing exit status, timeout, or error details.</returns>
    internal static async Task<CommandOutcome> RunDetailedAsync(
        string executable,
        IReadOnlyList<string> arguments,
        TimeSpan timeout)
    {
        ArgumentNullException.ThrowIfNull(executable);
        ArgumentNullException.ThrowIfNull(arguments);

        string? executableDirectory = Path.GetDirectoryName(executable);
        string safeWorkingDirectory = !string.IsNullOrEmpty(executableDirectory) && Directory.Exists(executableDirectory)
            ? executableDirectory
            : Environment.SystemDirectory;

        ProcessStartInfo startInfo = new ProcessStartInfo
        {
            FileName = executable,
            WorkingDirectory = safeWorkingDirectory,
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8,
        };

        foreach (string argument in arguments)
        {
            startInfo.ArgumentList.Add(argument);
        }

        using Process process = new Process { StartInfo = startInfo };
        OutputTailCollector collector = new OutputTailCollector();
        process.OutputDataReceived += collector.OnOutputDataReceived;
        process.ErrorDataReceived += collector.OnErrorDataReceived;

        try
        {
            if (!process.Start())
            {
                return new CommandOutcome(null, false, "Command could not be started.", null);
            }
        }
        catch (Win32Exception ex)
        {
            return new CommandOutcome(null, false, SanitizeOrNull(ex.Message) ?? "Command could not be started.", null);
        }
        catch (InvalidOperationException ex)
        {
            return new CommandOutcome(null, false, SanitizeOrNull(ex.Message) ?? "Command could not be started.", null);
        }

        process.BeginOutputReadLine();
        process.BeginErrorReadLine();

        using CancellationTokenSource cts = new CancellationTokenSource(timeout);
        try
        {
            await process.WaitForExitAsync(cts.Token).ConfigureAwait(false);
        }
        catch (OperationCanceledException)
        {
            TryKillTree(process);
            return new CommandOutcome(null, true, null, null);
        }

        await collector.WaitForDrainAsync(OutputDrainTimeout).ConfigureAwait(false);
        return new CommandOutcome(process.ExitCode, false, null, SanitizeOrNull(collector.GetTail()));
    }

    private static string? SanitizeOrNull(string? text)
    {
        if (string.IsNullOrWhiteSpace(text))
        {
            return null;
        }

        string sanitized = DisplayTextSanitizer.Sanitize(text, MaxErrorTailLength);
        return sanitized.Length > 0 ? sanitized : null;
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

    private sealed class OutputTailCollector
    {
        private readonly object gate = new object();
        private readonly TaskCompletionSource<bool> stdoutDone =
            new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);

        private readonly TaskCompletionSource<bool> stderrDone =
            new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);

        private string? lastStderrLine;
        private string? firstStdoutLine;

        public void OnOutputDataReceived(object sender, DataReceivedEventArgs e)
        {
            if (e.Data is null)
            {
                stdoutDone.TrySetResult(true);
                return;
            }

            if (!string.IsNullOrWhiteSpace(e.Data))
            {
                lock (gate)
                {
                    firstStdoutLine ??= e.Data;
                }
            }
        }

        public void OnErrorDataReceived(object sender, DataReceivedEventArgs e)
        {
            if (e.Data is null)
            {
                stderrDone.TrySetResult(true);
                return;
            }

            if (!string.IsNullOrWhiteSpace(e.Data))
            {
                lock (gate)
                {
                    lastStderrLine = e.Data;
                }
            }
        }

        public async Task WaitForDrainAsync(TimeSpan timeout)
        {
            try
            {
                await Task.WhenAll(stdoutDone.Task, stderrDone.Task).WaitAsync(timeout).ConfigureAwait(false);
            }
            catch (TimeoutException)
            {
                // A descendant process may have kept an inherited pipe handle open; proceed with captured lines.
            }
        }

        public string? GetTail()
        {
            lock (gate)
            {
                return lastStderrLine ?? firstStdoutLine;
            }
        }
    }
}
