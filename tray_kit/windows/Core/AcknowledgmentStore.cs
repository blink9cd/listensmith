using System;
using System.Collections.Frozen;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Text.Json;

namespace TrayKit.Core;

/// <summary>
/// Immutable store of acknowledged problem rows, keyed by steady-cause text.
/// </summary>
public sealed class AcknowledgmentStore
{
    private const int SupportedFormat = 1;

    private static readonly FrozenDictionary<string, Light> StoredNameToLight = new Dictionary<string, Light>(StringComparer.Ordinal)
    {
        ["failed"] = Light.Failed,
        ["attention"] = Light.Attention,
        ["unknown"] = Light.Unknown,
        ["finding"] = Light.Finding,
    }.ToFrozenDictionary(StringComparer.Ordinal);

    private static readonly FrozenDictionary<Light, string> LightToStoredName = new Dictionary<Light, string>
    {
        [Light.Failed] = "failed",
        [Light.Attention] = "attention",
        [Light.Unknown] = "unknown",
        [Light.Finding] = "finding",
    }.ToFrozenDictionary();

    private readonly Dictionary<string, Light> entries;

    private AcknowledgmentStore(Dictionary<string, Light> entries)
    {
        this.entries = entries;
    }

    /// <summary>
    /// Gets an empty <see cref="AcknowledgmentStore"/> with no acknowledged entries.
    /// </summary>
    public static AcknowledgmentStore Empty { get; } = new AcknowledgmentStore(new Dictionary<string, Light>(StringComparer.Ordinal));

    /// <summary>
    /// Gets the acknowledged entries keyed by <see cref="CauseSteady.Normalize"/> text.
    /// </summary>
    public IReadOnlyDictionary<string, Light> Entries => entries;

    /// <summary>
    /// Parses a format-1 <c>acknowledged.json</c> payload. On any malformed JSON, unsupported format,
    /// or invalid entry, fails open and returns <see cref="Empty"/> so problems are never silently hidden.
    /// </summary>
    /// <param name="json">The JSON payload to parse.</param>
    /// <returns>The parsed <see cref="AcknowledgmentStore"/>, or <see cref="Empty"/> on any defect.</returns>
    public static AcknowledgmentStore ParseJson(string json)
    {
        ArgumentNullException.ThrowIfNull(json);

        JsonDocument document;
        try
        {
            document = JsonDocument.Parse(json);
        }
        catch (JsonException)
        {
            return Empty;
        }

        using (document)
        {
            return ParseDocument(document.RootElement);
        }
    }

    /// <summary>
    /// Serializes this store to deterministic UTF-8 JSON (format 1, entries sorted by key).
    /// </summary>
    /// <returns>The JSON representation of this store.</returns>
    public string ToJson()
    {
        List<AcknowledgedEntry> sorted = new List<AcknowledgedEntry>(entries.Count);
        foreach (KeyValuePair<string, Light> pair in entries)
        {
            sorted.Add(new AcknowledgedEntry(pair.Key, pair.Value));
        }

        sorted.Sort((left, right) => string.CompareOrdinal(left.Key, right.Key));

        using MemoryStream stream = new MemoryStream();
        using (Utf8JsonWriter writer = new Utf8JsonWriter(stream))
        {
            writer.WriteStartObject();
            writer.WriteNumber("format", SupportedFormat);
            writer.WriteStartArray("entries");
            foreach (AcknowledgedEntry entry in sorted)
            {
                writer.WriteStartObject();
                writer.WriteString("key", entry.Key);
                writer.WriteString("light", LightToStoredName[entry.Light]);
                writer.WriteEndObject();
            }

            writer.WriteEndArray();
            writer.WriteEndObject();
        }

        return Encoding.UTF8.GetString(stream.ToArray());
    }

    /// <summary>
    /// Returns <see langword="true"/> when <paramref name="row"/> is suppressed by an entry in this store.
    /// </summary>
    /// <param name="row">The tray row to evaluate.</param>
    /// <returns>
    /// <see langword="true"/> if <paramref name="row"/> is a countable problem row whose steady key is
    /// acknowledged and whose current light is not strictly worse (with <see cref="Light.Unknown"/>
    /// remaining suppressed once acknowledged); otherwise <see langword="false"/>.
    /// </returns>
    public bool Suppresses(TrayRow row)
    {
        ArgumentNullException.ThrowIfNull(row);

        if (!IsProblemRow(row, out Light rowLight))
        {
            return false;
        }

        string key = CauseSteady.Normalize(row.Text);
        if (!entries.TryGetValue(key, out Light ackedLight))
        {
            return false;
        }

        if (rowLight == Light.Unknown)
        {
            return true;
        }

        return rowLight.Rank() >= ackedLight.Rank();
    }

    /// <summary>
    /// Returns a store with <paramref name="row"/> acknowledged at its current light, or this store
    /// unchanged when <paramref name="row"/> is not a countable problem row.
    /// </summary>
    /// <param name="row">The row to acknowledge.</param>
    /// <returns>An updated <see cref="AcknowledgmentStore"/>.</returns>
    public AcknowledgmentStore Acknowledge(TrayRow row)
    {
        ArgumentNullException.ThrowIfNull(row);

        if (!IsProblemRow(row, out Light rowLight))
        {
            return this;
        }

        string key = CauseSteady.Normalize(row.Text);
        if (key.Length == 0)
        {
            return this;
        }

        Dictionary<string, Light> next = new Dictionary<string, Light>(entries, StringComparer.Ordinal)
        {
            [key] = rowLight,
        };
        return new AcknowledgmentStore(next);
    }

