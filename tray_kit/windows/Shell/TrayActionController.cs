using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Threading.Tasks;
using TrayKit.Core;

namespace TrayKit.Shell;

/// <summary>
/// Executes declarative <see cref="TrayAction"/> items with per-action single-flight tracking
/// and per-action error notes for display in the tray menu.
/// </summary>
internal sealed class TrayActionController
{
    private const int ExitSkipped = 3;
    private const int MaxErrorLength = 200;
    private static readonly TimeSpan LoginToggleTimeout = TimeSpan.FromSeconds(30);

    private readonly HashSet<int> inFlight = [];
    private readonly Dictionary<int, string> errors = [];

    /// <summary>
    /// Runs the tool's login-job toggle helper (<c>--mode enable|disable</c>) with a 30-second timeout.
    /// </summary>
    /// <param name="pythonExe">Absolute path to the tool's Python interpreter.</param>
    /// <param name="command">Absolute path to the tool's tray helper script.</param>
    /// <param name="turnOn"><see langword="true"/> to enable start at login; <see langword="false"/> to disable.</param>
    /// <returns><see langword="true"/> when the helper exited with code 0.</returns>
    public static async Task<bool> RunLoginToggleAsync(string pythonExe, string command, bool turnOn)
    {
        try
        {
            return await CommandRunner.RunAsync(
                pythonExe,
                [command, "--mode", turnOn ? "enable" : "disable"],
                LoginToggleTimeout).ConfigureAwait(true);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or InvalidOperationException or Win32Exception or AggregateException)
        {
            // Stopping a timed-out command's process tree reports its failures as an AggregateException.
            return false;
        }
    }

    /// <summary>
    /// Returns <see langword="true"/> when the action at <paramref name="index"/> is currently running.
    /// </summary>
    /// <param name="index">Zero-based index of the action in <see cref="TraySettings.Actions"/>.</param>
    /// <returns><see langword="true"/> if running; otherwise <see langword="false"/>.</returns>
    public bool IsRunning(int index) => inFlight.Contains(index);

    /// <summary>
    /// Gets the last error note recorded for the action at <paramref name="index"/>, or <see langword="null"/>.
    /// </summary>
    /// <param name="index">Zero-based index of the action in <see cref="TraySettings.Actions"/>.</param>
    /// <returns>The sanitized error note, or <see langword="null"/> when none is recorded.</returns>
    public string? GetError(int index) => errors.TryGetValue(index, out string? error) ? error : null;

    /// <summary>
    /// Clears all recorded action error notes.
    /// </summary>
    public void ClearErrors() => errors.Clear();

    /// <summary>
    /// Runs a <see cref="TrayActionKind.Command"/> action asynchronously with single-flight protection.
    /// </summary>
    /// <param name="index">Zero-based index of the action.</param>
    /// <param name="pythonExe">Absolute path to the tool's Python interpreter.</param>
    /// <param name="action">The command action to execute.</param>
    /// <param name="onStateChanged">Callback invoked when the running/error state changes before completion.</param>
    /// <param name="onCompleted">Callback invoked when execution finishes so the tray can refresh.</param>
    /// <returns>A task representing the asynchronous command execution.</returns>
    public async Task RunCommandAsync(
        int index,
        string pythonExe,
        TrayAction action,
        Action onStateChanged,
        Action onCompleted)
    {
        ArgumentNullException.ThrowIfNull(pythonExe);
        ArgumentNullException.ThrowIfNull(action);
        ArgumentNullException.ThrowIfNull(onStateChanged);
        ArgumentNullException.ThrowIfNull(onCompleted);

        if (!inFlight.Add(index))
        {
            return;
        }

        errors.Remove(index);
        onStateChanged();

        List<string> arguments = new List<string>(action.Args.Count + 1) { action.Target };
        foreach (string arg in action.Args)
        {
            arguments.Add(arg);
        }

        CommandOutcome outcome;
        try
        {
            outcome = await CommandRunner.RunDetailedAsync(
                pythonExe,
                arguments,
                TimeSpan.FromSeconds(action.TimeoutSeconds)).ConfigureAwait(true);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or InvalidOperationException or Win32Exception or AggregateException)
        {
            outcome = new CommandOutcome(null, false, DisplayTextSanitizer.Sanitize(ex.Message, MaxErrorLength), null);
        }
        finally
        {
            inFlight.Remove(index);
        }

        RecordCommandOutcome(index, outcome);
        onCompleted();
    }

