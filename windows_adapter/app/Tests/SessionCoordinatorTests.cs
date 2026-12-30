using System;
using System.Globalization;
using Xunit;

namespace WindowsAdapter.Core.Tests;

public sealed class SessionCoordinatorTests
{
    private static readonly DateTimeOffset BaseTime = new(2025, 1, 1, 0, 0, 0, TimeSpan.Zero);

    [Fact]
    public void Constructor_AndMethods_ThrowOnNullArguments()
    {
        AdapterConfig config = MakeConfig();
        Assert.Throws<ArgumentNullException>(() => new SessionCoordinator(null!, Guid.NewGuid));
        Assert.Throws<ArgumentNullException>(() => new SessionCoordinator(config, null!));

        SessionCoordinator coordinator = new(config, Guid.NewGuid);
        Assert.Throws<ArgumentNullException>(() => coordinator.HandleSnapshot(null!));
        Assert.Throws<ArgumentNullException>(() => coordinator.ReloadConfig(null!, BaseTime));
    }

    [Fact]
    public void HandleSnapshot_TracksIndependentAllowlistedPlayersConcurrently()
    {
        int seq = 0;
        SessionCoordinator coordinator = new(MakeConfig(), () => new Guid(0, 0, 0, 0, 0, 0, 0, 0, 0, 0, (byte)++seq));

        CoordinatorOutput spotifyStart = coordinator.HandleSnapshot(MakeSnapshot("Spotify.exe", "Song A", "Artist A", observed: BaseTime));
        CoordinatorOutput foobarStart = coordinator.HandleSnapshot(MakeSnapshot("foobar2000.exe", "Song B", "Artist B", observed: BaseTime.AddSeconds(1)));

        Assert.True(spotifyStart.StatusChanged);
        Assert.Single(spotifyStart.NowPlayingEvents);
        Assert.True(foobarStart.StatusChanged);
        Assert.Single(foobarStart.NowPlayingEvents);
        Assert.Equal(2, coordinator.ActivePlayers.Count);
        Assert.Equal("foobar2000.exe", coordinator.ActivePlayers[0].AppId);
        Assert.Equal("Spotify.exe", coordinator.ActivePlayers[1].AppId);

        // Ignored player produces no events and does not appear in ActivePlayers or UnknownPlayers
        CoordinatorOutput ignored = coordinator.HandleSnapshot(MakeSnapshot("chrome.exe", "Video", "Channel", observed: BaseTime.AddSeconds(2)));
        Assert.False(ignored.StatusChanged);
        Assert.Empty(ignored.ClosedPlays);
        Assert.Empty(ignored.NowPlayingEvents);
        Assert.Empty(coordinator.UnknownPlayers);

        // Progress update on existing playing engine: no status change, no now-playing event
        CoordinatorOutput progress = coordinator.HandleSnapshot(
            MakeSnapshot("Spotify.exe", "Song A", "Artist A", state: PlaybackState.Playing, observed: BaseTime.AddSeconds(5)));
        Assert.False(progress.StatusChanged);
        Assert.Empty(progress.ClosedPlays);
        Assert.Empty(progress.NowPlayingEvents);

        // Track switch on existing engine emits ClosedPlay and NowPlayingEvent
        CoordinatorOutput trackSwitch = coordinator.HandleSnapshot(
            MakeSnapshot("Spotify.exe", "Song A2", "Artist A", state: PlaybackState.Playing, observed: BaseTime.AddSeconds(10)));
        Assert.False(trackSwitch.StatusChanged);
        Assert.Single(trackSwitch.ClosedPlays);
        Assert.Single(trackSwitch.NowPlayingEvents);

        // State transitions on existing engines cover paused/buffering/stopped formatting in ActivePlayers
        CoordinatorOutput paused = coordinator.HandleSnapshot(
            MakeSnapshot("Spotify.exe", "Song A2", "Artist A", state: PlaybackState.Paused, observed: BaseTime.AddSeconds(12)));
        Assert.True(paused.StatusChanged);
        Assert.Contains(coordinator.ActivePlayers, p => p.AppId == "Spotify.exe" && p.State == "paused");

        CoordinatorOutput buffering = coordinator.HandleSnapshot(
            MakeSnapshot("Spotify.exe", "Song A2", "Artist A", state: PlaybackState.Buffering, observed: BaseTime.AddSeconds(13)));
        Assert.True(buffering.StatusChanged);
        Assert.Contains(coordinator.ActivePlayers, p => p.AppId == "Spotify.exe" && p.State == "buffering");

        // Resume Spotify so both players emit heartbeats on Tick
        coordinator.HandleSnapshot(
            MakeSnapshot("Spotify.exe", "Song A2", "Artist A", state: PlaybackState.Playing, observed: BaseTime.AddSeconds(14)));

        // Tick at +50s emits heartbeats for both active players
        CoordinatorOutput tick = coordinator.Tick(BaseTime.AddSeconds(50));
        Assert.Equal(2, tick.NowPlayingEvents.Count);
        Assert.False(tick.StatusChanged);

        // Shutdown closes both players and emits Stopped for each
        CoordinatorOutput shutdown = coordinator.Shutdown(BaseTime.AddSeconds(55));
        Assert.Equal(2, shutdown.ClosedPlays.Count);
        Assert.Equal(2, shutdown.NowPlayingEvents.Count);
        Assert.True(shutdown.StatusChanged);
        Assert.All(shutdown.NowPlayingEvents, evt => Assert.Equal(PlaybackState.Stopped, evt.State));
        Assert.All(coordinator.ActivePlayers, p => Assert.Equal("stopped", p.State));

        // Second shutdown when all stopped has StatusChanged == false
        CoordinatorOutput secondShutdown = coordinator.Shutdown(BaseTime.AddSeconds(60));
        Assert.Empty(secondShutdown.ClosedPlays);
        Assert.Empty(secondShutdown.NowPlayingEvents);
        Assert.False(secondShutdown.StatusChanged);
    }

