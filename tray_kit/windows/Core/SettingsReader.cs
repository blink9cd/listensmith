using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;

namespace TrayKit.Core;

/// <summary>
/// Parses and validates a tool's <c>settings.json</c> (format 1) against the tray contract.
/// </summary>
public static class SettingsReader
{
    private const int SupportedFormat = 1;
    private const string InvalidActionsError = "Settings actions must be an array of valid action objects.";

    /// <summary>
    /// Reads and validates a <c>settings.json</c> payload from <paramref name="s"/>.
    /// </summary>
    /// <param name="s">Readable stream positioned at the start of the file.</param>
    /// <param name="length">Reported length of the file in bytes.</param>
    /// <returns>A <see cref="Result{T}"/> holding either the parsed settings or a failure reason.</returns>
    public static Result<TraySettings> Read(Stream s, long length)
    {
        ArgumentNullException.ThrowIfNull(s);

        if (length < 0 || length > StreamJsonHelper.MaxFileBytes)
        {
            return Fail("Settings file exceeds the 1 MiB size limit.");
        }

        (JsonDocument? document, string? readError) = StreamJsonHelper.ReadObjectDocument(s);
        if (document is null)
        {
            return Fail(readError!);
        }

        using (document)
        {
            return ParseSettings(document.RootElement);
        }
    }

    /// <summary>
    /// Returns <see langword="true"/> when <paramref name="value"/> is non-blank and free of unsafe control characters.
    /// </summary>
    /// <param name="value">The string to validate.</param>
    /// <returns><see langword="true"/> if safe and non-blank; otherwise <see langword="false"/>.</returns>
    internal static bool IsSafeNonEmptyText(string value)
    {
        return !string.IsNullOrWhiteSpace(value)
            && !DisplayTextSanitizer.ContainsUnsafeControl(value);
    }

    /// <summary>
    /// Returns <see langword="true"/> when <paramref name="value"/> is an absolute local filesystem path without traversal.
    /// </summary>
    /// <param name="value">The path to validate.</param>
    /// <returns><see langword="true"/> if valid; otherwise <see langword="false"/>.</returns>
    internal static bool IsAbsoluteLocalPath(string value)
    {
        if (!IsSafeNonEmptyText(value)
            || value.StartsWith("\\\\", StringComparison.Ordinal)
            || value.StartsWith("//", StringComparison.Ordinal))
        {
            return false;
        }

        bool isWindowsDrive = value.Length >= 3
            && char.IsAsciiLetter(value[0])
            && value[1] == ':'
            && (value[2] == '\\' || value[2] == '/');
        bool isPosixRooted = value[0] == '/';
        if (!isWindowsDrive && !isPosixRooted)
        {
            return false;
        }

        string[] segments = value.Replace('\\', '/').Split('/', StringSplitOptions.RemoveEmptyEntries);
        foreach (string segment in segments)
        {
            if (string.Equals(segment, "..", StringComparison.Ordinal))
            {
                return false;
            }
        }

        return true;
    }

    /// <summary>
    /// Returns <see langword="true"/> when <paramref name="value"/> is an absolute local <c>.exe</c> path without traversal.
    /// </summary>
    /// <param name="value">The executable path to validate.</param>
    /// <returns><see langword="true"/> if valid; otherwise <see langword="false"/>.</returns>
    internal static bool IsAbsoluteLocalExecutable(string value)
    {
        return IsAbsoluteLocalPath(value)
            && string.Equals(Path.GetExtension(value), ".exe", StringComparison.OrdinalIgnoreCase);
    }

