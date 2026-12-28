namespace TrayKit.Shell;

/// <summary>
/// Result of running a helper or action command out of process via <see cref="CommandRunner"/>.
/// </summary>
/// <param name="ExitCode">The process exit code, or <see langword="null"/> when the process failed to start or timed out.</param>
/// <param name="TimedOut"><see langword="true"/> when the process exceeded its timeout and was terminated.</param>
/// <param name="StartError">Sanitized startup error text when the process could not be started, or <see langword="null"/>.</param>
/// <param name="ErrorTail">Sanitized last non-empty stderr line (or first non-empty stdout line) captured from the process, or <see langword="null"/>.</param>
internal sealed record CommandOutcome(int? ExitCode, bool TimedOut, string? StartError, string? ErrorTail)
{
    /// <summary>
    /// Gets a value indicating whether the process started, completed before the timeout, and exited with code 0.
    /// </summary>
    public bool Succeeded => !TimedOut && StartError is null && ExitCode == 0;
}
