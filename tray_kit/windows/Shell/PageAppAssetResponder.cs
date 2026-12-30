using System;
using System.Collections.Generic;
using System.IO;
using System.Security;
using Microsoft.Web.WebView2.Core;

namespace TrayKit.Shell;

/// <summary>
/// Serves static page-app assets from a validated root with strict security headers and
/// per-request reparse-point rejection.
/// </summary>
internal static class PageAppAssetResponder
{
    private const long MaxAssetBytes = 32L * 1024 * 1024;

    private const string ContentSecurityPolicy =
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; " +
        "img-src 'self' data:; font-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'";

    private static readonly Dictionary<string, string> MimeTypes = new(StringComparer.OrdinalIgnoreCase)
    {
        [".html"] = "text/html; charset=utf-8",
        [".htm"] = "text/html; charset=utf-8",
        [".js"] = "text/javascript; charset=utf-8",
        [".mjs"] = "text/javascript; charset=utf-8",
        [".css"] = "text/css; charset=utf-8",
        [".json"] = "application/json; charset=utf-8",
        [".svg"] = "image/svg+xml",
        [".png"] = "image/png",
        [".jpg"] = "image/jpeg",
        [".jpeg"] = "image/jpeg",
        [".ico"] = "image/x-icon",
        [".woff2"] = "font/woff2",
        [".txt"] = "text/plain; charset=utf-8",
    };

    /// <summary>
    /// Returns <see langword="true"/> if any directory or file under <paramref name="rootDir"/>
    /// is a symlink or reparse point, or if enumeration fails.
    /// </summary>
    /// <param name="rootDir">Validated web root directory to inspect.</param>
    /// <returns><see langword="true"/> when a reparse point is found or enumeration fails; otherwise <see langword="false"/>.</returns>
    internal static bool HasReparsePointUnder(string rootDir)
    {
        try
        {
            Stack<string> pending = new Stack<string>();
            pending.Push(rootDir);
            while (pending.Count > 0)
            {
                string current = pending.Pop();
                if ((File.GetAttributes(current) & FileAttributes.ReparsePoint) != 0)
                {
                    return true;
                }

                foreach (string entry in Directory.EnumerateFileSystemEntries(current))
                {
                    FileAttributes attrs = File.GetAttributes(entry);
                    if ((attrs & FileAttributes.ReparsePoint) != 0)
                    {
                        return true;
                    }

                    if ((attrs & FileAttributes.Directory) != 0)
                    {
                        pending.Push(entry);
                    }
                }
            }

            return false;
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or SecurityException)
        {
            return true;
        }
    }

    /// <summary>
    /// Intercepts virtual-host requests, enforcing containment, non-reparse regular-file reads,
    /// CSP, and <c>X-Content-Type-Options: nosniff</c>.
    /// </summary>
    /// <param name="core">Active <see cref="CoreWebView2"/> instance.</param>
    /// <param name="fullWebRoot">Canonical absolute path to the static asset root directory.</param>
    /// <param name="virtualOriginPrefix">Expected virtual origin prefix including trailing slash.</param>
    /// <param name="e">WebView2 web-resource-requested event arguments.</param>
    internal static void HandleWebResourceRequested(
        CoreWebView2 core,
        string fullWebRoot,
        string virtualOriginPrefix,
        CoreWebView2WebResourceRequestedEventArgs e)
    {
        string uri = e.Request.Uri;
        if (!uri.StartsWith(virtualOriginPrefix, StringComparison.OrdinalIgnoreCase))
        {
            e.Response = core.Environment.CreateWebResourceResponse(null, 403, "Forbidden", SecurityHeaders("text/plain"));
            return;
        }

        string relative = uri[virtualOriginPrefix.Length..];
        int queryIdx = relative.IndexOfAny(['?', '#']);
        if (queryIdx >= 0)
        {
            relative = relative[..queryIdx];
        }

        if (string.IsNullOrEmpty(relative))
        {
            relative = "index.html";
        }

        string candidate;
        try
        {
            string decoded = Uri.UnescapeDataString(relative).Replace('/', Path.DirectorySeparatorChar);
            if (decoded.Contains('\0', StringComparison.Ordinal))
            {
                e.Response = core.Environment.CreateWebResourceResponse(null, 400, "Bad Request", SecurityHeaders("text/plain"));
                return;
            }

            candidate = Path.GetFullPath(Path.Combine(fullWebRoot, decoded));
        }
        catch (Exception ex) when (ex is ArgumentException or NotSupportedException or PathTooLongException or SecurityException)
        {
            e.Response = core.Environment.CreateWebResourceResponse(null, 400, "Bad Request", SecurityHeaders("text/plain"));
            return;
        }

        string rootWithSep = fullWebRoot.EndsWith(Path.DirectorySeparatorChar)
            ? fullWebRoot
            : fullWebRoot + Path.DirectorySeparatorChar;
        if (!candidate.StartsWith(rootWithSep, StringComparison.OrdinalIgnoreCase)
            || NativeFileOpener.HasReparsePointInPath(candidate))
        {
            e.Response = core.Environment.CreateWebResourceResponse(null, 404, "Not Found", SecurityHeaders("text/plain"));
            return;
        }

        MemoryStream? buffer = null;
        try
        {
            using NativeFileOpener.OpenedFile opened = NativeFileOpener.OpenForRead(candidate, MaxAssetBytes);
            if (opened.Stream is null)
            {
                if (!opened.Facts.Exists)
                {
                    e.Response = core.Environment.CreateWebResourceResponse(null, 404, "Not Found", SecurityHeaders("text/plain"));
                }
                else if (opened.Facts.IsRegularFile && !opened.Facts.IsReparsePoint && opened.Facts.Length > MaxAssetBytes)
                {
                    e.Response = core.Environment.CreateWebResourceResponse(null, 413, "Payload Too Large", SecurityHeaders("text/plain"));
                }
                else
                {
                    e.Response = core.Environment.CreateWebResourceResponse(null, 403, "Forbidden", SecurityHeaders("text/plain"));
                }

                return;
            }

            buffer = new MemoryStream();
            opened.Stream.CopyTo(buffer);
            buffer.Position = 0;
            string ext = Path.GetExtension(candidate);
            string mime = MimeTypes.TryGetValue(ext, out string? found) ? found : "application/octet-stream";
            e.Response = core.Environment.CreateWebResourceResponse(buffer, 200, "OK", SecurityHeaders(mime));
            buffer = null;
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or SecurityException)
        {
            buffer?.Dispose();
            e.Response = core.Environment.CreateWebResourceResponse(null, 403, "Forbidden", SecurityHeaders("text/plain"));
        }
        catch
        {
            buffer?.Dispose();
            throw;
        }
    }

    private static string SecurityHeaders(string contentType) =>
        $"Content-Type: {contentType}\r\n" +
        $"Content-Security-Policy: {ContentSecurityPolicy}\r\n" +
        "X-Content-Type-Options: nosniff";
}
