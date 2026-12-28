using System;
using System.Collections.Frozen;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text.Json;

namespace TrayKit.Core;

/// <summary>
/// Parses and evaluates a tool's tray state file against the tray contract.
/// </summary>
public static class TrayReader
{
    private const int SupportedFormat = 1;
    private const int MaxItems = 100;

    // Structural templates enforce RFC 3339 shape before DateTimeOffset.TryParse, which alone
    // accepts space separators, missing UTC offsets, and basic-format timestamps.
    private const string DateTimeTemplate = "0000-00-00T00:00:00";
    private const string OffsetTemplate = "00:00";

    private static readonly FrozenDictionary<string, Light> SeverityLights = new Dictionary<string, Light>(StringComparer.Ordinal)
    {
        ["bad"] = Light.Failed,
        ["failed"] = Light.Failed,
        ["warn"] = Light.Attention,
        ["attention"] = Light.Attention,
        ["unknown"] = Light.Unknown,
        ["finding"] = Light.Finding,
    }.ToFrozenDictionary(StringComparer.Ordinal);

    /// <summary>
    /// Reads a tool's tray file from <paramref name="s"/> using pre-collected <paramref name="facts"/>.
    /// </summary>
    /// <param name="facts">Stat metadata for the tray file.</param>
    /// <param name="s">Readable stream positioned at the start of the tray file.</param>
    /// <param name="now">Current wall-clock time used for staleness evaluation.</param>
    /// <param name="settings">Validated tool settings supplying <c>attention_key</c> and <c>stale_after_minutes</c>.</param>
    /// <returns>The evaluated <see cref="TraySummary"/>; never throws on malformed file input.</returns>
    public static TraySummary Read(FileFacts facts, Stream s, DateTimeOffset now, TraySettings settings)
    {
        ArgumentNullException.ThrowIfNull(facts);
        ArgumentNullException.ThrowIfNull(s);
        ArgumentNullException.ThrowIfNull(settings);

        if (!facts.Exists)
        {
            return UnknownSummary("Tray file could not be read.");
        }

        if (!facts.IsRegularFile || facts.IsReparsePoint)
        {
            return UnknownSummary("Tray file is not a regular file.");
        }

        if (facts.Length < 0 || facts.Length > StreamJsonHelper.MaxFileBytes)
        {
            return UnknownSummary("Tray file exceeds the 1 MiB size limit.");
        }

        (JsonDocument? document, string? readError) = StreamJsonHelper.ReadObjectDocument(s);
        if (document is null)
        {
            return UnknownSummary(readError!);
        }

        using (document)
        {
            return EvaluateDocument(document.RootElement, now, settings);
        }
    }

    private static TraySummary EvaluateDocument(JsonElement root, DateTimeOffset now, TraySettings settings)
    {
        if (!root.TryGetProperty("format", out JsonElement formatElement)
            || !StreamJsonHelper.TryGetStrictInt32(formatElement, out int format)
            || format != SupportedFormat)
        {
            return UnknownSummary("Tray file format is unsupported or invalid.");
        }

        if (!StreamJsonHelper.TryGetRequiredString(root, "built", out string builtText)
            || !TryParseStrictRfc3339(builtText, out DateTimeOffset built))
        {
            return UnknownSummary("Tray file built timestamp is missing or invalid.");
        }

        if (!root.TryGetProperty(settings.AttentionKey, out JsonElement itemsElement)
            || itemsElement.ValueKind != JsonValueKind.Array)
        {
            return UnknownSummary("Tray file attention key is missing or not an array.");
        }

        List<TrayRow> rows = ReadItems(itemsElement);
        bool stale = (now - built) > TimeSpan.FromMinutes(settings.StaleAfterMinutes);
        if (stale)
        {
            rows.Add(new TrayRow(
                Light.Attention,
                string.Format(
                    CultureInfo.InvariantCulture,
                    "Tray state is older than {0} minutes.",
                    settings.StaleAfterMinutes),
                true));
        }

        return SummarizeRows(rows, stale);
    }

