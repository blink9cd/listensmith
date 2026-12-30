using System;
using System.IO;

namespace WindowsAdapter.Core;

/// <summary>
/// Rejects symbolic links and reparse points along configuration and token paths.
/// </summary>
internal static class PathSafety
{
    /// <summary>
    /// Throws <see cref="InvalidDataException"/> when <paramref name="path"/> or any relevant
    /// intermediate ancestor directory is a symbolic link or reparse point, stopping before
    /// <paramref name="stopUnder"/> when <paramref name="path"/> lies beneath it.
    /// </summary>
    /// <param name="path">Filesystem path to validate.</param>
    /// <param name="subject">Human-readable label used in error messages (e.g. <c>Configuration</c>).</param>
    /// <param name="stopUnder">Optional ancestor boundary that is not itself inspected.</param>
    internal static void ThrowIfLinkedPath(string path, string subject, string? stopUnder = null)
    {
        if (ContainsParentTraversal(path)
            || (!string.IsNullOrWhiteSpace(stopUnder) && ContainsParentTraversal(stopUnder)))
        {
            throw new InvalidDataException($"{subject} path must not contain parent-directory traversal segments.");
        }

        string fullPath = Path.GetFullPath(path);
        if (IsReparsePointOrLink(fullPath, isDirectory: false))
        {
            throw new InvalidDataException($"{subject} file must not be a symbolic link or reparse point.");
        }

        StringComparison pathComparison = OperatingSystem.IsWindows()
            ? StringComparison.OrdinalIgnoreCase
            : StringComparison.Ordinal;

        string? stopDir = ResolveStopDir(fullPath, stopUnder);

        string? current = Path.GetDirectoryName(fullPath);
        while (!string.IsNullOrEmpty(current))
        {
            string trimmed = Path.TrimEndingDirectorySeparator(current);
            if (stopDir is not null && string.Equals(trimmed, stopDir, pathComparison))
            {
                return;
            }

            if (IsRootOrSystemLinkBoundary(current, trimmed, pathComparison))
            {
                return;
            }

            if (IsReparsePointOrLink(current, isDirectory: true))
            {
                throw new InvalidDataException($"{subject} parent directory must not be a symbolic link or reparse point.");
            }

            string? next = Path.GetDirectoryName(current);
            if (string.Equals(next, current, pathComparison))
            {
                return;
            }

            current = next;
        }
    }

    /// <summary>
    /// Returns <see langword="true"/> when <paramref name="path"/> is a symbolic link or reparse point,
    /// including broken symbolic links whose target does not exist.
    /// </summary>
    /// <param name="path">Filesystem path to inspect.</param>
    /// <param name="isDirectory">Whether <paramref name="path"/> refers to a directory.</param>
    /// <returns><see langword="true"/> if <paramref name="path"/> is a link or reparse point; otherwise <see langword="false"/>.</returns>
    internal static bool IsReparsePointOrLink(string path, bool isDirectory)
    {
        FileSystemInfo info = isDirectory ? new DirectoryInfo(path) : new FileInfo(path);
        if (info.LinkTarget is not null)
        {
            return true;
        }

        try
        {
            return (File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0;
        }
        catch (Exception ex) when (ex is FileNotFoundException or DirectoryNotFoundException)
        {
            return false;
        }
    }

    /// <summary>
    /// Best-effort deletion of a temporary file so cleanup failures never mask an original exception.
    /// </summary>
    /// <param name="path">Temporary file path to remove if present.</param>
    internal static void TryDeleteFile(string path)
    {
        try
        {
            if (File.Exists(path))
            {
                File.Delete(path);
            }
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            // Best-effort temp cleanup must not mask the original failure.
        }
    }

    private static bool ContainsParentTraversal(string path)
    {
        foreach (string segment in path.Split(['/', '\\']))
        {
            if (string.Equals(segment, "..", StringComparison.Ordinal))
            {
                return true;
            }
        }

        return false;
    }

    private static string? ResolveStopDir(string fullPath, string? stopUnder)
    {
        if (string.IsNullOrWhiteSpace(stopUnder))
        {
            return null;
        }

        string fullStop = Path.TrimEndingDirectorySeparator(Path.GetFullPath(stopUnder));
        string relative = Path.GetRelativePath(fullStop, fullPath);
        if (string.Equals(relative, ".", StringComparison.Ordinal)
            || string.Equals(relative, "..", StringComparison.Ordinal)
            || relative.StartsWith(".." + Path.DirectorySeparatorChar, StringComparison.Ordinal)
            || relative.StartsWith(".." + Path.AltDirectorySeparatorChar, StringComparison.Ordinal)
            || Path.IsPathRooted(relative))
        {
            return null;
        }

        return fullStop;
    }

    private static bool IsRootOrSystemLinkBoundary(
        string current,
        string trimmed,
        StringComparison pathComparison)
    {
        if (string.IsNullOrEmpty(trimmed))
        {
            return true;
        }

        string? root = Path.GetPathRoot(current);
        if (root is not null && string.Equals(current, root, pathComparison))
        {
            return true;
        }

        return OperatingSystem.IsMacOS() && trimmed is "/var" or "/tmp" or "/etc";
    }
}
