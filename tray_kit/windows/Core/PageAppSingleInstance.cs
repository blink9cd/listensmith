using System;
using System.Buffers;
using System.Diagnostics.CodeAnalysis;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace TrayKit.Core;

/// <summary>
/// Derives deterministic per-app named-pipe identifiers and serializes/validates single-instance
/// focus handoff payloads for <c>--page-app</c> windows.
/// </summary>
public static class PageAppSingleInstance
{
    private const string PipeNamePrefix = "TrayKit.PageApp.";
    private const int HashPrefixByteCount = 8;
    private const int MaxPayloadBytes = 4096;
    private const int MaxJobIdLength = 128;

    /// <summary>
    /// Computes the deterministic local named-pipe name for a <c>page-app.json</c> path.
    /// </summary>
    /// <param name="settingsPath">Path to the application's <c>page-app.json</c>.</param>
    /// <returns>A pipe name of the form <c>TrayKit.PageApp.&lt;16-hex-sha256&gt;</c>.</returns>
    [SuppressMessage(
        "Globalization",
        "CA1308:Normalize strings to uppercase",
        Justification = "Pipe name contract hashes normalized lowercase settings paths.")]
    public static string PipeNameFor(string settingsPath)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(settingsPath);

        string normalized = settingsPath.Trim().Replace('/', '\\').ToLowerInvariant();
        byte[] hash = SHA256.HashData(Encoding.UTF8.GetBytes(normalized));
        return PipeNamePrefix + Convert.ToHexStringLower(hash.AsSpan(0, HashPrefixByteCount));
    }

    /// <summary>
    /// Serializes a single-instance focus handoff payload.
    /// </summary>
    /// <param name="jobId">Optional job identifier to focus; <see langword="null"/> or empty serializes <c>{}</c>.</param>
    /// <returns>A compact JSON object string.</returns>
    public static string SerializeFocus(string? jobId)
    {
        if (string.IsNullOrEmpty(jobId))
        {
            return "{}";
        }

        if (!IsValidJobId(jobId))
        {
            throw new ArgumentException("Job id must be non-blank, at most 128 characters, and free of control characters.", nameof(jobId));
        }

        ArrayBufferWriter<byte> buffer = new ArrayBufferWriter<byte>();
        using (Utf8JsonWriter writer = new Utf8JsonWriter(buffer))
        {
            writer.WriteStartObject();
            writer.WriteString("focus_job", jobId);
            writer.WriteEndObject();
        }

        return Encoding.UTF8.GetString(buffer.WrittenSpan);
    }

    /// <summary>
    /// Parses and validates a bounded single-instance focus handoff JSON payload.
    /// </summary>
    /// <param name="json">Raw JSON payload received over the local named pipe.</param>
    /// <param name="jobId">Receives the validated job identifier, or <see langword="null"/> when omitted or <see langword="null"/>.</param>
    /// <returns><see langword="true"/> when the payload is a valid focus object; otherwise <see langword="false"/>.</returns>
    public static bool TryParseFocus(string json, out string? jobId)
    {
        jobId = null;
        if (string.IsNullOrEmpty(json) || Encoding.UTF8.GetByteCount(json) > MaxPayloadBytes)
        {
            return false;
        }

        try
        {
            using JsonDocument document = JsonDocument.Parse(json);
            if (document.RootElement.ValueKind != JsonValueKind.Object)
            {
                return false;
            }

            string? parsedJobId = null;
            foreach (JsonProperty property in document.RootElement.EnumerateObject())
            {
                if (!string.Equals(property.Name, "focus_job", StringComparison.Ordinal))
                {
                    return false;
                }

                if (property.Value.ValueKind == JsonValueKind.Null)
                {
                    parsedJobId = null;
                }
                else if (property.Value.ValueKind == JsonValueKind.String)
                {
                    string candidate = property.Value.GetString()!;
                    if (!IsValidJobId(candidate))
                    {
                        return false;
                    }

                    parsedJobId = candidate;
                }
                else
                {
                    return false;
                }
            }

            jobId = parsedJobId;
            return true;
        }
        catch (JsonException)
        {
            return false;
        }
    }

    private static bool IsValidJobId(string value) =>
        !string.IsNullOrWhiteSpace(value)
        && value.Length <= MaxJobIdLength
        && !DisplayTextSanitizer.ContainsUnsafeControl(value);
}
