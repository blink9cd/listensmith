using System;

namespace WindowsAdapter.Core;

/// <summary>
/// Completed listen piece ready for serialization and submission.
/// </summary>
/// <param name="MediaPlayer">Friendly media player name.</param>
/// <param name="PlayId">Lowercase UUID identifying the play across split pieces.</param>
/// <param name="Piece">One-based piece number (1..999).</param>
/// <param name="ListenedAtUnix">Unix timestamp in seconds when this piece began playing.</param>
/// <param name="DurationPlayedSeconds">Whole seconds heard during this piece.</param>
/// <param name="Track">Metadata snapshot representing the played track.</param>
internal sealed record ClosedPlay(
    string MediaPlayer,
    string PlayId,
    int Piece,
    long ListenedAtUnix,
    int DurationPlayedSeconds,
    SmtcSnapshot Track);

/// <summary>
/// Live playback state update ready for serialization and relay submission.
/// </summary>
/// <param name="MediaPlayer">Friendly media player name.</param>
/// <param name="PlayId">Lowercase UUID identifying the active play.</param>
/// <param name="State">Normalized playback state.</param>
/// <param name="PositionSeconds">Track position in seconds at <paramref name="MeasuredAtUnix"/>.</param>
/// <param name="PlaybackRate">Playback speed multiplier.</param>
/// <param name="MeasuredAtUnix">Unix timestamp in seconds when position was measured.</param>
/// <param name="Track">Metadata snapshot representing the active track.</param>
internal sealed record NowPlayingEvent(
    string MediaPlayer,
    string PlayId,
    PlaybackState State,
    double PositionSeconds,
    double PlaybackRate,
    long MeasuredAtUnix,
    SmtcSnapshot Track);

/// <summary>
/// Result produced by a single <see cref="SessionEngine"/> transition.
/// </summary>
/// <param name="ClosedPlay">Optional completed play closed by this transition.</param>
/// <param name="NowPlaying">Optional now-playing event emitted by this transition.</param>
internal sealed record SessionEngineResult(ClosedPlay? ClosedPlay, NowPlayingEvent? NowPlaying);

/// <summary>
/// Tracks playback state, heard duration, repeats, pause splits, and heartbeats for one media player.
/// </summary>
internal sealed class SessionEngine
{
    /// <summary>
    /// Minimum heard duration in seconds required to emit a <see cref="ClosedPlay"/>.
    /// </summary>
    public const double MinHeardSeconds = 2.0;

    /// <summary>
    /// Maximum position-vs-wall-clock discrepancy in seconds before an advance is treated as a scrub.
    /// </summary>
    public const double ScrubToleranceSeconds = 1.5;

    /// <summary>
    /// Position boundary in seconds used to detect a repeat jump back to the start of the same track.
    /// </summary>
    public const double RepeatThresholdSeconds = 3.0;

    /// <summary>
    /// Pause duration in seconds that splits an active play into the next piece.
    /// </summary>
    public const double PauseSplitSeconds = 1800.0;

    /// <summary>
    /// Interval in seconds between playing_now heartbeats while actively playing.
    /// </summary>
    public const double HeartbeatSeconds = 30.0;

    /// <summary>
    /// Maximum piece number before rolling over to a new play ID.
    /// </summary>
    public const int MaxPieceNumber = 999;

    private static readonly SessionEngineResult EmptyResult = new(null, null);

    private readonly Func<Guid> idGenerator;
    private string mediaPlayer;
    private SmtcSnapshot? currentTrack;
    private string? playId;
    private int piece = 1;
    private long startedAtUnix;
    private double heardSeconds;
    private PlaybackState state = PlaybackState.Stopped;
    private double lastPositionSeconds;
    private DateTimeOffset lastObservedAt;
    private DateTimeOffset? pausedSince;
    private DateTimeOffset lastNowPlayingEmittedAt;

    /// <summary>
    /// Initializes a new instance of the <see cref="SessionEngine"/> class.
    /// </summary>
    /// <param name="mediaPlayer">Friendly display name for the tracked media player.</param>
    /// <param name="idGenerator">Generator producing unique play IDs.</param>
    public SessionEngine(string mediaPlayer, Func<Guid> idGenerator)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(mediaPlayer);
        ArgumentNullException.ThrowIfNull(idGenerator);

