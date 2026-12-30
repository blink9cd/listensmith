using System;
using System.Buffers;
using System.Collections.Generic;
using System.Text;
using System.Text.Json;
using Microsoft.Web.WebView2.Core;
using TrayKit.Core;

namespace TrayKit.Shell;

/// <summary>
/// Shared WebView2 bridge shim script and host-to-web event serializers for <see cref="PageAppWindow"/>.
/// </summary>
internal static class PageAppBridgeEvents
{
    /// <summary>
    /// Document-creation script adapting <c>window.webkit.messageHandlers.pageApp.postMessage</c>
    /// and exposing <c>window.pageApp.postDroppedFiles</c> for WebView2 OS drag-and-drop.
    /// </summary>
    public const string BridgeShimScript =
        "window.webkit = {\n" +
        "  messageHandlers: {\n" +
        "    pageApp: {\n" +
        "      postMessage: function(msg) {\n" +
        "        window.chrome.webview.postMessage(JSON.stringify(msg));\n" +
        "      }\n" +
        "    }\n" +
        "  }\n" +
        "};\n" +
        "window.pageApp = window.pageApp || {};\n" +
        "window.pageApp.postDroppedFiles = function(fileList) {\n" +
        "  window.chrome.webview.postMessageWithAdditionalObjects({ action: \"drop-files\" }, Array.from(fileList || []));\n" +
        "};";

    /// <summary>
    /// Returns <see langword="true"/> when <paramref name="webMessageAsJson"/> represents a
    /// <c>{"action":"drop-files"}</c> drag-and-drop bridge message.
    /// </summary>
    /// <param name="webMessageAsJson">Raw JSON payload from <see cref="CoreWebView2WebMessageReceivedEventArgs.WebMessageAsJson"/>.</param>
    /// <returns><see langword="true"/> if the message is a <c>drop-files</c> request; otherwise <see langword="false"/>.</returns>
    public static bool IsDropFilesMessage(string? webMessageAsJson)
    {
        if (string.IsNullOrWhiteSpace(webMessageAsJson))
        {
            return false;
        }

        try
        {
            using JsonDocument document = JsonDocument.Parse(webMessageAsJson);
            JsonElement root = document.RootElement;
            if (root.ValueKind == JsonValueKind.String)
            {
                string? inner = root.GetString();
                if (string.IsNullOrWhiteSpace(inner))
                {
                    return false;
                }

                using JsonDocument innerDoc = JsonDocument.Parse(inner);
                return HasDropFilesAction(innerDoc.RootElement);
            }

            return HasDropFilesAction(root);
        }
        catch (JsonException)
        {
            return false;
        }
    }

    /// <summary>
    /// Extracts local file paths from WebView2 <paramref name="additionalObjects"/>, validates them
    /// through <see cref="PageAppDropPaths.TryValidate"/>, and serializes either a <c>file-dropped</c>
    /// or <c>drop-rejected</c> host event payload.
    /// </summary>
    /// <param name="additionalObjects">Additional objects delivered alongside a <c>drop-files</c> message.</param>
    /// <returns>The serialized JSON host event string.</returns>
    public static string BuildDropEvent(IReadOnlyList<object>? additionalObjects)
    {
        List<string> rawPaths = new List<string>();
        if (additionalObjects is not null)
        {
            foreach (object obj in additionalObjects)
            {
                if (obj is CoreWebView2File file && !string.IsNullOrEmpty(file.Path))
                {
                    rawPaths.Add(file.Path);
                }
            }
        }

        return PageAppDropPaths.TryValidate(rawPaths, out IReadOnlyList<string> validPaths, out string? error)
            ? SerializeFileDroppedEvent(validPaths)
            : SerializeDropRejectedEvent(error ?? "Dropped items were rejected.");
    }

    /// <summary>
    /// Serializes a <c>{"event":"menu","item":"settings"}</c> event payload with an optional <c>target</c>.
    /// </summary>
    /// <param name="target">Optional settings section target, or <see langword="null"/> to omit.</param>
    /// <returns>The serialized JSON event string.</returns>
    public static string SerializeMenuSettingsEvent(string? target)
    {
        ArrayBufferWriter<byte> buffer = new ArrayBufferWriter<byte>();
        using (Utf8JsonWriter writer = new Utf8JsonWriter(buffer))
        {
            writer.WriteStartObject();
            writer.WriteString("event", "menu");
            writer.WriteString("item", "settings");
            if (target is not null)
            {
                writer.WriteString("target", target);
            }

            writer.WriteEndObject();
        }

        return Encoding.UTF8.GetString(buffer.WrittenSpan);
    }

