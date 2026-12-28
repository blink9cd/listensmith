using System;
using System.Collections.Generic;
using System.Linq;

namespace WindowsAdapter.Core;

/// <summary>
/// Aggregated output returned by <see cref="SessionCoordinator"/> operations.
/// </summary>
/// <param name="ClosedPlays">Completed listen pieces ready for submission.</param>
/// <param name="NowPlayingEvents">Live playback events ready for relay delivery.</param>
/// <param name="StatusChanged">Whether active or unknown player status changed.</param>
internal sealed record CoordinatorOutput(
    IReadOnlyList<ClosedPlay> ClosedPlays,
    IReadOnlyList<NowPlayingEvent> NowPlayingEvents,
    bool StatusChanged);

/// <summary>
/// Coordinates independent <see cref="SessionEngine"/> instances across concurrent media players
/// and tracks unclassified players for user triage.
/// </summary>
internal sealed class SessionCoordinator
{
    /// <summary>
    /// Maximum number of unknown players retained in memory.
    /// </summary>
    public const int MaxUnknownPlayers = 50;

    private static readonly CoordinatorOutput EmptyOutput = new(
        Array.Empty<ClosedPlay>(),
        Array.Empty<NowPlayingEvent>(),
        false);

    private readonly Func<Guid> idGenerator;
    private readonly Dictionary<string, SessionEngine> engines = new(StringComparer.OrdinalIgnoreCase);
    private readonly Dictionary<string, UnknownPlayerEntry> unknownPlayers = new(StringComparer.OrdinalIgnoreCase);
    private PlayerClassifier classifier;

    /// <summary>
    /// Initializes a new instance of the <see cref="SessionCoordinator"/> class.
    /// </summary>
    /// <param name="config">Initial adapter configuration.</param>
    /// <param name="idGenerator">Generator producing unique play IDs.</param>
    public SessionCoordinator(AdapterConfig config, Func<Guid> idGenerator)
    {
        ArgumentNullException.ThrowIfNull(config);
        ArgumentNullException.ThrowIfNull(idGenerator);

        this.idGenerator = idGenerator;
        classifier = new PlayerClassifier(config);
    }

    /// <summary>
    /// Gets the currently tracked allowlisted players ordered by application identifier.
    /// </summary>
    public IReadOnlyList<ActivePlayerEntry> ActivePlayers => engines
        .OrderBy(pair => pair.Key, StringComparer.OrdinalIgnoreCase)
        .Select(pair => new ActivePlayerEntry(
            pair.Key,
            pair.Value.MediaPlayer,
            FormatState(pair.Value.CurrentState)))
        .ToArray();

    /// <summary>
    /// Gets the tracked unknown players ordered from most recently seen to oldest.
    /// </summary>
    public IReadOnlyList<UnknownPlayerEntry> UnknownPlayers => unknownPlayers.Values
        .OrderByDescending(entry => entry.LastSeenAt)
        .ThenBy(entry => entry.AppId, StringComparer.OrdinalIgnoreCase)
        .ToArray();

    /// <summary>
    /// Classifies and routes an incoming SMTC snapshot to the appropriate player engine or unknown list.
    /// </summary>
    /// <param name="snapshot">Observed SMTC snapshot.</param>
    /// <returns>The aggregated <see cref="CoordinatorOutput"/>.</returns>
    public CoordinatorOutput HandleSnapshot(SmtcSnapshot snapshot)
    {
        ArgumentNullException.ThrowIfNull(snapshot);

        PlayerDecision decision = classifier.Classify(snapshot.AppId, snapshot.MediaKind);
        if (decision.Bucket == PlayerBucket.Ignored)
        {
            return EmptyOutput;
        }

        if (decision.Bucket == PlayerBucket.Unknown)
        {
            return HandleUnknownSnapshot(decision.NormalizedAppId, snapshot);
        }

        bool existed = engines.TryGetValue(decision.NormalizedAppId, out SessionEngine? engine);
        if (!existed)
        {
            engine = new SessionEngine(decision.DisplayName, idGenerator);
            engines[decision.NormalizedAppId] = engine;
        }

        PlaybackState previousState = engine!.CurrentState;
        SessionEngineResult result = engine.HandleSnapshot(snapshot);
        bool statusChanged = !existed || engine.CurrentState != previousState;

        IReadOnlyList<ClosedPlay> closedPlays = result.ClosedPlay is null
            ? Array.Empty<ClosedPlay>()
            : [result.ClosedPlay];
        IReadOnlyList<NowPlayingEvent> nowPlayingEvents = result.NowPlaying is null
            ? Array.Empty<NowPlayingEvent>()
            : [result.NowPlaying];

        return new CoordinatorOutput(closedPlays, nowPlayingEvents, statusChanged);
    }

    /// <summary>
    /// Advances heartbeat timers across all tracked engines.
    /// </summary>
    /// <param name="now">Current timestamp.</param>
    /// <returns>Any heartbeat now-playing events due at <paramref name="now"/>.</returns>
    public CoordinatorOutput Tick(DateTimeOffset now)
    {
        List<NowPlayingEvent> events = [];
        foreach (KeyValuePair<string, SessionEngine> pair in engines.OrderBy(p => p.Key, StringComparer.OrdinalIgnoreCase))
        {
            NowPlayingEvent? beat = pair.Value.Tick(now);
            if (beat is not null)
            {
                events.Add(beat);
            }
        }

        return new CoordinatorOutput(Array.Empty<ClosedPlay>(), events, false);
    }

