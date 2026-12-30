using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;

namespace WindowsAdapter.Core;

/// <summary>
/// Point-in-time operational status snapshot persisted for diagnostics and tray UI inspection.
/// </summary>
/// <param name="Running">Whether the adapter loop is currently running.</param>
/// <param name="Pid">Operating system process ID of the adapter.</param>
/// <param name="Version">Adapter version string.</param>
/// <param name="StartedAt">Unix timestamp in seconds when the adapter started.</param>
/// <param name="UpdatedAt">Unix timestamp in seconds when this status snapshot was produced.</param>
/// <param name="QueueDepth">Number of pending payloads waiting in the local queue.</param>
/// <param name="RefusedCount">Number of refused payloads currently stored in <c>refused/</c>.</param>
/// <param name="ActivePlayers">Currently active allowed media players.</param>
/// <param name="UnknownPlayers">Unclassified media players observed by the adapter.</param>
/// <param name="LastStoreOkAt">Unix timestamp in seconds of the most recent successful store submission, or <see langword="null"/>.</param>
/// <param name="LastRelayOkAt">Unix timestamp in seconds of the most recent successful relay update, or <see langword="null"/>.</param>
/// <param name="LastError">Most recent error message, or <see langword="null"/>.</param>
internal sealed record StatusSnapshot(
    bool Running,
    int Pid,
    string Version,
    long StartedAt,
    long UpdatedAt,
    int QueueDepth,
    int RefusedCount,
    IReadOnlyList<ActivePlayerEntry> ActivePlayers,
    IReadOnlyList<UnknownPlayerEntry> UnknownPlayers,
    long? LastStoreOkAt,
    long? LastRelayOkAt,
    string? LastError);

/// <summary>
/// Atomically persists <see cref="StatusSnapshot"/> JSON files under <c>&lt;dataDir&gt;/state/status.json</c>.
/// </summary>
internal static class StatusStore
{
    /// <summary>
    /// Writes <paramref name="snapshot"/> as snake_case JSON atomically to <c>&lt;dataDir&gt;/state/status.json</c>.
    /// </summary>
    /// <param name="dataDir">Adapter data directory.</param>
    /// <param name="snapshot">Status snapshot to persist.</param>
    public static void WriteAtomic(string dataDir, StatusSnapshot snapshot)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(dataDir);
        ArgumentNullException.ThrowIfNull(snapshot);

        string stateDir = Path.Combine(dataDir, "state");
        Directory.CreateDirectory(stateDir);

        string targetPath = Path.Combine(stateDir, "status.json");
        string tempPath = Path.Combine(stateDir, $".status.json.{Guid.NewGuid():N}.tmp");
        try
        {
            byte[] payload = SerializeSnapshot(snapshot);
            File.WriteAllBytes(tempPath, payload);
            File.Move(tempPath, targetPath, overwrite: true);
        }
        catch
        {
            PathSafety.TryDeleteFile(tempPath);
            throw;
        }
    }

    private static byte[] SerializeSnapshot(StatusSnapshot snapshot)
    {
        using MemoryStream buffer = new();
        using (Utf8JsonWriter writer = new(buffer, new JsonWriterOptions { Indented = true }))
        {
            writer.WriteStartObject();
            writer.WriteBoolean("running", snapshot.Running);
            writer.WriteNumber("pid", snapshot.Pid);
            writer.WriteString("version", snapshot.Version);
            writer.WriteNumber("started_at", snapshot.StartedAt);
            writer.WriteNumber("updated_at", snapshot.UpdatedAt);
            writer.WriteNumber("queue_depth", snapshot.QueueDepth);
            writer.WriteNumber("refused_count", snapshot.RefusedCount);

            WriteActivePlayers(writer, snapshot.ActivePlayers);
            WriteUnknownPlayers(writer, snapshot.UnknownPlayers);

            WriteNullableInt64(writer, "last_store_ok_at", snapshot.LastStoreOkAt);
            WriteNullableInt64(writer, "last_relay_ok_at", snapshot.LastRelayOkAt);
            writer.WriteString("last_error", snapshot.LastError);
            writer.WriteEndObject();
        }

        return buffer.ToArray();
    }

    private static void WriteActivePlayers(Utf8JsonWriter writer, IReadOnlyList<ActivePlayerEntry> players)
    {
        writer.WriteStartArray("active_players");
        foreach (ActivePlayerEntry player in players)
        {
            writer.WriteStartObject();
            writer.WriteString("app_id", player.AppId);
            writer.WriteString("name", player.Name);
            writer.WriteString("state", player.State);
            writer.WriteEndObject();
        }

        writer.WriteEndArray();
    }

    private static void WriteUnknownPlayers(Utf8JsonWriter writer, IReadOnlyList<UnknownPlayerEntry> players)
    {
        writer.WriteStartArray("unknown_players");
        foreach (UnknownPlayerEntry player in players)
        {
            writer.WriteStartObject();
            writer.WriteString("app_id", player.AppId);
            writer.WriteNumber("first_seen_at", player.FirstSeenAt);
            writer.WriteNumber("last_seen_at", player.LastSeenAt);
            writer.WriteString("sample_title", player.SampleTitle);
            writer.WriteString("sample_artist", player.SampleArtist);
            writer.WriteEndObject();
        }

        writer.WriteEndArray();
    }

    private static void WriteNullableInt64(Utf8JsonWriter writer, string propertyName, long? value)
    {
        if (value.HasValue)
        {
            writer.WriteNumber(propertyName, value.Value);
        }
        else
        {
            writer.WriteNull(propertyName);
        }
    }
}
