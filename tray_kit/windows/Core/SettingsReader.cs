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
    private const int DefaultActionTimeoutSeconds = 300;
    private const int MaxFragmentLength = 64;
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

        if (!TryParseOptionalActions(root, out List<TrayAction> actions))
        {
            return Fail(InvalidActionsError);
        }

        if (!TryParseOptionalLeftClickAction(root, actions, out string? leftClickAction))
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

    private static bool TryParseOptionalActions(JsonElement root, out List<TrayAction> actions)
    {
        actions = new List<TrayAction>();
        if (!root.TryGetProperty("actions", out JsonElement actionsElement))
        {
            return true;
        }

        if (actionsElement.ValueKind != JsonValueKind.Array)
        {
            return false;
        }

        foreach (JsonElement item in actionsElement.EnumerateArray())
        {
            if (!TryParseAction(item, out TrayAction? action))
            {
                return false;
            }

            actions.Add(action!);
        }

        return true;
    }

    private static bool TryParseAction(JsonElement item, out TrayAction? action)
    {
        action = null;
        if (item.ValueKind != JsonValueKind.Object
            || !StreamJsonHelper.TryGetRequiredString(item, "name", out string name)
            || !IsSafeNonEmptyText(name)
            || !StreamJsonHelper.TryGetRequiredString(item, "kind", out string kind)
            || !TryParseOptionalGroup(item, out TrayActionGroup group))
        {
            return false;
        }

        if (string.Equals(kind, "open", StringComparison.Ordinal))
        {
            if (!StreamJsonHelper.TryGetRequiredString(item, "path", out string path)
                || !IsAbsoluteLocalPath(path))
            {
                return false;
            }

            action = new TrayAction(name, TrayActionKind.Open, path, [], 0, string.Empty, Group: group);
            return true;
        }

        if (string.Equals(kind, "command", StringComparison.Ordinal))
        {
            return TryParseCommandAction(item, name, group, out action);
        }

        if (string.Equals(kind, "page_app", StringComparison.Ordinal))
        {
            if (!StreamJsonHelper.TryGetRequiredString(item, "settings_path", out string settingsPath)
                || !IsAbsoluteLocalPath(settingsPath)
                || !StreamJsonHelper.TryGetRequiredString(item, "web_root", out string webRoot)
                || !IsAbsoluteLocalPath(webRoot)
                || !TryParseOptionalFragment(item, out string? fragment))
            {
                return false;
            }

            action = new TrayAction(name, TrayActionKind.PageApp, settingsPath, [], 0, string.Empty, webRoot, group, fragment);
            return true;
        }

        if (string.Equals(kind, "open_url", StringComparison.Ordinal))
        {
            if (!StreamJsonHelper.TryGetRequiredString(item, "url", out string url)
                || !UrlGuard.IsAllowedExternalUrl(url))
            {
                return false;
            }

            action = new TrayAction(name, TrayActionKind.OpenUrl, url, [], 0, string.Empty);
            return true;
        }

        return false;
    }

    private static bool TryParseCommandAction(JsonElement item, string name, TrayActionGroup group, out TrayAction? action)
    {
        action = null;
        if (!StreamJsonHelper.TryGetRequiredString(item, "command", out string commandPath)
            || !IsAbsoluteLocalPath(commandPath)
            || !TryParseOptionalArgs(item, out List<string> args)
            || !TryParseOptionalTimeout(item, out int timeoutSeconds)
            || !TryParseOptionalBusyLabel(item, name, out string busyLabel)
            || !TryParseOptionalCheckState(item, out string? checkFile, out string? checkKey))
        {
            return false;
        }

        action = new TrayAction(name, TrayActionKind.Command, commandPath, args, timeoutSeconds, busyLabel, Group: group, CheckFile: checkFile, CheckKey: checkKey);
        return true;
    }

    private static bool TryParseOptionalGroup(JsonElement item, out TrayActionGroup group)
    {
        group = TrayActionGroup.Primary;
        if (!item.TryGetProperty("group", out JsonElement groupElement))
        {
            return true;
        }

        if (groupElement.ValueKind != JsonValueKind.String)
        {
            return false;
        }

        string value = groupElement.GetString()!;
        if (string.Equals(value, "settings", StringComparison.Ordinal))
        {
            group = TrayActionGroup.Settings;
            return true;
        }

        return string.Equals(value, "primary", StringComparison.Ordinal);
    }

    private static bool TryParseOptionalFragment(JsonElement item, out string? fragment)
    {
        fragment = null;
        if (!item.TryGetProperty("fragment", out JsonElement fragmentElement))
        {
            return true;
        }

        if (fragmentElement.ValueKind != JsonValueKind.String)
        {
            return false;
        }

        string value = fragmentElement.GetString()!;
        if (value.Length < 2 || value.Length > MaxFragmentLength || value[0] != '#')
        {
            return false;
        }

        for (int i = 1; i < value.Length; i++)
        {
            char ch = value[i];
            if (!char.IsAsciiLetterOrDigit(ch) && ch != '-' && ch != '_')
            {
                return false;
            }
        }

        fragment = value;
        return true;
    }

    private static bool TryParseOptionalCheckState(JsonElement item, out string? checkFile, out string? checkKey)
    {
        checkFile = null;
        checkKey = null;
        bool hasFile = item.TryGetProperty("check_file", out JsonElement fileElement);
        bool hasKey = item.TryGetProperty("check_key", out JsonElement keyElement);
        if (hasFile != hasKey)
        {
            return false;
        }

        if (!hasFile)
        {
            return true;
        }

        if (fileElement.ValueKind != JsonValueKind.String || keyElement.ValueKind != JsonValueKind.String)
        {
            return false;
        }

        string fileValue = fileElement.GetString()!;
        string keyValue = keyElement.GetString()!;
        if (!IsAbsoluteLocalPath(fileValue) || !IsSafeNonEmptyText(keyValue))
        {
            return false;
        }

        checkFile = fileValue;
        checkKey = keyValue;
        return true;
    }

    private static bool TryParseOptionalArgs(JsonElement item, out List<string> args)
    {
        args = new List<string>();
        if (!item.TryGetProperty("args", out JsonElement argsElement))
        {
            return true;
        }

        if (argsElement.ValueKind != JsonValueKind.Array)
        {
            return false;
        }

        foreach (JsonElement argElement in argsElement.EnumerateArray())
        {
            if (argElement.ValueKind != JsonValueKind.String)
            {
                return false;
            }

            string arg = argElement.GetString()!;
            if (DisplayTextSanitizer.ContainsUnsafeControl(arg))
            {
                return false;
            }

            args.Add(arg);
        }

        return true;
    }

    private static bool TryParseOptionalTimeout(JsonElement item, out int timeoutSeconds)
    {
        if (!item.TryGetProperty("timeout_seconds", out JsonElement timeoutElement))
        {
            timeoutSeconds = DefaultActionTimeoutSeconds;
            return true;
        }

        return StreamJsonHelper.TryGetStrictInt32(timeoutElement, out timeoutSeconds) && timeoutSeconds > 0;
    }

    private static bool TryParseOptionalBusyLabel(JsonElement item, string name, out string busyLabel)
    {
        if (!item.TryGetProperty("busy_label", out JsonElement labelElement))
        {
            busyLabel = name + "\u2026";
            return true;
        }

        if (labelElement.ValueKind != JsonValueKind.String)
        {
            busyLabel = string.Empty;
            return false;
        }

        busyLabel = labelElement.GetString()!;
        return IsSafeNonEmptyText(busyLabel);
    }

    private static bool TryParseOptionalLeftClickAction(
        JsonElement root,
        IReadOnlyList<TrayAction> actions,
        out string? leftClickAction)
    {
        leftClickAction = null;
        if (!root.TryGetProperty("left_click_action", out JsonElement element))
        {
            return true;
        }

        if (element.ValueKind != JsonValueKind.String)
        {
            return false;
        }

        string candidate = element.GetString()!;
        if (!IsSafeNonEmptyText(candidate))
        {
            return false;
        }

        foreach (TrayAction action in actions)
        {
            if (string.Equals(action.Name, candidate, StringComparison.Ordinal))
            {
                leftClickAction = candidate;
                return true;
            }
        }

        return false;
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
