using System;
using Xunit;

namespace WindowsAdapter.Core.Tests;

public sealed class SessionEngineTests
{
    private static readonly DateTimeOffset BaseTime = new(2025, 1, 1, 0, 0, 0, TimeSpan.Zero);

    [Fact]
    public void Constructor_ThrowsOnInvalidArguments()
    {
        Assert.Throws<ArgumentException>(() => new SessionEngine(string.Empty, Guid.NewGuid));
        Assert.Throws<ArgumentException>(() => new SessionEngine("   ", Guid.NewGuid));
        Assert.Throws<ArgumentNullException>(() => new SessionEngine("Spotify", null!));
    }

    [Fact]
    public void HandleSnapshot_ThrowsOnNullSnapshot()
    {
        SessionEngine engine = CreateEngine();

        Assert.Throws<ArgumentNullException>(() => engine.HandleSnapshot(null!));
    }

    [Fact]
    public void HandleSnapshot_IgnoresBlankTitleOrArtistWithoutCorruptingActivePlay()
    {
        SessionEngine engine = CreateEngine();
        SmtcSnapshot playing = MakeSnapshot(state: PlaybackState.Playing, pos: 0, observed: BaseTime);

        SessionEngineResult first = engine.HandleSnapshot(playing);
        Assert.Null(first.ClosedPlay);
        Assert.NotNull(first.NowPlaying);

        SessionEngineResult blankTitle = engine.HandleSnapshot(
            MakeSnapshot(state: PlaybackState.Playing, title: "   ", artist: "Artist", pos: 5, observed: BaseTime.AddSeconds(5)));
        SessionEngineResult blankArtist = engine.HandleSnapshot(
            MakeSnapshot(state: PlaybackState.Playing, title: "Track", artist: string.Empty, pos: 6, observed: BaseTime.AddSeconds(6)));

        Assert.Null(blankTitle.ClosedPlay);
        Assert.Null(blankTitle.NowPlaying);
        Assert.Null(blankArtist.ClosedPlay);
        Assert.Null(blankArtist.NowPlaying);
        Assert.Equal(PlaybackState.Playing, engine.CurrentState);

        SessionEngineResult shutdown = engine.Shutdown(BaseTime.AddSeconds(10));
        Assert.NotNull(shutdown.ClosedPlay);
        Assert.Equal(10, shutdown.ClosedPlay!.DurationPlayedSeconds);
    }

    [Fact]
    public void HandleSnapshot_DropsPlayAtOrBelowMinHeardThresholdAndEmitsAbove()
    {
        SessionEngine engine = CreateEngine();

        engine.HandleSnapshot(MakeSnapshot(title: "Short", state: PlaybackState.Playing, pos: 0, observed: BaseTime));
        SessionEngineResult switchAtTwo = engine.HandleSnapshot(
            MakeSnapshot(title: "Long", state: PlaybackState.Playing, pos: 0, observed: BaseTime.AddSeconds(2.0)));

        Assert.Null(switchAtTwo.ClosedPlay);
        Assert.NotNull(switchAtTwo.NowPlaying);

        SessionEngineResult switchAtFive = engine.HandleSnapshot(
            MakeSnapshot(title: "Next", state: PlaybackState.Playing, pos: 0, observed: BaseTime.AddSeconds(5.0)));

        Assert.NotNull(switchAtFive.ClosedPlay);
        Assert.Equal("Long", switchAtFive.ClosedPlay!.Track.Title);
        Assert.Equal(3, switchAtFive.ClosedPlay.DurationPlayedSeconds);
        Assert.Equal(1, switchAtFive.ClosedPlay.Piece);
    }

    [Fact]
    public void HandleSnapshot_ExtrapolatesTimelineAndClampsToDuration()
    {
        SessionEngine engine = CreateEngine();
        SmtcSnapshot snap = MakeSnapshot(
            state: PlaybackState.Playing,
            pos: 195.0,
            duration: 200.0,
            lastUpdated: BaseTime,
            observed: BaseTime.AddSeconds(20));

        SessionEngineResult result = engine.HandleSnapshot(snap);

        Assert.NotNull(result.NowPlaying);
        Assert.Equal(200.0, result.NowPlaying!.PositionSeconds);

        SmtcSnapshot mid = MakeSnapshot(
            title: "Track 2",
            state: PlaybackState.Playing,
            pos: 10.0,
            duration: 200.0,
            lastUpdated: BaseTime.AddSeconds(20),
            observed: BaseTime.AddSeconds(25));

        SessionEngineResult result2 = engine.HandleSnapshot(mid);
        Assert.NotNull(result2.NowPlaying);
        Assert.Equal(15.0, result2.NowPlaying!.PositionSeconds);
    }