    /// <summary>
    /// Returns a store with all countable problem rows in <paramref name="rows"/> acknowledged.
    /// </summary>
    /// <param name="rows">The rows to acknowledge.</param>
    /// <returns>An updated <see cref="AcknowledgmentStore"/>.</returns>
    public AcknowledgmentStore AcknowledgeAll(IEnumerable<TrayRow> rows)
    {
        ArgumentNullException.ThrowIfNull(rows);

        AcknowledgmentStore current = this;
        foreach (TrayRow row in rows)
        {
            current = current.Acknowledge(row);
        }

        return current;
    }

    /// <summary>
    /// Returns a store with <paramref name="key"/> removed, or this store unchanged if absent.
    /// </summary>
    /// <param name="key">The normalized steady-cause key to remove.</param>
    /// <returns>An updated <see cref="AcknowledgmentStore"/>.</returns>
    public AcknowledgmentStore Undo(string key)
    {
        ArgumentNullException.ThrowIfNull(key);

        if (!entries.ContainsKey(key))
        {
            return this;
        }

        if (entries.Count == 1)
        {
            return Empty;
        }

        Dictionary<string, Light> next = new Dictionary<string, Light>(entries, StringComparer.Ordinal);
        next.Remove(key);
        return new AcknowledgmentStore(next);
    }

    /// <summary>
    /// Returns an empty <see cref="AcknowledgmentStore"/>.
    /// </summary>
    /// <returns><see cref="Empty"/>.</returns>
    public AcknowledgmentStore UndoAll() => entries.Count == 0 ? this : Empty;

    /// <summary>
    /// Drops entries that have recovered or worsened in <paramref name="rows"/>.
    /// </summary>
    /// <param name="rows">The latest tray rows.</param>
    /// <param name="readable">
    /// <see langword="true"/> when the tray file was freshly and validly read; <see langword="false"/>
    /// preserves all existing acknowledgments unchanged.
    /// </param>
    /// <returns>The reconciled <see cref="AcknowledgmentStore"/>.</returns>
    public AcknowledgmentStore Reconcile(IReadOnlyList<TrayRow> rows, bool readable)
    {
        ArgumentNullException.ThrowIfNull(rows);

        if (!readable)
        {
            return this;
        }

        Dictionary<string, Light> kept = new Dictionary<string, Light>(StringComparer.Ordinal);
        foreach (TrayRow row in rows)
        {
            if (Suppresses(row))
            {
                string key = CauseSteady.Normalize(row.Text);
                kept[key] = entries[key];
            }
        }

        if (kept.Count == 0)
        {
            return Empty;
        }

        if (kept.Count == entries.Count)
        {
            return this;
        }

        return new AcknowledgmentStore(kept);
    }

    /// <summary>
    /// Compares this store's entries with <paramref name="other"/> by value.
    /// </summary>
    /// <param name="other">The store to compare against.</param>
    /// <returns><see langword="true"/> when both stores hold the same keys and lights; otherwise <see langword="false"/>.</returns>
    public bool ContentEquals(AcknowledgmentStore other)
    {
        ArgumentNullException.ThrowIfNull(other);

        if (entries.Count != other.entries.Count)
        {
            return false;
        }

        foreach (KeyValuePair<string, Light> pair in entries)
        {
            if (!other.entries.TryGetValue(pair.Key, out Light otherLight) || otherLight != pair.Value)
            {
                return false;
            }
        }

        return true;
    }

    private static AcknowledgmentStore ParseDocument(JsonElement root)
    {
        if (root.ValueKind != JsonValueKind.Object
            || !root.TryGetProperty("format", out JsonElement formatElement)
            || !StreamJsonHelper.TryGetStrictInt32(formatElement, out int format)
            || format != SupportedFormat
            || !root.TryGetProperty("entries", out JsonElement entriesElement)
            || entriesElement.ValueKind != JsonValueKind.Array)
        {
            return Empty;
        }

        Dictionary<string, Light> parsed = new Dictionary<string, Light>(StringComparer.Ordinal);
        foreach (JsonElement item in entriesElement.EnumerateArray())
        {
            if (item.ValueKind != JsonValueKind.Object
                || !StreamJsonHelper.TryGetRequiredString(item, "key", out string key)
                || string.IsNullOrWhiteSpace(key)
                || !StreamJsonHelper.TryGetRequiredString(item, "light", out string lightName)
                || !StoredNameToLight.TryGetValue(lightName, out Light light))
            {
                return Empty;
            }

            parsed[key] = light;
        }

        return parsed.Count == 0 ? Empty : new AcknowledgmentStore(parsed);
    }

    private static bool IsProblemRow(TrayRow row, out Light light)
    {
        if (row.Counted && row.Light is Light value && value is not (Light.Good or Light.Off))
        {
            light = value;
            return true;
        }

        light = default;
        return false;
    }
}