    private static Result<TraySettings> ParseSettings(JsonElement root)
    {
        if (!root.TryGetProperty("format", out JsonElement formatElement)
            || !StreamJsonHelper.TryGetStrictInt32(formatElement, out int format)
            || format != SupportedFormat)
        {
            return Fail("Settings format must be the integer 1.");
        }

        if (!StreamJsonHelper.TryGetRequiredString(root, "display_name", out string displayName)
            || !StreamJsonHelper.TryGetRequiredString(root, "version", out string version)
            || !StreamJsonHelper.TryGetRequiredString(root, "python", out string python)
            || !StreamJsonHelper.TryGetRequiredString(root, "command", out string command)
            || !StreamJsonHelper.TryGetRequiredString(root, "tray_file", out string trayFile)
            || !StreamJsonHelper.TryGetRequiredString(root, "attention_key", out string attentionKey)
            || !StreamJsonHelper.TryGetRequiredString(root, "login_job", out string loginJob))
        {
            return Fail("Settings file is missing a required string key.");
        }

        if (!IsSafeNonEmptyText(displayName)
            || !IsSafeNonEmptyText(version)
            || !IsSafeNonEmptyText(attentionKey))
        {
            return Fail("Settings string fields must be non-empty and free of control characters.");
        }

        if (!IsAbsoluteLocalExecutable(python)
            || !IsAbsoluteLocalPath(command)
            || !IsAbsoluteLocalPath(trayFile))
        {
            return Fail("Settings paths must be absolute local paths without traversal.");
        }

        if (!IsValidJobName(loginJob))
        {
            return Fail("Settings login_job is not a valid job name.");
        }

        if (!root.TryGetProperty("stale_after_minutes", out JsonElement staleElement)
            || !StreamJsonHelper.TryGetStrictInt32(staleElement, out int staleAfterMinutes)
            || staleAfterMinutes <= 0)
        {
            return Fail("Settings stale_after_minutes must be a positive integer.");
        }

        if (!TryParsePages(root, out List<TrayPage> pages))
        {
            return Fail("Settings pages must be an array of objects with valid name and path.");
        }

        (string? iconSmall, string? iconLarge, string? iconError) = ParseOptionalIconPaths(root);
        if (iconError is not null)
        {
            return Fail(iconError);
        }

        if (!SettingsActionReader.TryParseOptionalActions(root, out List<TrayAction> actions))
        {
            return Fail(InvalidActionsError);
        }

        if (!SettingsActionReader.TryParseOptionalLeftClickAction(root, actions, out string? leftClickAction))
        {
            return Fail("Settings left_click_action must match the name of an entry in actions.");
        }

        return new Result<TraySettings>(
            new TraySettings(
                displayName,
                version,
                python,
                command,
                trayFile,
                attentionKey,
                staleAfterMinutes,
                pages,
                loginJob,
                iconSmall,
                iconLarge,
                actions,
                leftClickAction),
            null);
    }

    private static (string? IconSmall, string? IconLarge, string? Error) ParseOptionalIconPaths(JsonElement root)
    {
        bool hasIconSmall = root.TryGetProperty("icon_small", out JsonElement iconSmallElement);
        bool hasIconLarge = root.TryGetProperty("icon_large", out JsonElement iconLargeElement);
        if (hasIconSmall != hasIconLarge)
        {
            return (null, null, "Settings icon_small and icon_large must both be set or both be omitted.");
        }

        if (!hasIconSmall)
        {
            return (null, null, null);
        }

        if (iconSmallElement.ValueKind != JsonValueKind.String
            || iconLargeElement.ValueKind != JsonValueKind.String)
        {
            return (null, null, "Settings paths must be absolute local paths without traversal.");
        }

        string iconSmall = iconSmallElement.GetString()!;
        string iconLarge = iconLargeElement.GetString()!;
        if (!IsAbsoluteLocalPath(iconSmall) || !IsAbsoluteLocalPath(iconLarge))
        {
            return (null, null, "Settings paths must be absolute local paths without traversal.");
        }

        return (iconSmall, iconLarge, null);
    }

    private static bool TryParsePages(JsonElement root, out List<TrayPage> pages)
    {
        pages = new List<TrayPage>();
        if (!root.TryGetProperty("pages", out JsonElement pagesElement)
            || pagesElement.ValueKind != JsonValueKind.Array)
        {
            return false;
        }

        foreach (JsonElement item in pagesElement.EnumerateArray())
        {
            if (item.ValueKind != JsonValueKind.Object
                || !StreamJsonHelper.TryGetRequiredString(item, "name", out string name)
                || !StreamJsonHelper.TryGetRequiredString(item, "path", out string path)
                || !IsSafeNonEmptyText(name)
                || !IsAbsoluteLocalPath(path))
            {
                return false;
            }

            pages.Add(new TrayPage(name, path));
        }

        return true;
    }

    private static bool IsValidJobName(string value)
    {
        if (string.IsNullOrEmpty(value) || value[0] == '.' || value[0] == '-')
        {
            return false;
        }

        foreach (char ch in value)
        {
            if (!char.IsAsciiLetterOrDigit(ch) && ch != '.' && ch != '-' && ch != '_')
            {
                return false;
            }
        }

        return !value.Contains("..", StringComparison.Ordinal);
    }

    private static Result<TraySettings> Fail(string reason) => new Result<TraySettings>(null, reason);
}
