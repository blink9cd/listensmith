using System;
using System.Buffers;
using System.Collections.Frozen;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;

namespace TrayKit.Core;

/// <summary>
/// Parses and validates a <c>page-app.json</c> configuration file.
/// </summary>
public static class PageAppSettingsReader
{
    private const int MinNameLength = 2;
    private const int MaxSlugLength = 41;
    private const int MaxDisplayNameLength = 64;
    private const int MinTimeoutSeconds = 1;
    private const int MaxTimeoutSeconds = 3600;
    private const int MaxOpenFileExtensions = 16;
    private const int MinExtensionLength = 2;
    private const int MaxExtensionLength = 17;
    private const string PythonPlaceholder = "{python}";
    private const string RequestPlaceholder = "{request}";

    private static readonly FrozenSet<string> BlockedExtensions = FrozenSet.ToFrozenSet(
        [".exe", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".msi", ".com", ".scr", ".py", ".sh", ".jar"],
        StringComparer.Ordinal);

    private static readonly SearchValues<char> ReservedDisplayNameChars =
        SearchValues.Create("<>:\"/\\|?*");

    private static readonly FrozenSet<string> ReservedWindowsDevices = FrozenSet.ToFrozenSet(
        [
            "CON", "PRN", "AUX", "NUL",
            "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
            "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
        ],
        StringComparer.OrdinalIgnoreCase);

    /// <summary>
    /// Reads and validates a <c>page-app.json</c> payload from <paramref name="stream"/>.
    /// </summary>
    /// <param name="stream">Readable stream positioned at the start of the file.</param>
    /// <param name="length">Reported length of the file in bytes.</param>
    /// <returns>A <see cref="Result{T}"/> holding either the parsed settings or a failure reason.</returns>
    public static Result<PageAppSettings> Read(Stream stream, long length)
    {
        ArgumentNullException.ThrowIfNull(stream);

        if (length < 0 || length > StreamJsonHelper.MaxFileBytes)
        {
            return Fail("Page app settings file exceeds the 1 MiB size limit.");
        }

        (JsonDocument? document, string? readError) = StreamJsonHelper.ReadObjectDocument(stream);
        if (document is null)
        {
            return Fail(readError!);
        }

        using (document)
        {
            return ParseSettings(document.RootElement);
        }
    }

    private static Result<PageAppSettings> ParseSettings(JsonElement root)
    {
        if (!StreamJsonHelper.TryGetRequiredString(root, "name", out string name)
            || !StreamJsonHelper.TryGetRequiredString(root, "display_name", out string displayName)
            || !StreamJsonHelper.TryGetRequiredString(root, "python", out string python))
        {
            return Fail("Page app settings file is missing a required string key.");
        }

        if (!IsValidAppName(name))
        {
            return Fail("Page app name must match ^[a-z][a-z0-9-]{1,40}$.");
        }

        if (!IsValidDisplayName(displayName))
        {
            return Fail("Page app display_name is invalid.");
        }

        if (!SettingsReader.IsAbsoluteLocalExecutable(python))
        {
            return Fail("Page app python must be an absolute local executable path.");
        }

        if (!TryParseActions(root, out Dictionary<string, PageAppActionSpec> actions))
        {
            return Fail("Page app actions must be a non-empty object of valid action specifications.");
        }

        if (!TryParseOptionalExtensions(root, out List<string> extensions))
        {
            return Fail("Page app open_file_extensions must be an array of up to 16 safe unique extensions.");
        }

        if (!TryParseOptionalSettingsMenu(root, out bool settingsMenu))
        {
            return Fail("Page app settings_menu must be a boolean.");
        }

        if (!TryParseOptionalDoctorAction(root, actions, out string? doctorAction))
        {
            return Fail("Page app doctor_action must be null or a configured action key.");
        }

        if (!PageAppSecretParser.TryParseOptionalSecrets(root, out List<PageAppSecretSpec> secrets))
        {
            return Fail("Page app secrets must be an array of up to 16 valid secret specifications.");
        }

        return new Result<PageAppSettings>(
            new PageAppSettings(name, displayName, python, actions, extensions, settingsMenu, doctorAction, secrets),
            null);
    }

    private static bool TryParseActions(JsonElement root, out Dictionary<string, PageAppActionSpec> actions)
    {
        actions = new Dictionary<string, PageAppActionSpec>(StringComparer.Ordinal);
        if (!root.TryGetProperty("actions", out JsonElement actionsElement)
            || actionsElement.ValueKind != JsonValueKind.Object)
        {
            return false;
        }

        foreach (JsonProperty prop in actionsElement.EnumerateObject())
        {
            if (!IsValidActionKey(prop.Name)
                || PageAppMessage.IsNativeAction(prop.Name)
                || !TryParseActionSpec(prop.Value, out PageAppActionSpec? spec))
            {
                return false;
            }

            actions[prop.Name] = spec!;
        }

        return actions.Count > 0;
    }

