using System;
using System.Collections.Frozen;
using System.Collections.Generic;
using System.IO;

namespace TrayKit.Core;

/// <summary>
/// Pure link-routing rules for the in-app HTML viewer, mirroring <c>MenubarKitCore.PageLinkDecision</c>.
/// </summary>
public static class PageLinkDecision
{
    private static readonly FrozenSet<string> HtmlExtensions = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
    {
        ".html",
        ".htm",
    }.ToFrozenSet(StringComparer.OrdinalIgnoreCase);

    private static readonly FrozenSet<string> PassiveExternalExtensions = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
    {
        ".txt",
        ".log",
        ".md",
        ".markdown",
        ".json",
        ".csv",
        ".tsv",
        ".pdf",
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".svg",
        ".xml",
        ".yaml",
        ".yml",
    }.ToFrozenSet(StringComparer.OrdinalIgnoreCase);

    /// <summary>
    /// Decides how the in-app web view should handle navigating from <paramref name="current"/> to
    /// <paramref name="target"/> when read access is rooted at <paramref name="readAccessRoot"/>.
    /// </summary>
    /// <param name="target">The destination URI requested by the page.</param>
    /// <param name="current">The URI currently displayed in the viewer.</param>
    /// <param name="readAccessRoot">The directory path currently granted read access.</param>
    /// <returns>The <see cref="LinkAction"/> to perform.</returns>
    public static LinkAction Decide(Uri target, Uri current, string readAccessRoot)
    {
        ArgumentNullException.ThrowIfNull(target);
        ArgumentNullException.ThrowIfNull(current);
        ArgumentNullException.ThrowIfNull(readAccessRoot);

        if (!target.IsAbsoluteUri || !current.IsAbsoluteUri)
        {
            return LinkAction.Cancel;
        }

        if (string.Equals(target.Scheme, Uri.UriSchemeHttp, StringComparison.OrdinalIgnoreCase)
            || string.Equals(target.Scheme, Uri.UriSchemeHttps, StringComparison.OrdinalIgnoreCase))
        {
            return LinkAction.OpenExternal;
        }

        if (!IsLocalFileUri(target))
        {
            return LinkAction.Cancel;
        }

        string targetPath = CanonicalizeFilePath(Uri.UnescapeDataString(target.AbsolutePath));
        string extension = Path.GetExtension(targetPath);
        if (!HtmlExtensions.Contains(extension))
        {
            return PassiveExternalExtensions.Contains(extension)
                ? LinkAction.OpenExternal
                : LinkAction.Cancel;
        }

        if (IsLocalFileUri(current))
        {
            string currentPath = CanonicalizeFilePath(Uri.UnescapeDataString(current.AbsolutePath));
            if (string.Equals(targetPath, currentPath, StringComparison.OrdinalIgnoreCase)
                && !string.IsNullOrEmpty(target.Fragment))
            {
                return LinkAction.InPlace;
            }
        }

        if (string.IsNullOrWhiteSpace(readAccessRoot))
        {
            return LinkAction.Cancel;
        }

        string rootPrefix = CanonicalizeRootPrefix(readAccessRoot);
        if (targetPath.StartsWith(rootPrefix, StringComparison.OrdinalIgnoreCase))
        {
            return LinkAction.InPlace;
        }

        return LinkAction.ReloadWithAccess;
    }

    /// <summary>
    /// Returns <see langword="true"/> when <paramref name="target"/> is a local <c>file://</c> URI
    /// whose canonicalized path falls under at least one directory in <paramref name="allowedRoots"/>.
    /// </summary>
    /// <param name="target">The destination URI to check.</param>
    /// <param name="allowedRoots">Configured page root directories.</param>
    /// <returns><see langword="true"/> when <paramref name="target"/> is inside an allowed root.</returns>
    public static bool IsUnderAnyRoot(Uri target, IReadOnlyList<string> allowedRoots)
    {
        ArgumentNullException.ThrowIfNull(target);
        ArgumentNullException.ThrowIfNull(allowedRoots);

        if (!IsLocalFileUri(target))
        {
            return false;
        }

        string targetPath = CanonicalizeFilePath(Uri.UnescapeDataString(target.AbsolutePath));
        foreach (string root in allowedRoots)
        {
            if (string.IsNullOrWhiteSpace(root))
            {
                continue;
            }

            string prefix = CanonicalizeRootPrefix(root);
            if (targetPath.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
            {
                return true;
            }
        }

        return false;
    }

    /// <summary>
    /// Returns <see langword="true"/> when <paramref name="path"/> is a non-empty local (non-UNC)
    /// path with an <c>.html</c> or <c>.htm</c> extension.
    /// </summary>
    /// <param name="path">The filesystem path to inspect.</param>
    /// <returns><see langword="true"/> when <paramref name="path"/> is a local HTML file path.</returns>
    public static bool IsLocalHtmlFile(string path)
    {
        ArgumentNullException.ThrowIfNull(path);

        if (string.IsNullOrWhiteSpace(path)
            || path.StartsWith("\\\\", StringComparison.Ordinal)
            || path.StartsWith("//", StringComparison.Ordinal))
        {
            return false;
        }

        string extension = Path.GetExtension(path);
        return HtmlExtensions.Contains(extension);
    }

    private static bool IsLocalFileUri(Uri uri)
    {
        return uri.IsAbsoluteUri
            && uri.IsFile
            && !uri.IsUnc
            && string.IsNullOrEmpty(uri.Host);
    }

    private static string CanonicalizeFilePath(string path)
    {
        // Resolve '.' and '..' lexically after unescaping so percent-encoded traversal (%2e%2e, %5c)
        // cannot slip past root-prefix checks on either Windows or POSIX hosts.
        string normalized = path.Replace('\\', '/');
        string[] rawSegments = normalized.Split('/', StringSplitOptions.RemoveEmptyEntries);
        List<string> resolved = new List<string>(rawSegments.Length);
        int floor = rawSegments.Length > 0 && IsDriveSegment(rawSegments[0]) ? 1 : 0;

        foreach (string segment in rawSegments)
        {
            if (string.Equals(segment, ".", StringComparison.Ordinal))
            {
                continue;
            }

            if (string.Equals(segment, "..", StringComparison.Ordinal))
            {
                if (resolved.Count > floor)
                {
                    resolved.RemoveAt(resolved.Count - 1);
                }

                continue;
            }

            resolved.Add(segment);
        }

        return "/" + string.Join('/', resolved);
    }

    private static string CanonicalizeRootPrefix(string readAccessRoot)
    {
        string canonical = CanonicalizeFilePath(readAccessRoot);
        return canonical.EndsWith('/') ? canonical : canonical + "/";
    }

    private static bool IsDriveSegment(string segment)
    {
        return segment.Length == 2
            && char.IsAsciiLetter(segment[0])
            && segment[1] == ':';
    }
}
