using System;
using System.Collections.Generic;

namespace TrayKit.Core;

/// <summary>
/// Validates and deduplicates OS file/folder paths received from drag-and-drop payloads.
/// </summary>
public static class PageAppDropPaths
{
    /// <summary>
    /// Maximum number of dropped items accepted in a single drag-and-drop event.
    /// </summary>
    public const int MaxDroppedPaths = 500;

    /// <summary>
    /// Validates <paramref name="rawPaths"/> as bounded, safe, Windows drive-letter local paths
    /// without traversal segments, deduplicating case-insensitively while preserving first-seen order.
    /// </summary>
    /// <param name="rawPaths">Candidate paths extracted from a drag-and-drop event.</param>
    /// <param name="validPaths">Receives the validated, deduplicated paths on success; empty on failure.</param>
    /// <param name="error">Receives a human-readable rejection reason on failure; <see langword="null"/> on success.</param>
    /// <returns><see langword="true"/> when all paths are valid and within bounds; otherwise <see langword="false"/>.</returns>
    public static bool TryValidate(
        IEnumerable<string> rawPaths,
        out IReadOnlyList<string> validPaths,
        out string? error)
    {
        ArgumentNullException.ThrowIfNull(rawPaths);

        List<string> accepted = new List<string>();
        HashSet<string> seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        int rawCount = 0;

        foreach (string rawPath in rawPaths)
        {
            rawCount++;
            if (rawCount > MaxDroppedPaths)
            {
                validPaths = [];
                error = "Too many dropped items (maximum 500).";
                return false;
            }

            if (!IsValidWindowsDrivePath(rawPath))
            {
                validPaths = [];
                error = "Dropped paths must be local drive paths without traversal or control characters.";
                return false;
            }

            if (seen.Add(rawPath))
            {
                accepted.Add(rawPath);
            }
        }

        if (accepted.Count == 0)
        {
            validPaths = [];
            error = "At least one local file or folder path is required.";
            return false;
        }

        validPaths = accepted;
        error = null;
        return true;
    }

    private static bool IsValidWindowsDrivePath(string? path)
    {
        if (string.IsNullOrWhiteSpace(path)
            || DisplayTextSanitizer.ContainsUnsafeControl(path)
            || path.Length < 3
            || !char.IsAsciiLetter(path[0])
            || path[1] != ':'
            || (path[2] != '\\' && path[2] != '/'))
        {
            return false;
        }

        string[] segments = path[3..].Replace('\\', '/').Split('/', StringSplitOptions.RemoveEmptyEntries);
        foreach (string segment in segments)
        {
            if (string.Equals(segment, "..", StringComparison.Ordinal))
            {
                return false;
            }
        }

        return true;
    }
}
