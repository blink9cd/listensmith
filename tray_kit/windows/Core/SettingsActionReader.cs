using System;
using System.Collections.Generic;
using System.Text.Json;

namespace TrayKit.Core;

/// <summary>
/// Parses optional <c>actions</c> and <c>left_click_action</c> entries from a tool's <c>settings.json</c>.
/// </summary>
internal static class SettingsActionReader
{
    private const int DefaultActionTimeoutSeconds = 300;
    private const int MaxFragmentLength = 64;

    /// <summary>
    /// Parses the optional <c>actions</c> array from <paramref name="root"/>.
    /// </summary>
    /// <param name="root">The root JSON object of <c>settings.json</c>.</param>
    /// <param name="actions">The parsed list of actions, empty when omitted.</param>
    /// <returns><see langword="true"/> when omitted or valid; otherwise <see langword="false"/>.</returns>
    internal static bool TryParseOptionalActions(JsonElement root, out List<TrayAction> actions)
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

        HashSet<string> seenNames = new HashSet<string>(StringComparer.Ordinal);
        foreach (JsonElement item in actionsElement.EnumerateArray())
        {
            if (!TryParseAction(item, out TrayAction? action) || !seenNames.Add(action!.Name))
            {
                return false;
            }

            actions.Add(action);
        }

        return true;
    }

    /// <summary>
    /// Parses the optional <c>left_click_action</c> name and verifies it matches an entry in <paramref name="actions"/>.
    /// </summary>
    /// <param name="root">The root JSON object of <c>settings.json</c>.</param>
    /// <param name="actions">The parsed action list to validate against.</param>
    /// <param name="leftClickAction">The matched action name, or <see langword="null"/> when omitted.</param>
    /// <returns><see langword="true"/> when omitted or matched; otherwise <see langword="false"/>.</returns>
    internal static bool TryParseOptionalLeftClickAction(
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
        if (!SettingsReader.IsSafeNonEmptyText(candidate))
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

    private static bool TryParseAction(JsonElement item, out TrayAction? action)
    {
        action = null;
        if (item.ValueKind != JsonValueKind.Object
            || !StreamJsonHelper.TryGetRequiredString(item, "name", out string name)
            || !SettingsReader.IsSafeNonEmptyText(name)
            || !StreamJsonHelper.TryGetRequiredString(item, "kind", out string kind)
            || !TryParseOptionalGroup(item, out TrayActionGroup group))
        {
            return false;
        }

        if (string.Equals(kind, "open", StringComparison.Ordinal))
        {
            if (!StreamJsonHelper.TryGetRequiredString(item, "path", out string path)
                || !SettingsReader.IsAbsoluteLocalPath(path))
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
                || !SettingsReader.IsAbsoluteLocalPath(settingsPath)
                || !StreamJsonHelper.TryGetRequiredString(item, "web_root", out string webRoot)
                || !SettingsReader.IsAbsoluteLocalPath(webRoot)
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
            || !SettingsReader.IsAbsoluteLocalPath(commandPath)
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
        if (!SettingsReader.IsAbsoluteLocalPath(fileValue) || !SettingsReader.IsSafeNonEmptyText(keyValue))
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
        return SettingsReader.IsSafeNonEmptyText(busyLabel);
    }
}