    [Fact]
    public void HandleSnapshot_AccumulatesWallClockWhenDurationIsZeroOrNegative()
    {
        SessionEngine engine = CreateEngine();

        engine.HandleSnapshot(MakeSnapshot(state: PlaybackState.Playing, pos: -5.0, duration: 0.0, observed: BaseTime));
        engine.HandleSnapshot(MakeSnapshot(state: PlaybackState.Playing, pos: 0.0, duration: 0.0, observed: BaseTime.AddSeconds(12)));

        SessionEngineResult stopped = engine.HandleSnapshot(
            MakeSnapshot(state: PlaybackState.Stopped, pos: 0.0, duration: 0.0, observed: BaseTime.AddSeconds(15)));

        Assert.NotNull(stopped.ClosedPlay);
        Assert.Equal(15, stopped.ClosedPlay!.DurationPlayedSeconds);
        Assert.NotNull(stopped.NowPlaying);
        Assert.Equal(PlaybackState.Stopped, stopped.NowPlaying!.State);
    }

    [Fact]
    public void HandleSnapshot_IgnoresForwardAndBackwardScrubsOutsideTolerance()
    {
        SessionEngine engine = CreateEngine();

        engine.HandleSnapshot(MakeSnapshot(state: PlaybackState.Playing, pos: 10.0, observed: BaseTime));

        // Normal 10s advance -> heard = 10
        engine.HandleSnapshot(MakeSnapshot(state: PlaybackState.Playing, pos: 20.0, observed: BaseTime.AddSeconds(10)));

        // Forward scrub of +80s in 1s -> ignored, heard stays 10
        engine.HandleSnapshot(MakeSnapshot(state: PlaybackState.Playing, pos: 100.0, observed: BaseTime.AddSeconds(11)));

        // Backward scrub to 40s (> RepeatThresholdSeconds) -> ignored, heard stays 10
        engine.HandleSnapshot(MakeSnapshot(state: PlaybackState.Playing, pos: 40.0, observed: BaseTime.AddSeconds(12)));

        // Normal 5s advance -> heard = 15
        engine.HandleSnapshot(MakeSnapshot(state: PlaybackState.Playing, pos: 45.0, observed: BaseTime.AddSeconds(17)));

        SessionEngineResult shutdown = engine.Shutdown(BaseTime.AddSeconds(17));
        Assert.NotNull(shutdown.ClosedPlay);
        Assert.Equal(15, shutdown.ClosedPlay!.DurationPlayedSeconds);
    }

    [Fact]
    public void HandleSnapshot_RepeatJumpBackToStartClosesPlayAndStartsNewPlayId()
    {
        int seq = 0;
        SessionEngine engine = new("Spotify", () => new Guid(0, 0, 0, 0, 0, 0, 0, 0, 0, 0, (byte)++seq));

        SessionEngineResult start = engine.HandleSnapshot(MakeSnapshot(state: PlaybackState.Playing, pos: 0.0, observed: BaseTime));
        engine.HandleSnapshot(MakeSnapshot(state: PlaybackState.Playing, pos: 15.0, observed: BaseTime.AddSeconds(15)));
        SessionEngineResult repeat = engine.HandleSnapshot(MakeSnapshot(state: PlaybackState.Playing, pos: 1.0, observed: BaseTime.AddSeconds(16)));

        Assert.NotNull(repeat.ClosedPlay);
        Assert.Equal(start.NowPlaying!.PlayId, repeat.ClosedPlay!.PlayId);
        Assert.Equal(15, repeat.ClosedPlay.DurationPlayedSeconds);
        Assert.NotNull(repeat.NowPlaying);
        Assert.NotEqual(start.NowPlaying.PlayId, repeat.NowPlaying!.PlayId);
    }

