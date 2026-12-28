using System;
using System.IO;
using System.Text.Json;
using System.Text.Unicode;

namespace TrayKit.Core;

/// <summary>
/// Bounded UTF-8 JSON object reader and strict-type field helpers shared by <see cref="SettingsReader"/>
/// and <see cref="TrayReader"/>.
/// </summary>
internal static class StreamJsonHelper
{
    /// <summary>
    /// Maximum supported file size in bytes (1 MiB).
    /// </summary>
    internal const long MaxFileBytes = 1024 * 1024;

    private const int ReadBufferSize = 8192;

    private static ReadOnlySpan<byte> Utf8Bom => [0xEF, 0xBB, 0xBF];

    /// <summary>
    /// Reads up to <see cref="MaxFileBytes"/> bytes from <paramref name="stream"/>, validates UTF-8
    /// (allowing an optional leading BOM), and parses a root JSON object.
    /// </summary>
    /// <param name="stream">Readable stream positioned at the start of the JSON payload.</param>
    /// <returns>The parsed <see cref="JsonDocument"/> on success, or an error message on failure.</returns>
    internal static (JsonDocument? Document, string? Error) ReadObjectDocument(Stream stream)
    {
        (byte[]? bytes, string? readError) = ReadBoundedBytes(stream);
        if (bytes is null)
        {
            return (null, readError);
        }

        if (!Utf8.IsValid(bytes))
        {
            return (null, "File is not valid UTF-8.");
        }

        int offset = bytes.AsSpan().StartsWith(Utf8Bom) ? Utf8Bom.Length : 0;

        JsonDocument document;
        try
        {
            document = JsonDocument.Parse(bytes.AsMemory(offset));
        }
        catch (JsonException)
        {
            return (null, "File is not valid JSON.");
        }

        if (document.RootElement.ValueKind != JsonValueKind.Object)
        {
            document.Dispose();
            return (null, "JSON root must be an object.");
        }

        return (document, null);
    }

    /// <summary>
    /// Parses <paramref name="element"/> as a strict 32-bit JSON integer (rejecting strings, booleans, and floats).
    /// </summary>
    /// <param name="element">The JSON element to inspect.</param>
    /// <param name="value">Receives the parsed integer when this method returns <see langword="true"/>.</param>
    /// <returns><see langword="true"/> when <paramref name="element"/> is a JSON integer; otherwise <see langword="false"/>.</returns>
    internal static bool TryGetStrictInt32(JsonElement element, out int value)
    {
        if (element.ValueKind == JsonValueKind.Number && element.TryGetInt32(out value))
        {
            return true;
        }

        value = 0;
        return false;
    }

    /// <summary>
    /// Reads a required string property named <paramref name="name"/> from <paramref name="obj"/>.
    /// </summary>
    /// <param name="obj">The JSON object element to query.</param>
    /// <param name="name">The property name.</param>
    /// <param name="value">Receives the string value when this method returns <see langword="true"/>.</param>
    /// <returns><see langword="true"/> when the property exists and is a JSON string; otherwise <see langword="false"/>.</returns>
    internal static bool TryGetRequiredString(JsonElement obj, string name, out string value)
    {
        if (obj.TryGetProperty(name, out JsonElement prop)
            && prop.ValueKind == JsonValueKind.String
            && prop.GetString() is string text)
        {
            value = text;
            return true;
        }

        value = string.Empty;
        return false;
    }

    private static (byte[]? Bytes, string? Error) ReadBoundedBytes(Stream stream)
    {
        using MemoryStream memory = new MemoryStream();
        byte[] buffer = new byte[ReadBufferSize];
        long total = 0;

        try
        {
            while (true)
            {
                int read = stream.Read(buffer, 0, buffer.Length);
                if (read == 0)
                {
                    break;
                }

                total += read;
                if (total > MaxFileBytes)
                {
                    return (null, "File exceeds the 1 MiB size limit.");
                }

                memory.Write(buffer, 0, read);
            }
        }
        catch (IOException)
        {
            return (null, "File could not be read.");
        }

        return (memory.ToArray(), null);
    }
}
