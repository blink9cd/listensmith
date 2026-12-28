using System;
using System.Buffers;
using System.Globalization;
using System.Text;
using System.Text.Json;

namespace TrayKit.Core;

/// <summary>
/// Shapes JSON reply envelopes delivered back to a page app web view.
/// </summary>
public static class PageAppReplyShaper
{
    private const int SupportedReplySchema = 1;

    /// <summary>
    /// Builds a success envelope <c>{"id":"...","ok":true,"reply":&lt;replyRawJson&gt;}</c>.
    /// </summary>
    /// <param name="id">Correlation identifier of the request.</param>
    /// <param name="replyRawJson">Raw JSON object string to embed as the <c>reply</c> property.</param>
    /// <returns>The serialized JSON envelope.</returns>
    /// <exception cref="ArgumentException"><paramref name="replyRawJson"/> is not a valid JSON object.</exception>
    public static string Success(string id, string replyRawJson)
    {
        ArgumentNullException.ThrowIfNull(id);
        ArgumentNullException.ThrowIfNull(replyRawJson);

        ValidateJsonObject(replyRawJson);

        ArrayBufferWriter<byte> buffer = new ArrayBufferWriter<byte>();
        using (Utf8JsonWriter writer = new Utf8JsonWriter(buffer))
        {
            writer.WriteStartObject();
            writer.WriteString("id", id);
            writer.WriteBoolean("ok", true);
            writer.WritePropertyName("reply");
            writer.WriteRawValue(replyRawJson, skipInputValidation: true);
            writer.WriteEndObject();
        }

        return Encoding.UTF8.GetString(buffer.WrittenSpan);
    }

    /// <summary>
    /// Builds an error envelope <c>{"id":...,"ok":false,"error":{"kind":"...","detail":"..."}}</c>.
    /// </summary>
    /// <param name="id">Correlation identifier of the request, or <see langword="null"/> when unavailable.</param>
    /// <param name="kind">Machine-readable error kind (for example <c>canceled</c>, <c>timeout</c>, or <c>backend</c>).</param>
    /// <param name="detail">Human-readable error detail.</param>
    /// <returns>The serialized JSON envelope.</returns>
    public static string Error(string? id, string kind, string detail)
    {
        ArgumentNullException.ThrowIfNull(kind);
        ArgumentNullException.ThrowIfNull(detail);

        ArrayBufferWriter<byte> buffer = new ArrayBufferWriter<byte>();
        using (Utf8JsonWriter writer = new Utf8JsonWriter(buffer))
        {
            writer.WriteStartObject();
            if (id is null)
            {
                writer.WriteNull("id");
            }
            else
            {
                writer.WriteString("id", id);
            }

            writer.WriteBoolean("ok", false);
            writer.WriteStartObject("error");
            writer.WriteString("kind", kind);
            writer.WriteString("detail", detail);
            writer.WriteEndObject();
            writer.WriteEndObject();
        }

        return Encoding.UTF8.GetString(buffer.WrittenSpan);
    }

    /// <summary>
    /// Shapes a backend process outcome into either a <see cref="Success"/> or <see cref="Error"/> envelope.
    /// </summary>
    /// <param name="id">Correlation identifier of the request.</param>
    /// <param name="stdoutText">Captured standard output text from the backend process.</param>
    /// <param name="stdoutTruncated"><see langword="true"/> when stdout exceeded <paramref name="maxReplyBytes"/>.</param>
    /// <param name="stderrTail">Captured trailing standard error text, or <see langword="null"/>.</param>
    /// <param name="exitCode">Process exit code, or <see langword="null"/> if not available.</param>
    /// <param name="timedOut"><see langword="true"/> when the backend exceeded its timeout.</param>
    /// <param name="canceled"><see langword="true"/> when the action was canceled.</param>
    /// <param name="maxReplyBytes">Maximum permitted reply size in bytes.</param>
    /// <returns>The serialized JSON reply envelope.</returns>
    public static string ShapeBackendReply(
        string id,
        string stdoutText,
        bool stdoutTruncated,
        string? stderrTail,
        int? exitCode,
        bool timedOut,
        bool canceled,
        int maxReplyBytes)
    {
        ArgumentNullException.ThrowIfNull(id);
        ArgumentNullException.ThrowIfNull(stdoutText);

        if (canceled)
        {
            return Error(id, "canceled", "The action was canceled.");
        }

        if (timedOut)
        {
            return Error(id, "timeout", "The action timed out.");
        }

        if (stdoutTruncated)
        {
            string limitDetail = string.Format(
                CultureInfo.InvariantCulture,
                "The reply exceeded the {0} byte limit.",
                maxReplyBytes);
            return Error(id, "backend", limitDetail);
        }

        string trimmed = stdoutText.Trim();
        if (IsValidSchemaOneReply(trimmed))
        {
            return Success(id, trimmed);
        }

        string detail = !string.IsNullOrWhiteSpace(stderrTail)
            ? stderrTail
            : string.Format(
                CultureInfo.InvariantCulture,
                "The backend exited with status {0} and printed no reply.",
                exitCode);
        return Error(id, "backend", detail);
    }

    private static void ValidateJsonObject(string rawJson)
    {
        try
        {
            using JsonDocument document = JsonDocument.Parse(rawJson);
            if (document.RootElement.ValueKind != JsonValueKind.Object)
            {
                throw new ArgumentException("Reply JSON must be an object.", nameof(rawJson));
            }
        }
        catch (JsonException ex)
        {
            throw new ArgumentException("Reply JSON is not valid.", nameof(rawJson), ex);
        }
    }

    private static bool IsValidSchemaOneReply(string trimmedJson)
    {
        try
        {
            using JsonDocument document = JsonDocument.Parse(trimmedJson);
            JsonElement root = document.RootElement;
            return root.ValueKind == JsonValueKind.Object
                && root.TryGetProperty("schema", out JsonElement schemaElement)
                && StreamJsonHelper.TryGetStrictInt32(schemaElement, out int schema)
                && schema == SupportedReplySchema;
        }
        catch (JsonException)
        {
            return false;
        }
    }
}