    /// <summary>
    /// Validates and opens a passive local file configured by a <see cref="TrayActionKind.Open"/> action.
    /// </summary>
    /// <param name="index">Zero-based index of the action.</param>
    /// <param name="action">The open action describing the target file.</param>
    /// <param name="onStateChanged">Callback invoked when the error state changes.</param>
    public void OpenFile(int index, TrayAction action, Action onStateChanged)
    {
        ArgumentNullException.ThrowIfNull(action);
        ArgumentNullException.ThrowIfNull(onStateChanged);

        if (!IsAllowedOpenTarget(action.Target))
        {
            errors[index] = "File type cannot be opened.";
            onStateChanged();
            return;
        }

        if (NativeFileOpener.HasReparsePointInPath(action.Target)
            || !NativeFileOpener.IsRegularLocalFile(action.Target))
        {
            errors[index] = "File not found.";
            onStateChanged();
            return;
        }

        // Note: Win32 ShellExecuteEx accepts only a file path, not an open handle, so a
        // narrow path-swap TOCTOU window remains between the reparse/regular check above
        // and Process.Start below.
        bool hadError = errors.Remove(index);
        try
        {
            ProcessStartInfo startInfo = new ProcessStartInfo(action.Target)
            {
                UseShellExecute = true,
            };
            using Process? started = Process.Start(startInfo);
            if (hadError)
            {
                onStateChanged();
            }
        }
        catch (Win32Exception)
        {
            errors[index] = "Could not open file.";
            onStateChanged();
        }
        catch (InvalidOperationException)
        {
            errors[index] = "Could not open file.";
            onStateChanged();
        }
    }

    /// <summary>
    /// Validates and opens an allowlisted external URL configured by a <see cref="TrayActionKind.OpenUrl"/> action.
    /// </summary>
    /// <param name="index">Zero-based index of the action.</param>
    /// <param name="action">The open-URL action describing the target URL.</param>
    /// <param name="onStateChanged">Callback invoked when the error state changes.</param>
    public void OpenUrl(int index, TrayAction action, Action onStateChanged)
    {
        ArgumentNullException.ThrowIfNull(action);
        ArgumentNullException.ThrowIfNull(onStateChanged);

        if (!UrlGuard.IsAllowedExternalUrl(action.Target))
        {
            errors[index] = "URL cannot be opened.";
            onStateChanged();
            return;
        }

        bool hadError = errors.Remove(index);
        try
        {
            ProcessStartInfo startInfo = new ProcessStartInfo(action.Target)
            {
                UseShellExecute = true,
            };
            using Process? started = Process.Start(startInfo);
            if (hadError)
            {
                onStateChanged();
            }
        }
        catch (Win32Exception)
        {
            errors[index] = "Could not open URL.";
            onStateChanged();
        }
        catch (InvalidOperationException)
        {
            errors[index] = "Could not open URL.";
            onStateChanged();
        }
    }

    private static bool IsAllowedOpenTarget(string path)
    {
        if (string.IsNullOrWhiteSpace(path)
            || path.StartsWith("\\\\", StringComparison.Ordinal)
            || path.StartsWith("//", StringComparison.Ordinal))
        {
            return false;
        }

        if (PageLinkDecision.IsLocalHtmlFile(path))
        {
            return true;
        }

        if (!Uri.TryCreate(path, UriKind.Absolute, out Uri? uri) || !uri.IsFile || uri.IsUnc)
        {
            return false;
        }

        return PageLinkDecision.Decide(uri, uri, string.Empty) == LinkAction.OpenExternal;
    }

    private void RecordCommandOutcome(int index, CommandOutcome outcome)
    {
        if (outcome.Succeeded)
        {
            errors.Remove(index);
            return;
        }

        if (outcome.TimedOut)
        {
            errors[index] = "Timed out.";
            return;
        }

        if (outcome.ExitCode == ExitSkipped)
        {
            errors[index] = "Already running.";
            return;
        }

        if (!string.IsNullOrWhiteSpace(outcome.StartError))
        {
            errors[index] = DisplayTextSanitizer.Sanitize(outcome.StartError, MaxErrorLength);
            return;
        }

        string detail = outcome.ErrorTail
            ?? string.Format(CultureInfo.InvariantCulture, "Failed (exit {0}).", outcome.ExitCode);
        errors[index] = DisplayTextSanitizer.Sanitize(detail, MaxErrorLength);
    }
}
