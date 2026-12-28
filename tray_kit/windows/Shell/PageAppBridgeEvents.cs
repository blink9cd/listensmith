using System;
using System.Buffers;
using System.Text;
using System.Text.Json;

namespace TrayKit.Shell;

/// <summary>
/// Shared WebView2 bridge shim script and host-to-web event serializers for <see cref="PageAppWindow"/>.
/// </summary>
internal static class PageAppBridgeEvents
{
    /// <summary>
    /// Document-creation script adapting <c>window.webkit.messageHandlers.pageApp.postMessage</c> to WebView2.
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
        "};";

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
}