    [Fact]
    public void HandleSnapshot_PauseSplitIncrementsPieceAndRollsOverAtMaxPiece()
    {
        int seq = 0;
        SessionEngine engine = new("Spotify", () => new Guid(0, 0, 0, 0, 0, 0, 0, 0, 0, 0, (byte)++seq));
        DateTimeOffset t = BaseTime;

        SessionEngineResult initial = engine.HandleSnapshot(MakeSnapshot(state: PlaybackState.Playing, pos: 0.0, duration: 50000.0, observed: t));
        string firstPlayId = initial.NowPlaying!.PlayId;

        // Short pause (< 1800s) keeps same piece and does not close.
        t = t.AddSeconds(10);
        engine.HandleSnapshot(MakeSnapshot(state: PlaybackState.Paused, pos: 10.0, duration: 50000.0, observed: t));
        t = t.AddSeconds(100);
        SessionEngineResult shortResume = engine.HandleSnapshot(MakeSnapshot(state: PlaybackState.Playing, pos: 10.0, duration: 50000.0, observed: t));
        Assert.Null(shortResume.ClosedPlay);
        Assert.Equal(firstPlayId, shortResume.NowPlaying!.PlayId);

        // Long pause (>= 1800s) closes piece 1 and advances to piece 2 with same PlayId.
        t = t.AddSeconds(10);
        engine.HandleSnapshot(MakeSnapshot(state: PlaybackState.Paused, pos: 20.0, duration: 50000.0, observed: t));

        // Duplicate paused snapshot keeps original pause start time.
        engine.HandleSnapshot(MakeSnapshot(state: PlaybackState.Paused, pos: 20.0, duration: 50000.0, observed: t.AddSeconds(60)));
        t = t.AddSeconds(1800);
        SessionEngineResult splitResume = engine.HandleSnapshot(MakeSnapshot(state: PlaybackState.Playing, pos: 20.0, duration: 50000.0, observed: t));

        Assert.NotNull(splitResume.ClosedPlay);
        Assert.Equal(firstPlayId, splitResume.ClosedPlay!.PlayId);
        Assert.Equal(1, splitResume.ClosedPlay.Piece);
        Assert.Equal(20, splitResume.ClosedPlay.DurationPlayedSeconds);
        Assert.Equal(firstPlayId, splitResume.NowPlaying!.PlayId);

        // Advance through pieces 2..999 and verify rollover at 999 -> new PlayId & piece 1.
        double pos = 20.0;
        for (int expectedPiece = 2; expectedPiece <= SessionEngine.MaxPieceNumber; expectedPiece++)
        {
            t = t.AddSeconds(5);
            pos += 5.0;
            engine.HandleSnapshot(MakeSnapshot(state: PlaybackState.Paused, pos: pos, duration: 50000.0, observed: t));
            t = t.AddSeconds(1800);
            SessionEngineResult res = engine.HandleSnapshot(MakeSnapshot(state: PlaybackState.Playing, pos: pos, duration: 50000.0, observed: t));
            Assert.NotNull(res.ClosedPlay);
            Assert.Equal(firstPlayId, res.ClosedPlay!.PlayId);
            Assert.Equal(expectedPiece, res.ClosedPlay.Piece);
            if (expectedPiece < SessionEngine.MaxPieceNumber)
            {
                Assert.Equal(firstPlayId, res.NowPlaying!.PlayId);
            }
            else
            {
                Assert.NotEqual(firstPlayId, res.NowPlaying!.PlayId);
            }
        }
    }

    [Fact]
    public void Tick_EmitsHeartbeatEveryThirtySecondsWhilePlayingOnly()
    {
        SessionEngine engine = CreateEngine();

        // Stopped -> no heartbeat
        Assert.Null(engine.Tick(BaseTime.AddSeconds(40)));

        engine.HandleSnapshot(MakeSnapshot(state: PlaybackState.Playing, pos: 10.0, duration: 200.0, observed: BaseTime));

        // Before 30s -> no heartbeat
        Assert.Null(engine.Tick(BaseTime.AddSeconds(29)));

        // At 30s -> heartbeat emitted with extrapolated position
        NowPlayingEvent? beat1 = engine.Tick(BaseTime.AddSeconds(30));
        Assert.NotNull(beat1);
        Assert.Equal(40.0, beat1!.PositionSeconds);
        Assert.Equal(BaseTime.AddSeconds(30).ToUnixTimeSeconds(), beat1.MeasuredAtUnix);

        // Paused -> no heartbeat
        engine.HandleSnapshot(MakeSnapshot(state: PlaybackState.Paused, pos: 45.0, duration: 200.0, observed: BaseTime.AddSeconds(35)));
        Assert.Null(engine.Tick(BaseTime.AddSeconds(100)));

        // Zero-duration stream heartbeat accumulates wall-clock
        engine.HandleSnapshot(MakeSnapshot(title: "Live Stream", state: PlaybackState.Playing, pos: 0.0, duration: 0.0, observed: BaseTime.AddSeconds(110)));
        NowPlayingEvent? streamBeat = engine.Tick(BaseTime.AddSeconds(140));
        Assert.NotNull(streamBeat);
        Assert.Equal(30.0, streamBeat!.PositionSeconds);
    }