    [Fact]
    public void HandleSnapshot_RecordsUnknownPlayersOnPlayingAndEvictsOldestAtCap()
    {
        SessionCoordinator coordinator = new(MakeConfig(), Guid.NewGuid);

        // Non-playing unknown player is ignored
        CoordinatorOutput pausedUnknown = coordinator.HandleSnapshot(
            MakeSnapshot("Mystery.exe", "Song", "Artist", state: PlaybackState.Paused, observed: BaseTime));
        Assert.False(pausedUnknown.StatusChanged);
        Assert.Empty(coordinator.UnknownPlayers);

        // Blank AppId unknown player is ignored
        CoordinatorOutput blankApp = coordinator.HandleSnapshot(
            MakeSnapshot("   ", "Song", "Artist", state: PlaybackState.Playing, observed: BaseTime));
        Assert.False(blankApp.StatusChanged);
        Assert.Empty(coordinator.UnknownPlayers);

        // Record 50 distinct unknown players
        for (int i = 0; i < SessionCoordinator.MaxUnknownPlayers; i++)
        {
            string appId = string.Format(CultureInfo.InvariantCulture, "Unknown{0:D2}.exe", i);
            CoordinatorOutput res = coordinator.HandleSnapshot(
                MakeSnapshot(appId, $"Title {i}", $"Artist {i}", state: PlaybackState.Playing, observed: BaseTime.AddSeconds(i)));
            Assert.True(res.StatusChanged);
        }

        Assert.Equal(SessionCoordinator.MaxUnknownPlayers, coordinator.UnknownPlayers.Count);

        // Update Unknown00 with blank metadata -> preserves sample title/artist and refreshes LastSeenAt
        coordinator.HandleSnapshot(
            MakeSnapshot("Unknown00.exe", "   ", string.Empty, state: PlaybackState.Playing, observed: BaseTime.AddSeconds(100)));

        // Adding 51st unknown player evicts Unknown01 (now the oldest LastSeenAt == BaseTime + 1s)
        coordinator.HandleSnapshot(
            MakeSnapshot("Unknown50.exe", "Title 50", "Artist 50", state: PlaybackState.Playing, observed: BaseTime.AddSeconds(101)));

        Assert.Equal(SessionCoordinator.MaxUnknownPlayers, coordinator.UnknownPlayers.Count);
        Assert.DoesNotContain(coordinator.UnknownPlayers, u => u.AppId == "Unknown01.exe");
        UnknownPlayerEntry refreshed = Assert.Single(coordinator.UnknownPlayers, u => u.AppId == "Unknown00.exe");
        Assert.Equal(BaseTime.ToUnixTimeSeconds(), refreshed.FirstSeenAt);
        Assert.Equal(BaseTime.AddSeconds(100).ToUnixTimeSeconds(), refreshed.LastSeenAt);
        Assert.Equal("Title 0", refreshed.SampleTitle);
        Assert.Equal("Artist 0", refreshed.SampleArtist);
    }

