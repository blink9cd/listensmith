using System;
using System.Collections.Frozen;
using System.Text;
using System.Text.Json;

namespace TrayKit.Core;

/// <summary>
/// One validated bridge message posted from a page app web view to the native host.
/// </summary>
/// <param name="Id">Correlation identifier matching <c>^[A-Za-z0-9-]{1,64}$</c>.</param>
/// <param name="Action">Non-empty action name free of unsafe control characters.</param>
/// <param name="RequestJson">Raw JSON object text of the <c>request</c> payload.</param>
public sealed record PageAppMessage(string Id, string Action, string RequestJson)
{
    /// <summary>
    /// Maximum UTF-8 byte size permitted for a single bridge message (4 MiB).
    /// </summary>
    public const int MaxMessageBytes = 4 * 1024 * 1024;

    private const int MaxIdLength = 64;

    private static readonly FrozenSet<string> NativeActions = FrozenSet.ToFrozenSet(
        [
            "choose-folder",
            "choose-file",
            "save-file",
            "reveal",
            "open-recent",
            "cancel",
            "confirm",
            "open-file",
            "open-url",
            "open-settings",
            "sync-window",
            "open-secret-sheet",
            "secret-status",
            "render-pdf",
        ],
        StringComparer.Ordinal);

    /// <summary>
    /// Returns <see langword="true"/> when <paramref name="action"/> is one of the reserved native host actions.
    /// </summary>
    /// <param name="action">The action name to test.</param>
    /// <returns><see langword="true"/> if reserved for the native host; otherwise <see langword="false"/>.</returns>
    public static bool IsNativeAction(string action)
    {
        ArgumentNullException.ThrowIfNull(action);
        return NativeActions.Contains(action);
    }

    /// <summary>
    /// Parses and validates a raw JSON bridge message from the web view.
    /// </summary>
    /// <param name="rawJson">The raw UTF-16 JSON string received from the web view.</param>
    /// <returns>A <see cref="Result{T}"/> holding either the parsed message or a failure reason.</returns>
    public static Result<PageAppMessage> Parse(string rawJson)
    {
        ArgumentNullException.ThrowIfNull(rawJson);

        if (Encoding.UTF8.GetByteCount(rawJson) > MaxMessageBytes)
        {
            return Fail("Message exceeds the 4 MiB size limit.");
        }

        JsonDocument document;
        try
        {
            document = JsonDocument.Parse(rawJson);
        }
        catch (JsonException)
        {
            return Fail("Message is not valid JSON.");
        }

        using (document)
        {
            JsonElement root = document.RootElement;
            if (root.ValueKind != JsonValueKind.Object)
            {
                return Fail("Message root must be a JSON object.");
            }

            if (!StreamJsonHelper.TryGetRequiredString(root, "id", out string id) || !IsValidId(id))
            {
                return Fail("Message id must be 1..64 ASCII letters, digits, or hyphens.");
            }

            if (!StreamJsonHelper.TryGetRequiredString(root, "action", out string action)
                || !SettingsReader.IsSafeNonEmptyText(action))
            {
                return Fail("Message action must be a non-empty string without control characters.");
            }

            if (!root.TryGetProperty("request", out JsonElement requestElement)
                || requestElement.ValueKind != JsonValueKind.Object)
            {
                return Fail("Message request must be a JSON object.");
            }

            return new Result<PageAppMessage>(new PageAppMessage(id, action, requestElement.GetRawText()), null);
        }
    }

    private static bool IsValidId(string value)
    {
        if (value.Length == 0 || value.Length > MaxIdLength)
        {
            return false;
        }

        foreach (char ch in value)
        {
            if (!char.IsAsciiLetterOrDigit(ch) && ch != '-')
            {
                return false;
            }
        }

        return true;
    }

    private static Result<PageAppMessage> Fail(string reason) => new Result<PageAppMessage>(null, reason);
}