    [Fact]
    public void HandleSnapshot_HandlesBufferingStoppedAndForceStop()
    {
        SessionEngine engine = CreateEngine();

        // Stopped when already stopped -> no-op
        SessionEngineResult idleStop = engine.HandleSnapshot(MakeSnapshot(state: PlaybackState.Stopped, observed: BaseTime));
        Assert.Null(idleStop.ClosedPlay);
        Assert.Null(idleStop.NowPlaying);

        // Start playing, transition to buffering, then back to playing, then ForceStopWithoutClosing
        engine.HandleSnapshot(MakeSnapshot(state: PlaybackState.Playing, pos: 0.0, observed: BaseTime));
        SessionEngineResult buffering = engine.HandleSnapshot(MakeSnapshot(state: PlaybackState.Buffering, pos: 5.0, observed: BaseTime.AddSeconds(5)));
        Assert.NotNull(buffering.NowPlaying);
        Assert.Equal(PlaybackState.Buffering, buffering.NowPlaying!.State);

        // Duplicate buffering does not spam now-playing
        SessionEngineResult bufferingAgain = engine.HandleSnapshot(MakeSnapshot(state: PlaybackState.Buffering, pos: 5.0, observed: BaseTime.AddSeconds(6)));
        Assert.Null(bufferingAgain.NowPlaying);

        NowPlayingEvent? forcedStop = engine.ForceStopWithoutClosing(BaseTime.AddSeconds(10));
        Assert.NotNull(forcedStop);
        Assert.Equal(PlaybackState.Stopped, forcedStop!.State);
        Assert.Equal(PlaybackState.Stopped, engine.CurrentState);
        Assert.Null(engine.ForceStopWithoutClosing(BaseTime.AddSeconds(11)));
    }

    [Fact]
    public void HandleSnapshot_DifferentTrackStoppedClosesPreviousPlay()
    {
        SessionEngine engine = CreateEngine();
        engine.HandleSnapshot(MakeSnapshot(title: "Track A", state: PlaybackState.Playing, pos: 0.0, duration: 200.0, observed: BaseTime));

        SessionEngineResult stoppedOther = engine.HandleSnapshot(
            MakeSnapshot(title: "Track B", state: PlaybackState.Stopped, pos: 0.0, duration: 200.0, observed: BaseTime.AddSeconds(10)));

        Assert.NotNull(stoppedOther.ClosedPlay);
        Assert.Equal("Track A", stoppedOther.ClosedPlay!.Track.Title);
        Assert.Equal(10, stoppedOther.ClosedPlay.DurationPlayedSeconds);
        Assert.NotNull(stoppedOther.NowPlaying);
        Assert.Equal(PlaybackState.Stopped, stoppedOther.NowPlaying!.State);
        Assert.Equal(PlaybackState.Stopped, engine.CurrentState);
    }

    [Fact]
    public void HandleSnapshot_ZeroDurationSwitchAndPausedShutdownCoverAllBranches()
    {
        SessionEngine engine = CreateEngine();
        Assert.True(engine.UpdateDisplayName("Spotify Desktop"));
        Assert.False(engine.UpdateDisplayName("Spotify Desktop"));

        // Zero-duration playing -> switch to paused track -> shutdown while paused
        engine.HandleSnapshot(MakeSnapshot(title: "Stream", state: PlaybackState.Playing, pos: 0.0, duration: 0.0, rate: 0.0, observed: BaseTime));
        SessionEngineResult switched = engine.HandleSnapshot(
            MakeSnapshot(title: "Paused Track", state: PlaybackState.Paused, pos: 5.0, duration: 100.0, observed: BaseTime.AddSeconds(8)));
        Assert.NotNull(switched.ClosedPlay);
        Assert.Equal("Spotify Desktop", switched.ClosedPlay!.MediaPlayer);
        Assert.Equal(8, switched.ClosedPlay.DurationPlayedSeconds);

        // Shutdown while paused with 0 heard -> no ClosedPlay, emits Stopped
        SessionEngineResult shut = engine.Shutdown(BaseTime.AddSeconds(20));
        Assert.Null(shut.ClosedPlay);
        Assert.NotNull(shut.NowPlaying);
        Assert.Equal(PlaybackState.Stopped, shut.NowPlaying!.State);

        // Shutdown when already stopped -> empty
        SessionEngineResult shutAgain = engine.Shutdown(BaseTime.AddSeconds(25));
        Assert.Null(shutAgain.ClosedPlay);
        Assert.Null(shutAgain.NowPlaying);
    }