    /// <summary>
    /// Applies updated configuration, dropping newly non-allowed players without closing their plays.
    /// </summary>
    /// <param name="newConfig">Replacement adapter configuration.</param>
    /// <param name="now">Timestamp of the reload.</param>
    /// <returns>Stopped now-playing events for dropped active players and status change flag.</returns>
    public CoordinatorOutput ReloadConfig(AdapterConfig newConfig, DateTimeOffset now)
    {
        ArgumentNullException.ThrowIfNull(newConfig);

        classifier = new PlayerClassifier(newConfig);
        bool statusChanged = false;
        List<NowPlayingEvent> stoppedEvents = [];
        List<string> toRemove = [];

        foreach (KeyValuePair<string, SessionEngine> pair in engines.OrderBy(p => p.Key, StringComparer.OrdinalIgnoreCase))
        {
            PlayerDecision decision = classifier.Classify(pair.Key, MediaKind.Music);
            if (decision.Bucket != PlayerBucket.Allowed)
            {
                NowPlayingEvent? stopped = pair.Value.ForceStopWithoutClosing(now);
                if (stopped is not null)
                {
                    stoppedEvents.Add(stopped);
                }

                toRemove.Add(pair.Key);
                statusChanged = true;
            }
            else if (pair.Value.UpdateDisplayName(decision.DisplayName))
            {
                statusChanged = true;
            }
        }

        foreach (string appId in toRemove)
        {
            engines.Remove(appId);
        }

        List<string> unknownToRemove = [];
        foreach (string appId in unknownPlayers.Keys)
        {
            if (classifier.Classify(appId, MediaKind.Music).Bucket != PlayerBucket.Unknown)
            {
                unknownToRemove.Add(appId);
            }
        }

        foreach (string appId in unknownToRemove)
        {
            unknownPlayers.Remove(appId);
            statusChanged = true;
        }

        return new CoordinatorOutput(Array.Empty<ClosedPlay>(), stoppedEvents, statusChanged);
    }

    /// <summary>
    /// Shuts down all tracked engines, closing eligible active plays and emitting stopped events.
    /// </summary>
    /// <param name="now">Shutdown timestamp.</param>
    /// <returns>All closed plays and stopped now-playing events produced during shutdown.</returns>
    public CoordinatorOutput Shutdown(DateTimeOffset now)
    {
        List<ClosedPlay> closedPlays = [];
        List<NowPlayingEvent> nowPlayingEvents = [];
        bool statusChanged = false;

        foreach (KeyValuePair<string, SessionEngine> pair in engines.OrderBy(p => p.Key, StringComparer.OrdinalIgnoreCase))
        {
            SessionEngineResult result = pair.Value.Shutdown(now);
            if (result.ClosedPlay is not null)
            {
                closedPlays.Add(result.ClosedPlay);
            }

            if (result.NowPlaying is not null)
            {
                nowPlayingEvents.Add(result.NowPlaying);
                statusChanged = true;
            }
        }

        return new CoordinatorOutput(closedPlays, nowPlayingEvents, statusChanged);
    }

    private static string FormatState(PlaybackState state)
    {
        return state switch
        {
            PlaybackState.Playing => "playing",
            PlaybackState.Paused => "paused",
            PlaybackState.Buffering => "buffering",
            _ => "stopped",
        };
    }

    private static string? NormalizeSample(string? value, string? existing)
    {
        return string.IsNullOrWhiteSpace(value) ? existing : value.Trim();
    }

    private CoordinatorOutput HandleUnknownSnapshot(string normalizedAppId, SmtcSnapshot snapshot)
    {
        if (snapshot.State != PlaybackState.Playing || normalizedAppId.Length == 0)
        {
            return EmptyOutput;
        }

        long observedUnix = snapshot.ObservedAt.ToUnixTimeSeconds();
        if (unknownPlayers.TryGetValue(normalizedAppId, out UnknownPlayerEntry? existing))
        {
            unknownPlayers[normalizedAppId] = existing with
            {
                LastSeenAt = observedUnix,
                SampleTitle = NormalizeSample(snapshot.Title, existing.SampleTitle),
                SampleArtist = NormalizeSample(snapshot.Artist, existing.SampleArtist),
            };
        }
        else
        {
            if (unknownPlayers.Count >= MaxUnknownPlayers)
            {
                EvictOldestUnknown();
            }

            unknownPlayers[normalizedAppId] = new UnknownPlayerEntry(
                AppId: normalizedAppId,
                FirstSeenAt: observedUnix,
                LastSeenAt: observedUnix,
                SampleTitle: NormalizeSample(snapshot.Title, null),
                SampleArtist: NormalizeSample(snapshot.Artist, null));
        }

        return new CoordinatorOutput(Array.Empty<ClosedPlay>(), Array.Empty<NowPlayingEvent>(), true);
    }

    private void EvictOldestUnknown()
    {
        string oldestKey = unknownPlayers
            .OrderBy(pair => pair.Value.LastSeenAt)
            .ThenBy(pair => pair.Key, StringComparer.OrdinalIgnoreCase)
            .First()
            .Key;
        unknownPlayers.Remove(oldestKey);
    }
}