    private static bool TryParseActionSpec(JsonElement element, out PageAppActionSpec? spec)
    {
        spec = null;
        if (element.ValueKind != JsonValueKind.Object
            || !TryParseCommand(element, out List<string> command)
            || !element.TryGetProperty("timeout_seconds", out JsonElement timeoutElement)
            || !StreamJsonHelper.TryGetStrictInt32(timeoutElement, out int timeoutSeconds)
            || timeoutSeconds < MinTimeoutSeconds
            || timeoutSeconds > MaxTimeoutSeconds
            || !element.TryGetProperty("cancelable", out JsonElement cancelableElement)
            || (cancelableElement.ValueKind != JsonValueKind.True && cancelableElement.ValueKind != JsonValueKind.False))
        {
            return false;
        }

        spec = new PageAppActionSpec(command, timeoutSeconds, cancelableElement.GetBoolean());
        return true;
    }

    private static bool TryParseCommand(JsonElement element, out List<string> command)
    {
        command = new List<string>();
        if (!element.TryGetProperty("command", out JsonElement commandElement)
            || commandElement.ValueKind != JsonValueKind.Array)
        {
            return false;
        }

        int pythonCount = 0;
        int requestCount = 0;
        foreach (JsonElement item in commandElement.EnumerateArray())
        {
            if (item.ValueKind != JsonValueKind.String)
            {
                return false;
            }

            string token = item.GetString()!;
            if (DisplayTextSanitizer.ContainsUnsafeControl(token))
            {
                return false;
            }

            if (string.Equals(token, PythonPlaceholder, StringComparison.Ordinal))
            {
                pythonCount++;
            }
            else if (string.Equals(token, RequestPlaceholder, StringComparison.Ordinal))
            {
                requestCount++;
            }

            command.Add(token);
        }

        return pythonCount == 1 && requestCount == 1;
    }

    private static bool TryParseOptionalExtensions(JsonElement root, out List<string> extensions)
    {
        extensions = new List<string>();
        if (!root.TryGetProperty("open_file_extensions", out JsonElement extElement))
        {
            return true;
        }

        if (extElement.ValueKind != JsonValueKind.Array)
        {
            return false;
        }

        HashSet<string> seen = new HashSet<string>(StringComparer.Ordinal);
        foreach (JsonElement item in extElement.EnumerateArray())
        {
            if (extensions.Count == MaxOpenFileExtensions || item.ValueKind != JsonValueKind.String)
            {
                return false;
            }

            string ext = item.GetString()!;
            if (!IsValidSafeExtension(ext) || !seen.Add(ext))
            {
                return false;
            }

            extensions.Add(ext);
        }

        return true;
    }

    private static bool TryParseOptionalSettingsMenu(JsonElement root, out bool settingsMenu)
    {
        settingsMenu = false;
        if (!root.TryGetProperty("settings_menu", out JsonElement menuElement))
        {
            return true;
        }

        if (menuElement.ValueKind != JsonValueKind.True && menuElement.ValueKind != JsonValueKind.False)
        {
            return false;
        }

        settingsMenu = menuElement.GetBoolean();
        return true;
    }

    private static bool TryParseOptionalDoctorAction(
        JsonElement root,
        Dictionary<string, PageAppActionSpec> actions,
        out string? doctorAction)
    {
        doctorAction = null;
        if (!root.TryGetProperty("doctor_action", out JsonElement doctorElement)
            || doctorElement.ValueKind == JsonValueKind.Null)
        {
            return true;
        }

        if (doctorElement.ValueKind != JsonValueKind.String)
        {
            return false;
        }

        string candidate = doctorElement.GetString()!;
        if (!actions.ContainsKey(candidate))
        {
            return false;
        }

        doctorAction = candidate;
        return true;
    }

    private static bool IsValidAppName(string value)
    {
        if (value.Length < MinNameLength || value.Length > MaxSlugLength)
        {
            return false;
        }

        return IsLowerSlugBody(value);
    }

    private static bool IsValidActionKey(string value)
    {
        if (value.Length == 0 || value.Length > MaxSlugLength)
        {
            return false;
        }

        return IsLowerSlugBody(value);
    }

    private static bool IsLowerSlugBody(string value)
    {
        if (!char.IsAsciiLetterLower(value[0]))
        {
            return false;
        }

        for (int i = 1; i < value.Length; i++)
        {
            char ch = value[i];
            if (!char.IsAsciiLetterLower(ch) && !char.IsAsciiDigit(ch) && ch != '-')
            {
                return false;
            }
        }

        return true;
    }

    private static bool IsValidDisplayName(string value)
    {
        if (string.IsNullOrWhiteSpace(value)
            || value.Length > MaxDisplayNameLength
            || value[0] == '.'
            || value[^1] is '.' or ' '
            || value.AsSpan().IndexOfAny(ReservedDisplayNameChars) >= 0
            || DisplayTextSanitizer.ContainsUnsafeControl(value))
        {
            return false;
        }

        int dotIndex = value.IndexOf('.', StringComparison.Ordinal);
        string stem = dotIndex >= 0 ? value[..dotIndex] : value;
        return !ReservedWindowsDevices.Contains(stem);
    }

    private static bool IsValidSafeExtension(string value)
    {
        if (value.Length < MinExtensionLength
            || value.Length > MaxExtensionLength
            || value[0] != '.'
            || BlockedExtensions.Contains(value))
        {
            return false;
        }

        for (int i = 1; i < value.Length; i++)
        {
            char ch = value[i];
            if (!char.IsAsciiLetterLower(ch) && !char.IsAsciiDigit(ch))
            {
                return false;
            }
        }

        return true;
    }

    private static Result<PageAppSettings> Fail(string reason) => new Result<PageAppSettings>(null, reason);
}