    [Fact]
    public void ReloadConfig_DropsNewlyIgnoredPlayerWithoutClosingAndUpdatesDisplayName()
    {
        SessionCoordinator coordinator = new(MakeConfig(), Guid.NewGuid);

        coordinator.HandleSnapshot(MakeSnapshot("Spotify.exe", "Song A", "Artist A", observed: BaseTime));
        coordinator.HandleSnapshot(MakeSnapshot("foobar2000.exe", "Song B", "Artist B", observed: BaseTime));
        coordinator.HandleSnapshot(MakeSnapshot("Mystery.exe", "Song C", "Artist C", observed: BaseTime));

        // Reload: ignore Spotify, rename foobar2000, allow Mystery
        AdapterConfig updated = MakeConfig(
            allowed:
            [
                new PlayerRule("foobar2000.exe", "Foobar Custom"),
                new PlayerRule("Mystery.exe", "Mystery Player"),
            ],
            ignored: ["Spotify.exe"]);

        CoordinatorOutput reload = coordinator.ReloadConfig(updated, BaseTime.AddSeconds(15));

        Assert.True(reload.StatusChanged);
        Assert.Empty(reload.ClosedPlays);
        NowPlayingEvent stopped = Assert.Single(reload.NowPlayingEvents);
        Assert.Equal("Spotify", stopped.MediaPlayer);
        Assert.Equal(PlaybackState.Stopped, stopped.State);

        ActivePlayerEntry remaining = Assert.Single(coordinator.ActivePlayers);
        Assert.Equal("foobar2000.exe", remaining.AppId);
        Assert.Equal("Foobar Custom", remaining.Name);
        Assert.Empty(coordinator.UnknownPlayers);

        // Reloading identical config again makes no changes
        CoordinatorOutput noopReload = coordinator.ReloadConfig(updated, BaseTime.AddSeconds(20));
        Assert.False(noopReload.StatusChanged);
        Assert.Empty(noopReload.NowPlayingEvents);
    }

    [Fact]
    public void HandleSnapshot_BlankStoppedSnapshotFromRemovedSessionClosesActivePlayer()
    {
        SessionCoordinator coordinator = new(MakeConfig(), Guid.NewGuid);

        coordinator.HandleSnapshot(MakeSnapshot("Spotify.exe", "Song A", "Artist A", observed: BaseTime));

        SmtcSnapshot removedSessionStop = new(
            AppId: "Spotify.exe",
            MediaKind: MediaKind.Unknown,
            State: PlaybackState.Stopped,
            Title: string.Empty,
            Artist: string.Empty,
            AlbumTitle: string.Empty,
            AlbumArtist: string.Empty,
            TrackNumber: 0,
            AlbumTrackCount: 0,
            Genre: null,
            PositionSeconds: 0.0,
            DurationSeconds: 0.0,
            PlaybackRate: 1.0,
            LastUpdatedAt: BaseTime.AddSeconds(25),
            ObservedAt: BaseTime.AddSeconds(25));

        CoordinatorOutput output = coordinator.HandleSnapshot(removedSessionStop);

        Assert.True(output.StatusChanged);
        ClosedPlay closed = Assert.Single(output.ClosedPlays);
        Assert.Equal("Song A", closed.Track.Title);
        Assert.Equal(25, closed.DurationPlayedSeconds);
        NowPlayingEvent stopped = Assert.Single(output.NowPlayingEvents);
        Assert.Equal(PlaybackState.Stopped, stopped.State);
        Assert.Contains(coordinator.ActivePlayers, p => p.AppId == "Spotify.exe" && p.State == "stopped");
    }

    private static AdapterConfig MakeConfig(PlayerRule[]? allowed = null, string[]? ignored = null)
    {
        AdapterConfig defaults = AdapterConfigLoader.Defaults("home");
        return defaults with
        {
            AllowedPlayers = allowed ?? [],
            IgnoredPlayers = ignored ?? [],
        };
    }

    private static SmtcSnapshot MakeSnapshot(
        string appId,
        string title,
        string artist,
        PlaybackState state = PlaybackState.Playing,
        DateTimeOffset? observed = null)
    {
        DateTimeOffset obs = observed ?? BaseTime;
        return new SmtcSnapshot(
            AppId: appId,
            MediaKind: MediaKind.Music,
            State: state,
            Title: title,
            Artist: artist,
            AlbumTitle: "Album",
            AlbumArtist: string.Empty,
            TrackNumber: 1,
            AlbumTrackCount: 10,
            Genre: "Rock",
            PositionSeconds: 0.0,
            DurationSeconds: 200.0,
            PlaybackRate: 1.0,
            LastUpdatedAt: obs,
            ObservedAt: obs);
    }
}
