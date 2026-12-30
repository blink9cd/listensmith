using System;
using System.ComponentModel;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Security;
using System.Text.Json;
using TrayKit.Core;

namespace TrayKit.Shell;

/// <summary>
/// Implements shell-level native page-app actions (<c>open-url</c>, <c>reveal</c>) and atomic file saving.
/// </summary>
internal static class PageAppShellActions
{
    /// <summary>
    /// Maximum source file size permitted for native <c>save-file</c> copies (256 MiB).
    /// </summary>
    internal const long MaxSaveFileBytes = 256L * 1024 * 1024;

    /// <summary>
    /// Opens an allowlisted external URL in the default browser.
    /// </summary>
    /// <param name="id">Bridge message correlation identifier.</param>
    /// <param name="request">The JSON <c>request</c> object element.</param>
    /// <returns>The shaped JSON reply envelope.</returns>
    public static string HandleOpenUrl(string id, JsonElement request)
    {
        if (!TryGetNonEmptyString(request, "url", out string url) || !UrlGuard.IsAllowedExternalUrl(url))
        {
            return PageAppReplyShaper.Error(id, "native", "URL must be an allowlisted loopback HTTP or HTTPS URL.");
        }

        try
        {
            ProcessStartInfo startInfo = new ProcessStartInfo(url)
            {
                UseShellExecute = true,
            };
            using Process? started = Process.Start(startInfo);
            return PageAppReplyShaper.Success(id, """{"opened":true}""");
        }
        catch (Exception ex) when (ex is Win32Exception or InvalidOperationException)
        {
            return PageAppReplyShaper.Error(id, "native", "Could not open URL.");
        }
    }

    /// <summary>
    /// Reveals a local file or directory in Windows File Explorer.
    /// </summary>
    /// <param name="id">Bridge message correlation identifier.</param>
    /// <param name="request">The JSON <c>request</c> object element.</param>
    /// <returns>The shaped JSON reply envelope.</returns>
    public static string HandleReveal(string id, JsonElement request)
    {
        if (!TryGetNonEmptyString(request, "path", out string rawPath) || !IsLocalAbsolutePath(rawPath))
        {
            return PageAppReplyShaper.Error(id, "native", "Reveal requires an absolute local path.");
        }

        string fullPath;
        try
        {
            fullPath = Path.GetFullPath(rawPath);
        }
        catch (Exception ex) when (ex is ArgumentException or NotSupportedException or PathTooLongException or SecurityException)
        {
            return PageAppReplyShaper.Error(id, "native", "Reveal path is invalid.");
        }

        bool isFile = File.Exists(fullPath);
        bool isDirectory = !isFile && Directory.Exists(fullPath);
        if (!isFile && !isDirectory)
        {
            return PageAppReplyShaper.Error(id, "native", "Path does not exist.");
        }

        try
        {
            ProcessStartInfo startInfo = new ProcessStartInfo
            {
                FileName = "explorer.exe",
                UseShellExecute = false,
            };

            if (isFile)
            {
                startInfo.ArgumentList.Add("/select,");
                startInfo.ArgumentList.Add(fullPath);
            }
            else
            {
                startInfo.ArgumentList.Add(fullPath);
            }

            using Process? started = Process.Start(startInfo);
            return PageAppReplyShaper.Success(id, "{}");
        }
        catch (Exception ex) when (ex is Win32Exception or InvalidOperationException)
        {
            return PageAppReplyShaper.Error(id, "native", "Could not open File Explorer.");
        }
    }

    /// <summary>
    /// Copies <paramref name="sourcePath"/> to <paramref name="destinationPath"/> via a sibling temporary file
    /// and atomic replace.
    /// </summary>
    /// <param name="sourcePath">Existing source file path.</param>
    /// <param name="destinationPath">Target destination file path.</param>
    public static void CopyAtomically(string sourcePath, string destinationPath)
    {
        string? directory = Path.GetDirectoryName(destinationPath);
        if (string.IsNullOrEmpty(directory))
        {
            throw new IOException("Destination directory could not be determined.");
        }

        if (NativeFileOpener.HasReparsePointInPath(sourcePath))
        {
            throw new IOException("Source file path contains a symbolic link or reparse point.");
        }

        string tempPath = Path.Combine(
            directory,
            string.Format(CultureInfo.InvariantCulture, ".traykit-save-{0}.tmp", Guid.NewGuid().ToString("N")));

        try
        {
            using (NativeFileOpener.OpenedFile opened = NativeFileOpener.OpenForRead(sourcePath, MaxSaveFileBytes))
            {
                if (opened.Stream is null)
                {
                    throw new IOException("Source file could not be opened or exceeds size limit.");
                }

                using FileStream output = new FileStream(tempPath, FileMode.CreateNew, FileAccess.Write, FileShare.None);
                StreamCopyHelper.CopyBounded(opened.Stream, output, MaxSaveFileBytes);
                output.Flush(flushToDisk: true);
            }

            File.Move(tempPath, destinationPath, overwrite: true);
        }
        catch
        {
            PageAppSecretActions.TryDeleteTempFile(tempPath);
            throw;
        }
    }

    /// <summary>
    /// Returns <see langword="true"/> when <paramref name="path"/> is a fully qualified local path without
    /// UNC prefixes or unsafe control characters.
    /// </summary>
    /// <param name="path">Candidate path string.</param>
    /// <returns><see langword="true"/> if valid; otherwise <see langword="false"/>.</returns>
    public static bool IsLocalAbsolutePath(string path)
    {
        return !string.IsNullOrWhiteSpace(path)
            && !DisplayTextSanitizer.ContainsUnsafeControl(path)
            && !path.StartsWith("\\\\", StringComparison.Ordinal)
            && !path.StartsWith("//", StringComparison.Ordinal)
            && Path.IsPathFullyQualified(path);
    }

    /// <summary>
    /// Reads a non-whitespace string property from <paramref name="obj"/>.
    /// </summary>
    /// <param name="obj">JSON object element.</param>
    /// <param name="propertyName">Property name to read.</param>
    /// <param name="value">Receives the non-whitespace string on success.</param>
    /// <returns><see langword="true"/> when found and non-whitespace; otherwise <see langword="false"/>.</returns>
    public static bool TryGetNonEmptyString(JsonElement obj, string propertyName, out string value)
    {
        value = string.Empty;
        if (!obj.TryGetProperty(propertyName, out JsonElement element) || element.ValueKind != JsonValueKind.String)
        {
            return false;
        }

        string? candidate = element.GetString();
        if (string.IsNullOrWhiteSpace(candidate))
        {
            return false;
        }

        value = candidate;
        return true;
    }
}
