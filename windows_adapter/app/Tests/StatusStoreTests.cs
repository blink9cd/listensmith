using System;
using System.IO;
using System.Text.Json;
using Xunit;

namespace WindowsAdapter.Core.Tests;

public sealed class StatusStoreTests : IDisposable
{
    private readonly string tempDir;

    public StatusStoreTests()
    {
        tempDir = Path.Combine(Path.GetTempPath(), $"listensmith-status-tests-{Guid.NewGuid():N}");
        Directory.CreateDirectory(tempDir);
    }

    public void Dispose()
    {
        if (Directory.Exists(tempDir))
        {
            Directory.Delete(tempDir, recursive: true);
        }
    }

    [Fact]
    public void WriteAtomic_ValidatesArguments()
    {
        StatusSnapshot snapshot = CreateSnapshot(null, null, null);

        Assert.ThrowsAny<ArgumentException>(() => StatusStore.WriteAtomic(" ", snapshot));
        Assert.Throws<ArgumentNullException>(() => StatusStore.WriteAtomic(tempDir, null!));
    }

    [Fact]
    public void WriteAtomic_WritesFullSnakeCaseJsonAndLeavesNoTempFiles()
    {
        StatusSnapshot snapshot = CreateSnapshot(
            lastStoreOkAt: 1700000100,
            lastRelayOkAt: 1700000200,
            lastError: "relay timeout");

        StatusStore.WriteAtomic(tempDir, snapshot);

        string stateDir = Path.Combine(tempDir, "state");
        string statusPath = Path.Combine(stateDir, "status.json");
        Assert.True(File.Exists(statusPath));
        Assert.Empty(Directory.GetFiles(stateDir, "*.tmp"));

        using JsonDocument doc = JsonDocument.Parse(File.ReadAllText(statusPath));
        JsonElement root = doc.RootElement;
        Assert.True(root.GetProperty("running").GetBoolean());
        Assert.Equal(4242, root.GetProperty("pid").GetInt32());
        Assert.Equal("0.2.0", root.GetProperty("version").GetString());
        Assert.Equal(1700000000, root.GetProperty("started_at").GetInt64());
        Assert.Equal(1700000250, root.GetProperty("updated_at").GetInt64());
        Assert.Equal(3, root.GetProperty("queue_depth").GetInt32());
        Assert.Equal(1, root.GetProperty("refused_count").GetInt32());
        Assert.Equal(1700000100, root.GetProperty("last_store_ok_at").GetInt64());
        Assert.Equal(1700000200, root.GetProperty("last_relay_ok_at").GetInt64());
        Assert.Equal("relay timeout", root.GetProperty("last_error").GetString());

        JsonElement active = root.GetProperty("active_players");
        Assert.Equal(1, active.GetArrayLength());
        Assert.Equal("Spotify.exe", active[0].GetProperty("app_id").GetString());
        Assert.Equal("Spotify", active[0].GetProperty("name").GetString());
        Assert.Equal("Playing", active[0].GetProperty("state").GetString());

        JsonElement unknown = root.GetProperty("unknown_players");
        Assert.Equal(1, unknown.GetArrayLength());
        Assert.Equal("Mystery.exe", unknown[0].GetProperty("app_id").GetString());
        Assert.Equal(1700000010, unknown[0].GetProperty("first_seen_at").GetInt64());
        Assert.Equal(1700000020, unknown[0].GetProperty("last_seen_at").GetInt64());
        Assert.Equal("Track", unknown[0].GetProperty("sample_title").GetString());
        Assert.Equal("Artist", unknown[0].GetProperty("sample_artist").GetString());
    }

    [Fact]
    public void WriteAtomic_WritesNullOptionalFieldsAndOverwritesExistingStatus()
    {
        StatusStore.WriteAtomic(tempDir, CreateSnapshot(1700000100, 1700000200, "old error"));
        StatusStore.WriteAtomic(tempDir, CreateSnapshot(null, null, null));

        string statusPath = Path.Combine(tempDir, "state", "status.json");
        using JsonDocument doc = JsonDocument.Parse(File.ReadAllText(statusPath));
        JsonElement root = doc.RootElement;
        Assert.Equal(JsonValueKind.Null, root.GetProperty("last_store_ok_at").ValueKind);
        Assert.Equal(JsonValueKind.Null, root.GetProperty("last_relay_ok_at").ValueKind);
        Assert.Equal(JsonValueKind.Null, root.GetProperty("last_error").ValueKind);
    }

    [Fact]
    public void WriteAtomic_CleansUpTempFileWhenTargetIsDirectory()
    {
        string stateDir = Path.Combine(tempDir, "state");
        Directory.CreateDirectory(Path.Combine(stateDir, "status.json"));

        Assert.ThrowsAny<Exception>(() => StatusStore.WriteAtomic(tempDir, CreateSnapshot(null, null, null)));
        Assert.Empty(Directory.GetFiles(stateDir, "*.tmp"));
    }

    private static StatusSnapshot CreateSnapshot(long? lastStoreOkAt, long? lastRelayOkAt, string? lastError)
    {
        return new StatusSnapshot(
            Running: true,
            Pid: 4242,
            Version: "0.2.0",
            StartedAt: 1700000000,
            UpdatedAt: 1700000250,
            QueueDepth: 3,
            RefusedCount: 1,
            ActivePlayers: [new ActivePlayerEntry("Spotify.exe", "Spotify", "Playing")],
            UnknownPlayers: [new UnknownPlayerEntry("Mystery.exe", 1700000010, 1700000020, "Track", "Artist")],
            LastStoreOkAt: lastStoreOkAt,
            LastRelayOkAt: lastRelayOkAt,
            LastError: lastError);
    }
}