    private static List<TrayRow> ReadItems(JsonElement itemsElement)
    {
        List<TrayRow> rows = new List<TrayRow>();
        foreach (JsonElement item in itemsElement.EnumerateArray())
        {
            if (rows.Count >= MaxItems)
            {
                break;
            }

            rows.Add(ParseRow(item));
        }

        return rows;
    }

    private static TrayRow ParseRow(JsonElement item)
    {
        if (item.ValueKind != JsonValueKind.Object
            || !StreamJsonHelper.TryGetRequiredString(item, "severity", out string severity)
            || !StreamJsonHelper.TryGetRequiredString(item, "text", out string text))
        {
            return new TrayRow(Light.Unknown, "Malformed attention item.", true);
        }

        if (string.Equals(severity, "info", StringComparison.Ordinal))
        {
            return new TrayRow(null, text, false);
        }

        Light light = SeverityLights.TryGetValue(severity, out Light mapped) ? mapped : Light.Unknown;
        return new TrayRow(light, text, true, ParseCount(item));
    }

    private static int ParseCount(JsonElement item)
    {
        if (item.TryGetProperty("count", out JsonElement countElement)
            && StreamJsonHelper.TryGetStrictInt32(countElement, out int parsed)
            && parsed >= 1)
        {
            return parsed;
        }

        return 1;
    }

    private static TraySummary SummarizeRows(List<TrayRow> rows, bool stale)
    {
        int count = 0;
        Light worst = Light.Good;

        foreach (TrayRow row in rows)
        {
            if (!row.Counted)
            {
                continue;
            }

            Light rowLight = row.Light!.Value;
            if (count == 0 || rowLight.Rank() < worst.Rank())
            {
                worst = rowLight;
            }

            count = count > int.MaxValue - row.Count ? int.MaxValue : count + row.Count;
        }

        return new TraySummary(count, worst, rows, stale);
    }

    private static bool TryParseStrictRfc3339(string text, out DateTimeOffset timestamp)
    {
        if (!IsStrictRfc3339Format(text))
        {
            timestamp = default;
            return false;
        }

        return DateTimeOffset.TryParse(
            text,
            CultureInfo.InvariantCulture,
            DateTimeStyles.RoundtripKind,
            out timestamp);
    }

    // Enforces literal 'T', optional fractional digits, and explicit 'Z' or '±HH:MM' offset
    // so permissive .NET date parsing cannot silently accept non-contract timestamps.
    private static bool IsStrictRfc3339Format(string text)
    {
        if (text.Length < DateTimeTemplate.Length + 1
            || !MatchesTemplate(text.AsSpan(0, DateTimeTemplate.Length), DateTimeTemplate))
        {
            return false;
        }

        int index = DateTimeTemplate.Length;
        if (text[index] == '.')
        {
            index++;
            int fractionStart = index;
            while (index < text.Length && char.IsAsciiDigit(text[index]))
            {
                index++;
            }

            if (index == fractionStart)
            {
                return false;
            }
        }

        ReadOnlySpan<char> zone = text.AsSpan(index);
        if (zone.SequenceEqual("Z"))
        {
            return true;
        }

        return zone.Length == 6
            && (zone[0] == '+' || zone[0] == '-')
            && MatchesTemplate(zone[1..], OffsetTemplate);
    }

    private static bool MatchesTemplate(ReadOnlySpan<char> span, string template)
    {
        for (int i = 0; i < template.Length; i++)
        {
            char expected = template[i];
            bool matched = expected == '0' ? char.IsAsciiDigit(span[i]) : span[i] == expected;
            if (!matched)
            {
                return false;
            }
        }

        return true;
    }

    private static TraySummary UnknownSummary(string reason)
    {
        return new TraySummary(1, Light.Unknown, [new TrayRow(Light.Unknown, reason, true)], false);
    }
}
