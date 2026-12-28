using System;
using System.IO;

namespace TrayKit.Core;

/// <summary>
/// Resolves home-relative secret target paths and formats secret file contents safely.
/// </summary>
public static class PageAppSecretPath
{
    private const string HomePrefix = "~/";

    /// <summary>
    /// Resolves a validated <c>~/...</c> secret <paramref name="target"/> beneath <paramref name="homeDirectory"/>.
    /// </summary>
    /// <param name="homeDirectory">Non-empty rooted path to the user's home directory.</param>
    /// <param name="target">Home-relative target path starting with <c>~/</c> and clean <c>/</c>-separated segments.</param>
    /// <returns>A <see cref="Result{T}"/> containing the resolved filesystem path or a failure reason.</returns>
    public static Result<string> Resolve(string homeDirectory, string target)
    {
        if (string.IsNullOrWhiteSpace(homeDirectory)
            || DisplayTextSanitizer.ContainsUnsafeControl(homeDirectory)
            || !Path.IsPathRooted(homeDirectory))
        {
            return Fail("Home directory must be a non-empty rooted path.");
        }

        if (!TryParseTargetSegments(target, out string[] segments))
        {
            return Fail("Secret target must start with '~/' and contain only clean relative segments.");
        }

        string[] combined = new string[segments.Length + 1];
        combined[0] = homeDirectory;
        Array.Copy(segments, 0, combined, 1, segments.Length);
        return new Result<string>(Path.Combine(combined), null);
    }

    /// <summary>
    /// Formats a secret value for persistence, either as <c>ENV_KEY=value\n</c> or raw <c>value\n</c>.
    /// </summary>
    /// <param name="envKey">Optional environment variable key; when <see langword="null"/>, writes only the raw value.</param>
    /// <param name="secretValue">Non-empty secret value free of newlines and unsafe control characters.</param>
    /// <returns>The formatted secret file content ending with a single <c>\n</c>.</returns>
    /// <exception cref="ArgumentException">Thrown when <paramref name="secretValue"/> is null, empty, or contains control characters.</exception>
    public static string FormatSecretContent(string? envKey, string secretValue)
    {
        if (string.IsNullOrEmpty(secretValue) || DisplayTextSanitizer.ContainsUnsafeControl(secretValue))
        {
            throw new ArgumentException("Secret value must be non-empty and free of control characters.", nameof(secretValue));
        }

        return envKey is not null
            ? $"{envKey}={secretValue}\n"
            : $"{secretValue}\n";
    }

    /// <summary>
    /// Validates a <c>~/...</c> secret target and splits its relative segments.
    /// </summary>
    /// <param name="target">Candidate target string.</param>
    /// <param name="segments">Receives the validated relative path segments on success.</param>
    /// <returns><see langword="true"/> when <paramref name="target"/> is valid; otherwise <see langword="false"/>.</returns>
    internal static bool TryParseTargetSegments(string target, out string[] segments)
    {
        segments = [];
        if (string.IsNullOrEmpty(target)
            || !target.StartsWith(HomePrefix, StringComparison.Ordinal)
            || target.Contains('\\', StringComparison.Ordinal)
            || target.Contains(':', StringComparison.Ordinal)
            || DisplayTextSanitizer.ContainsUnsafeControl(target))
        {
            return false;
        }

        string[] parts = target[HomePrefix.Length..].Split('/');
        foreach (string part in parts)
        {
            if (part.Length == 0
                || string.Equals(part, ".", StringComparison.Ordinal)
                || string.Equals(part, "..", StringComparison.Ordinal))
            {
                return false;
            }
        }

        segments = parts;
        return true;
    }

    private static Result<string> Fail(string reason) => new Result<string>(null, reason);
}