    [Fact]
    public void HandleSnapshot_StoppedWithZeroPositionAfterPlayingClosesOriginalPlayWithoutRepeat()
    {
        int seq = 0;
        SessionEngine engine = new("Spotify", () => new Guid(0, 0, 0, 0, 0, 0, 0, 0, 0, 0, (byte)++seq));

        SessionEngineResult start = engine.HandleSnapshot(
            MakeSnapshot(state: PlaybackState.Playing, pos: 0.0, duration: 200.0, observed: BaseTime));
        string originalPlayId = start.NowPlaying!.PlayId;

        engine.HandleSnapshot(
            MakeSnapshot(state: PlaybackState.Playing, pos: 15.0, duration: 200.0, observed: BaseTime.AddSeconds(15)));

        // Windows SMTC resets PositionSeconds to 0.0 when stopping the same track.
        SessionEngineResult stopped = engine.HandleSnapshot(
            MakeSnapshot(state: PlaybackState.Stopped, pos: 0.0, duration: 200.0, observed: BaseTime.AddSeconds(16)));

        Assert.NotNull(stopped.ClosedPlay);
        Assert.Equal(originalPlayId, stopped.ClosedPlay!.PlayId);
        Assert.Equal(15, stopped.ClosedPlay.DurationPlayedSeconds);
        Assert.NotNull(stopped.NowPlaying);
        Assert.Equal(PlaybackState.Stopped, stopped.NowPlaying!.State);
        Assert.Equal(originalPlayId, stopped.NowPlaying.PlayId);
        Assert.Equal(PlaybackState.Stopped, engine.CurrentState);

        // Playing the same track again later starts a fresh PlayId and new ListenedAtUnix.
        DateTimeOffset replayStart = BaseTime.AddSeconds(100);
        SessionEngineResult replay = engine.HandleSnapshot(
            MakeSnapshot(state: PlaybackState.Playing, pos: 0.0, duration: 200.0, observed: replayStart));
        Assert.Null(replay.ClosedPlay);
        Assert.NotNull(replay.NowPlaying);
        Assert.NotEqual(originalPlayId, replay.NowPlaying!.PlayId);

        SessionEngineResult replayEnd = engine.Shutdown(replayStart.AddSeconds(10));
        Assert.NotNull(replayEnd.ClosedPlay);
        Assert.Equal(replay.NowPlaying.PlayId, replayEnd.ClosedPlay!.PlayId);
        Assert.Equal(replayStart.ToUnixTimeSeconds(), replayEnd.ClosedPlay.ListenedAtUnix);
        Assert.Equal(10, replayEnd.ClosedPlay.DurationPlayedSeconds);
    }

    [Fact]
    public void HandleSnapshot_StoppedWithBlankMetadataClosesActivePlayAndResetsToStopped()
    {
        SessionEngine engine = CreateEngine();

        // Stopped with blank metadata when already stopped is a no-op.
        SessionEngineResult idleBlankStop = engine.HandleSnapshot(
            MakeSnapshot(title: string.Empty, artist: string.Empty, state: PlaybackState.Stopped, observed: BaseTime));
        Assert.Null(idleBlankStop.ClosedPlay);
        Assert.Null(idleBlankStop.NowPlaying);

        SessionEngineResult start = engine.HandleSnapshot(
            MakeSnapshot(state: PlaybackState.Playing, pos: 0.0, duration: 200.0, observed: BaseTime));
        string originalPlayId = start.NowPlaying!.PlayId;

        SessionEngineResult blankStop = engine.HandleSnapshot(
            MakeSnapshot(
                title: string.Empty,
                artist: string.Empty,
                state: PlaybackState.Stopped,
                pos: 0.0,
                duration: 0.0,
                observed: BaseTime.AddSeconds(12)));

        Assert.NotNull(blankStop.ClosedPlay);
        Assert.Equal(originalPlayId, blankStop.ClosedPlay!.PlayId);
        Assert.Equal(12, blankStop.ClosedPlay.DurationPlayedSeconds);
        Assert.NotNull(blankStop.NowPlaying);
        Assert.Equal(PlaybackState.Stopped, blankStop.NowPlaying!.State);
        Assert.Equal(originalPlayId, blankStop.NowPlaying.PlayId);
        Assert.Equal(PlaybackState.Stopped, engine.CurrentState);
    }