        this.mediaPlayer = mediaPlayer;
        this.idGenerator = idGenerator;
    }

    /// <summary>
    /// Gets the friendly display name for this player.
    /// </summary>
    public string MediaPlayer => mediaPlayer;

    /// <summary>
    /// Gets the current playback state tracked by this engine.
    /// </summary>
    public PlaybackState CurrentState => state;

    /// <summary>
    /// Updates the friendly display name if it changed.
    /// </summary>
    /// <param name="newDisplayName">New display name.</param>
    /// <returns><see langword="true"/> if the display name changed; otherwise <see langword="false"/>.</returns>
    public bool UpdateDisplayName(string newDisplayName)
    {
        if (string.Equals(mediaPlayer, newDisplayName, StringComparison.Ordinal))
        {
            return false;
        }

        mediaPlayer = newDisplayName;
        return true;
    }

    /// <summary>
    /// Processes an incoming SMTC snapshot and returns any resulting closed play and now-playing event.
    /// </summary>
    /// <param name="snapshot">Observed SMTC snapshot.</param>
    /// <returns>The transition result.</returns>
    public SessionEngineResult HandleSnapshot(SmtcSnapshot snapshot)
    {
        ArgumentNullException.ThrowIfNull(snapshot);

        if (string.IsNullOrWhiteSpace(snapshot.Title) || string.IsNullOrWhiteSpace(snapshot.Artist))
        {
            if (snapshot.State == PlaybackState.Stopped)
            {
                return Shutdown(snapshot.ObservedAt);
            }

            return EmptyResult;
        }

        double effectivePosition = ComputeEffectivePosition(snapshot);
        if (currentTrack is not null && IsSameTrack(currentTrack, snapshot))
        {
            return HandleSameTrack(snapshot, effectivePosition);
        }

        return HandleTrackChange(snapshot, effectivePosition);
    }

    /// <summary>
    /// Emits a heartbeat now-playing event if the session is actively playing and due.
    /// </summary>
    /// <param name="now">Current timestamp.</param>
    /// <returns>A heartbeat <see cref="NowPlayingEvent"/>, or <see langword="null"/> when not due.</returns>
    public NowPlayingEvent? Tick(DateTimeOffset now)
    {
        if (state != PlaybackState.Playing || currentTrack is null || playId is null)
        {
            return null;
        }

        if ((now - lastNowPlayingEmittedAt).TotalSeconds < HeartbeatSeconds)
        {
            return null;
        }

        double elapsed = Math.Max(0.0, (now - lastObservedAt).TotalSeconds);
        double rate = EffectiveRate(currentTrack.PlaybackRate);
        double trackAdvance = elapsed * rate;
        if (currentTrack.DurationSeconds > 0.0)
        {
            double nextPosition = Math.Min(currentTrack.DurationSeconds, lastPositionSeconds + trackAdvance);
            heardSeconds += Math.Max(0.0, nextPosition - lastPositionSeconds);
            lastPositionSeconds = nextPosition;
        }
        else
        {
            heardSeconds += trackAdvance;
            lastPositionSeconds += trackAdvance;
        }

        lastObservedAt = now;
        lastNowPlayingEmittedAt = now;
        return BuildNowPlaying(PlaybackState.Playing, now);
    }

    /// <summary>
    /// Closes any active session on shutdown, emitting a closed play when heard duration exceeds the threshold
    /// and a stopped now-playing event.
    /// </summary>
    /// <param name="now">Shutdown timestamp.</param>
    /// <returns>The shutdown transition result.</returns>
    public SessionEngineResult Shutdown(DateTimeOffset now)
    {
        if (currentTrack is null || playId is null || state == PlaybackState.Stopped)
        {
            return EmptyResult;
        }

        AccumulateWallClockOnExit(now);
        ClosedPlay? closed = BuildClosedPlayIfEligible();
        NowPlayingEvent stopped = BuildNowPlaying(PlaybackState.Stopped, now);
        ResetToStopped();
        return new SessionEngineResult(closed, stopped);
    }

    /// <summary>
    /// Drops the active session without emitting a closed play, returning a stopped now-playing event if active.
    /// </summary>
    /// <param name="now">Timestamp of the forced stop.</param>
    /// <returns>A stopped <see cref="NowPlayingEvent"/> if the session was active; otherwise <see langword="null"/>.</returns>
    public NowPlayingEvent? ForceStopWithoutClosing(DateTimeOffset now)
    {
        if (currentTrack is null || playId is null || state == PlaybackState.Stopped)
        {
            return null;
        }

        NowPlayingEvent stopped = BuildNowPlaying(PlaybackState.Stopped, now);
        ResetToStopped();
        return stopped;
    }

    private static double ComputeEffectivePosition(SmtcSnapshot snapshot)
    {
        if (snapshot.DurationSeconds > 0.0)
        {
            double wallDelta = Math.Max(0.0, (snapshot.ObservedAt - snapshot.LastUpdatedAt).TotalSeconds);
            double raw = snapshot.State == PlaybackState.Playing
                ? snapshot.PositionSeconds + (wallDelta * EffectiveRate(snapshot.PlaybackRate))
                : snapshot.PositionSeconds;
            return Math.Clamp(raw, 0.0, snapshot.DurationSeconds);
        }

        return Math.Max(0.0, snapshot.PositionSeconds);
    }

    private static bool IsSameTrack(SmtcSnapshot left, SmtcSnapshot right)
    {
        return string.Equals(left.Title.Trim(), right.Title.Trim(), StringComparison.OrdinalIgnoreCase)
            && string.Equals(left.Artist.Trim(), right.Artist.Trim(), StringComparison.OrdinalIgnoreCase)
            && string.Equals(left.AlbumTitle.Trim(), right.AlbumTitle.Trim(), StringComparison.OrdinalIgnoreCase);
    }

    private static double EffectiveRate(double rate)
    {
        return double.IsFinite(rate) && rate > 0.0 ? rate : 1.0;
    }

    private SessionEngineResult HandleSameTrack(SmtcSnapshot snapshot, double effectivePosition)
    {
        double wallElapsed = Math.Max(0.0, (snapshot.ObservedAt - lastObservedAt).TotalSeconds);
        bool isRepeat = snapshot.State != PlaybackState.Stopped
            && snapshot.DurationSeconds > 0.0
            && lastPositionSeconds > RepeatThresholdSeconds
            && effectivePosition <= RepeatThresholdSeconds;

        if (isRepeat)
        {
            ClosedPlay? closed = BuildClosedPlayIfEligible();
            StartNewPlay(snapshot, effectivePosition);
            return new SessionEngineResult(closed, BuildNowPlaying(state, snapshot.ObservedAt));
        }

        if (state == PlaybackState.Playing)
        {
            AccumulateSameTrackPlaying(snapshot, effectivePosition, wallElapsed);
        }

        if (snapshot.State == PlaybackState.Stopped)
        {
            ClosedPlay? closed = BuildClosedPlayIfEligible();
            NowPlayingEvent stopped = BuildNowPlaying(PlaybackState.Stopped, snapshot.ObservedAt);
            ResetToStopped();
            return new SessionEngineResult(closed, stopped);
        }

        ClosedPlay? splitClosed = null;
        if (snapshot.State == PlaybackState.Playing && pausedSince.HasValue)
        {
            double pauseDuration = (snapshot.ObservedAt - pausedSince.Value).TotalSeconds;
            if (pauseDuration >= PauseSplitSeconds)
            {
                splitClosed = BuildClosedPlayIfEligible();
                if (splitClosed is not null)
                {
                    AdvancePieceOrRollOver(snapshot.ObservedAt);
                }
                else
                {
                    // No eligible audio was heard before the pause (for example, an initial pause);
                    // reset the start timestamp without skipping piece 1.
                    heardSeconds = 0.0;
                    startedAtUnix = snapshot.ObservedAt.ToUnixTimeSeconds();
                }
            }

            pausedSince = null;
        }
        else if (snapshot.State == PlaybackState.Paused)
        {
            pausedSince ??= snapshot.ObservedAt;
        }

        PlaybackState previousState = state;
        state = snapshot.State;
        currentTrack = snapshot;
        lastPositionSeconds = effectivePosition;
        lastObservedAt = snapshot.ObservedAt;

        if (previousState != state || splitClosed is not null)
        {
            lastNowPlayingEmittedAt = snapshot.ObservedAt;
            return new SessionEngineResult(splitClosed, BuildNowPlaying(state, snapshot.ObservedAt));
        }

        return new SessionEngineResult(splitClosed, null);
    }

    private SessionEngineResult HandleTrackChange(SmtcSnapshot snapshot, double effectivePosition)
    {
        ClosedPlay? closed = null;
        NowPlayingEvent? stoppedPrevious = null;

        if (currentTrack is not null)
        {
            AccumulateWallClockOnExit(snapshot.ObservedAt);
            closed = BuildClosedPlayIfEligible();
            if (snapshot.State == PlaybackState.Stopped)
            {
                stoppedPrevious = BuildNowPlaying(PlaybackState.Stopped, snapshot.ObservedAt);
            }
        }

        if (snapshot.State == PlaybackState.Stopped)
        {
            ResetToStopped();
            return new SessionEngineResult(closed, stoppedPrevious);
        }

        StartNewPlay(snapshot, effectivePosition);
        return new SessionEngineResult(closed, BuildNowPlaying(state, snapshot.ObservedAt));
    }

    private void AccumulateSameTrackPlaying(SmtcSnapshot snapshot, double effectivePosition, double wallElapsed)
    {
        double rate = Math.Max(EffectiveRate(currentTrack!.PlaybackRate), EffectiveRate(snapshot.PlaybackRate));
        if (snapshot.DurationSeconds > 0.0)
        {
            double posDelta = effectivePosition - lastPositionSeconds;
            double maxExpected = (wallElapsed * rate) + ScrubToleranceSeconds;
            if (posDelta > 0.0 && posDelta <= maxExpected)
            {
                heardSeconds += posDelta;
            }
        }
        else
        {
            heardSeconds += wallElapsed * rate;
        }
    }

    private void AccumulateWallClockOnExit(DateTimeOffset now)
    {
        if (state != PlaybackState.Playing || currentTrack is null)
        {
            return;
        }

        double wallElapsed = Math.Max(0.0, (now - lastObservedAt).TotalSeconds);
        double trackAdvance = wallElapsed * EffectiveRate(currentTrack.PlaybackRate);
        if (currentTrack.DurationSeconds > 0.0)
        {
            double remaining = Math.Max(0.0, currentTrack.DurationSeconds - lastPositionSeconds);
            heardSeconds += Math.Min(trackAdvance, remaining);
        }
        else
        {
            heardSeconds += trackAdvance;
        }
    }

    private void StartNewPlay(SmtcSnapshot snapshot, double effectivePosition)
    {
        currentTrack = snapshot;
        playId = idGenerator().ToString("D");
        piece = 1;
        startedAtUnix = snapshot.ObservedAt.ToUnixTimeSeconds();
        heardSeconds = 0.0;
        state = snapshot.State;
        lastPositionSeconds = effectivePosition;
        lastObservedAt = snapshot.ObservedAt;
        pausedSince = snapshot.State == PlaybackState.Paused ? snapshot.ObservedAt : null;
        lastNowPlayingEmittedAt = snapshot.ObservedAt;
    }

    private void AdvancePieceOrRollOver(DateTimeOffset now)
    {
        if (piece < MaxPieceNumber)
        {
            piece++;
        }
        else
        {
            playId = idGenerator().ToString("D");
            piece = 1;
        }

        heardSeconds = 0.0;
        startedAtUnix = now.ToUnixTimeSeconds();
    }

    private ClosedPlay? BuildClosedPlayIfEligible()
    {
        if (heardSeconds <= MinHeardSeconds)
        {
            return null;
        }

        int durationPlayed = (int)Math.Round(heardSeconds, MidpointRounding.AwayFromZero);
        return new ClosedPlay(mediaPlayer, playId!, piece, startedAtUnix, durationPlayed, currentTrack!);
    }

    private NowPlayingEvent BuildNowPlaying(PlaybackState targetState, DateTimeOffset measuredAt)
    {
        return new NowPlayingEvent(
            MediaPlayer: mediaPlayer,
            PlayId: playId!,
            State: targetState,
            PositionSeconds: lastPositionSeconds,
            PlaybackRate: EffectiveRate(currentTrack!.PlaybackRate),
            MeasuredAtUnix: measuredAt.ToUnixTimeSeconds(),
            Track: currentTrack);
    }

    private void ResetToStopped()
    {
        currentTrack = null;
        playId = null;
        piece = 1;
        startedAtUnix = 0;
        heardSeconds = 0.0;
        state = PlaybackState.Stopped;
        lastPositionSeconds = 0.0;
        pausedSince = null;
    }
}
