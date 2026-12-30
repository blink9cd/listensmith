using System;
using Xunit;

namespace WindowsAdapter.Core.Tests;

public sealed class SessionEngineEdgeTests
{
    private static readonly DateTimeOffset BaseTime = new(2025, 1, 1, 0, 0, 0, TimeSpan.Zero);

    [Fact]
    public void HandleSnapshot_InitialLongPauseDoesNotSkipPieceOne()
    {
        int seq = 0;
        var engine = new SessionEngine(
            "Spotify",
            () => new Guid(0, 0, 0, 0, 0, 0, 0, 0, 0, 0, (byte)++seq));
        DateTimeOffset t = BaseTime;

        // Track is first observed paused for >= 1800s before playback begins.
        SessionEngineResult paused = engine.HandleSnapshot(
            MakeSnapshot(PlaybackState.Paused, 0.0, t));
        Assert.Null(paused.ClosedPlay);
        Assert.NotNull(paused.NowPlaying);

        DateTimeOffset playStart = t.AddSeconds(SessionEngine.PauseSplitSeconds + 60);
        SessionEngineResult resumed = engine.HandleSnapshot(
            MakeSnapshot(PlaybackState.Playing, 0.0, playStart));
        Assert.Null(resumed.ClosedPlay);
        Assert.NotNull(resumed.NowPlaying);
        Assert.Equal(PlaybackState.Playing, resumed.NowPlaying!.State);

        SessionEngineResult finished = engine.Shutdown(playStart.AddSeconds(30));
        Assert.NotNull(finished.ClosedPlay);
        Assert.Equal(1, finished.ClosedPlay!.Piece);
        Assert.Equal(playStart.ToUnixTimeSeconds(), finished.ClosedPlay.ListenedAtUnix);
        Assert.Equal(30, finished.ClosedPlay.DurationPlayedSeconds);
    }

    private static SmtcSnapshot MakeSnapshot(
        PlaybackState state,
        double pos,
        DateTimeOffset observed) => new(
            AppId: "Spotify.exe",
            MediaKind: MediaKind.Music,
            State: state,
            Title: "Track",
            Artist: "Artist",
            AlbumTitle: "Album",
            AlbumArtist: string.Empty,
            TrackNumber: 1,
            AlbumTrackCount: 10,
            Genre: "Rock",
            PositionSeconds: pos,
            DurationSeconds: 200.0,
            PlaybackRate: 1.0,
            LastUpdatedAt: observed,
            ObservedAt: observed);
}