    [Fact]
    public void HandleSnapshot_AndTick_ExtrapolateAndAccumulateConsistentlyAtNonUnitPlaybackRate()
    {
        SessionEngine engine = CreateEngine();

        // At 2.0x rate, 5s wall delta since LastUpdatedAt advances effective position by 10s.
        SessionEngineResult start = engine.HandleSnapshot(
            MakeSnapshot(
                state: PlaybackState.Playing,
                pos: 10.0,
                duration: 300.0,
                rate: 2.0,
                lastUpdated: BaseTime,
                observed: BaseTime.AddSeconds(5)));

        Assert.NotNull(start.NowPlaying);
        Assert.Equal(20.0, start.NowPlaying!.PositionSeconds);
        Assert.Equal(2.0, start.NowPlaying.PlaybackRate);

        // Heartbeat at +30s wall time advances track position by 60s (20 -> 80).
        NowPlayingEvent? beat = engine.Tick(BaseTime.AddSeconds(35));
        Assert.NotNull(beat);
        Assert.Equal(80.0, beat!.PositionSeconds);

        // Rate change from 2.0x -> 1.0x after 10s wall time with +20s track advance is accepted, not treated as scrub.
        engine.HandleSnapshot(
            MakeSnapshot(
                state: PlaybackState.Playing,
                pos: 100.0,
                duration: 300.0,
                rate: 1.0,
                observed: BaseTime.AddSeconds(45)));

        // Shutdown 10s later at 1.0x adds 10s -> total heard = 60 + 20 + 10 = 90s.
        SessionEngineResult shut = engine.Shutdown(BaseTime.AddSeconds(55));
        Assert.NotNull(shut.ClosedPlay);
        Assert.Equal(90, shut.ClosedPlay!.DurationPlayedSeconds);

        // 0.5x rate with exit accumulation scales wall elapsed by 0.5x.
        engine.HandleSnapshot(
            MakeSnapshot(
                title: "Slow Track",
                state: PlaybackState.Playing,
                pos: 0.0,
                duration: 200.0,
                rate: 0.5,
                observed: BaseTime.AddSeconds(60)));
        SessionEngineResult slowShut = engine.Shutdown(BaseTime.AddSeconds(80));
        Assert.NotNull(slowShut.ClosedPlay);
        Assert.Equal(10, slowShut.ClosedPlay!.DurationPlayedSeconds);

        // Non-finite playback rate falls back to 1.0x.
        SessionEngineResult nanRate = engine.HandleSnapshot(
            MakeSnapshot(
                title: "NaN Rate Track",
                state: PlaybackState.Playing,
                pos: 0.0,
                duration: 200.0,
                rate: double.NaN,
                observed: BaseTime.AddSeconds(90)));
        Assert.NotNull(nanRate.NowPlaying);
        Assert.Equal(1.0, nanRate.NowPlaying!.PlaybackRate);
    }

    private static SessionEngine CreateEngine()
    {
        int seq = 0;
        return new SessionEngine("Spotify", () => new Guid(0, 0, 0, 0, 0, 0, 0, 0, 0, 0, (byte)++seq));
    }

    private static SmtcSnapshot MakeSnapshot(
        string title = "Track",
        string artist = "Artist",
        string album = "Album",
        PlaybackState state = PlaybackState.Playing,
        double pos = 0.0,
        double duration = 200.0,
        double rate = 1.0,
        DateTimeOffset? lastUpdated = null,
        DateTimeOffset? observed = null)
    {
        DateTimeOffset obs = observed ?? BaseTime;
        DateTimeOffset upd = lastUpdated ?? obs;
        return new SmtcSnapshot(
            AppId: "Spotify.exe",
            MediaKind: MediaKind.Music,
            State: state,
            Title: title,
            Artist: artist,
            AlbumTitle: album,
            AlbumArtist: string.Empty,
            TrackNumber: 1,
            AlbumTrackCount: 10,
            Genre: "Rock",
            PositionSeconds: pos,
            DurationSeconds: duration,
            PlaybackRate: rate,
            LastUpdatedAt: upd,
            ObservedAt: obs);
    }
}