    /// <summary>
    /// Serializes a <c>{"event":"window-sync","state":...}</c> event payload from validated raw JSON.
    /// </summary>
    /// <param name="stateRawJson">Raw JSON object string representing the synchronized state.</param>
    /// <returns>The serialized JSON event string.</returns>
    public static string SerializeWindowSyncEvent(string stateRawJson)
    {
        ArgumentNullException.ThrowIfNull(stateRawJson);
        ArrayBufferWriter<byte> buffer = new ArrayBufferWriter<byte>();
        using (Utf8JsonWriter writer = new Utf8JsonWriter(buffer))
        {
            writer.WriteStartObject();
            writer.WriteString("event", "window-sync");
            writer.WritePropertyName("state");
            writer.WriteRawValue(stateRawJson, skipInputValidation: true);
            writer.WriteEndObject();
        }

        return Encoding.UTF8.GetString(buffer.WrittenSpan);
    }

    /// <summary>
    /// Serializes a <c>{"event":"file-dropped","paths":[...]}</c> host event payload.
    /// </summary>
    /// <param name="paths">Validated local paths to deliver to the web view.</param>
    /// <returns>The serialized JSON event string.</returns>
    public static string SerializeFileDroppedEvent(IReadOnlyList<string> paths)
    {
        ArgumentNullException.ThrowIfNull(paths);
        ArrayBufferWriter<byte> buffer = new ArrayBufferWriter<byte>();
        using (Utf8JsonWriter writer = new Utf8JsonWriter(buffer))
        {
            writer.WriteStartObject();
            writer.WriteString("event", "file-dropped");
            writer.WritePropertyName("paths");
            writer.WriteStartArray();
            foreach (string path in paths)
            {
                writer.WriteStringValue(path);
            }

            writer.WriteEndArray();
            writer.WriteEndObject();
        }

        return Encoding.UTF8.GetString(buffer.WrittenSpan);
    }

    /// <summary>
    /// Serializes a <c>{"event":"drop-rejected","reason":"..."}</c> host event payload.
    /// </summary>
    /// <param name="reason">Human-readable rejection reason.</param>
    /// <returns>The serialized JSON event string.</returns>
    public static string SerializeDropRejectedEvent(string reason)
    {
        ArgumentNullException.ThrowIfNull(reason);
        ArrayBufferWriter<byte> buffer = new ArrayBufferWriter<byte>();
        using (Utf8JsonWriter writer = new Utf8JsonWriter(buffer))
        {
            writer.WriteStartObject();
            writer.WriteString("event", "drop-rejected");
            writer.WriteString("reason", reason);
            writer.WriteEndObject();
        }

        return Encoding.UTF8.GetString(buffer.WrittenSpan);
    }

    /// <summary>
    /// Serializes a <c>{"event":"focus-job","job_id":"..."}</c> host event payload.
    /// </summary>
    /// <param name="jobId">Validated job identifier to focus in the web view.</param>
    /// <returns>The serialized JSON event string.</returns>
    public static string SerializeFocusJobEvent(string jobId)
    {
        ArgumentNullException.ThrowIfNull(jobId);
        ArrayBufferWriter<byte> buffer = new ArrayBufferWriter<byte>();
        using (Utf8JsonWriter writer = new Utf8JsonWriter(buffer))
        {
            writer.WriteStartObject();
            writer.WriteString("event", "focus-job");
            writer.WriteString("job_id", jobId);
            writer.WriteEndObject();
        }

        return Encoding.UTF8.GetString(buffer.WrittenSpan);
    }

    private static bool HasDropFilesAction(JsonElement root) =>
        root.ValueKind == JsonValueKind.Object
        && root.TryGetProperty("action", out JsonElement actionElement)
        && actionElement.ValueKind == JsonValueKind.String
        && string.Equals(actionElement.GetString(), "drop-files", StringComparison.Ordinal);
}
