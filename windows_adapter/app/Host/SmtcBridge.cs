using System;
using System.Collections.Generic;
using System.Diagnostics.CodeAnalysis;
using System.Runtime.InteropServices;
using System.Threading;
using System.Threading.Channels;
using System.Threading.Tasks;
using Windows.Media;
using Windows.Media.Control;
using WindowsAdapter.Core;

namespace WindowsAdapter.Host;

/// <summary>
/// Bridges Windows System Media Transport Controls (SMTC) sessions and events into a bounded
/// <see cref="Channel{T}"/> of <see cref="SmtcSnapshot"/> values so WinRT callbacks never block.
/// </summary>
[ExcludeFromCodeCoverage(Justification = "Wraps live Windows Runtime SMTC COM APIs that require an interactive Windows desktop session.")]
internal sealed class SmtcBridge : IDisposable
{
    private const int ChannelCapacity = 256;
    private static readonly TimeSpan MediaPropertiesTimeout = TimeSpan.FromSeconds(5);

    private readonly Channel<SmtcSnapshot> channel;
    private readonly GlobalSystemMediaTransportControlsSessionManager manager;
    private readonly Dictionary<string, TrackedSession> trackedSessions = new(StringComparer.OrdinalIgnoreCase);
    private readonly CancellationTokenSource disposeCts = new();
    private readonly object gate = new();
    private bool disposed;

    private SmtcBridge(GlobalSystemMediaTransportControlsSessionManager manager)
    {
        this.manager = manager;
        channel = Channel.CreateBounded<SmtcSnapshot>(new BoundedChannelOptions(ChannelCapacity)
        {
            FullMode = BoundedChannelFullMode.DropOldest,
            SingleReader = true,
            SingleWriter = false,
        });

        this.manager.SessionsChanged += OnSessionsChanged;
        RefreshSessions();
    }

    /// <summary>
    /// Gets the reader side of the bounded snapshot channel consumed by the host loop.
    /// </summary>
    public ChannelReader<SmtcSnapshot> Reader => channel.Reader;

    /// <summary>
    /// Requests the Windows SMTC session manager and subscribes to active and future sessions.
    /// </summary>
    /// <param name="cancellationToken">Cancellation token limiting startup wait.</param>
    /// <returns>An initialized <see cref="SmtcBridge"/> instance.</returns>
    public static async Task<SmtcBridge> ConnectAsync(CancellationToken cancellationToken)
    {
        cancellationToken.ThrowIfCancellationRequested();
        GlobalSystemMediaTransportControlsSessionManager sessionManager =
            await GlobalSystemMediaTransportControlsSessionManager
                .RequestAsync()
                .AsTask(cancellationToken)
                .ConfigureAwait(false);
        return new SmtcBridge(sessionManager);
    }

    /// <inheritdoc/>
    public void Dispose()
    {
        List<TrackedSession> toDetach;
        lock (gate)
        {
            if (disposed)
            {
                return;
            }

            disposed = true;
            disposeCts.Cancel();
            toDetach = [.. trackedSessions.Values];
            trackedSessions.Clear();
        }

        try
        {
            manager.SessionsChanged -= OnSessionsChanged;
        }
        catch (Exception ex) when (IsWinRtDisconnect(ex))
        {
            // Ignore shutdown races when the WinRT SMTC service has already disconnected.
        }

        foreach (TrackedSession tracked in toDetach)
        {
            tracked.Unsubscribe();
        }

        channel.Writer.TryComplete();
        disposeCts.Dispose();
    }

    private static bool IsWinRtDisconnect(Exception ex)
    {
        return ex is COMException or InvalidOperationException or ObjectDisposedException or OperationCanceledException;
    }

    private static MediaKind MapMediaKind(MediaPlaybackType? playbackType)
    {
        return playbackType switch
        {
            MediaPlaybackType.Music => MediaKind.Music,
            MediaPlaybackType.Video => MediaKind.Video,
            MediaPlaybackType.Image => MediaKind.Image,
            _ => MediaKind.Unknown,
        };
    }

    private static PlaybackState MapPlaybackState(GlobalSystemMediaTransportControlsSessionPlaybackStatus? status)
    {
        return status switch
        {
            GlobalSystemMediaTransportControlsSessionPlaybackStatus.Playing => PlaybackState.Playing,
            GlobalSystemMediaTransportControlsSessionPlaybackStatus.Paused => PlaybackState.Paused,
            GlobalSystemMediaTransportControlsSessionPlaybackStatus.Changing => PlaybackState.Buffering,
            _ => PlaybackState.Stopped,
        };
    }

    private static string? PickFirstGenre(IReadOnlyList<string>? genres)
    {
        if (genres is null)
        {
            return null;
        }

        for (int i = 0; i < genres.Count; i++)
        {
            string? candidate = genres[i];
            if (!string.IsNullOrWhiteSpace(candidate))
            {
                return candidate.Trim();
            }
        }

        return null;
    }

    private static double NormalizePlaybackRate(double? rawRate)
    {
        if (!rawRate.HasValue || double.IsNaN(rawRate.Value) || double.IsInfinity(rawRate.Value) || rawRate.Value <= 0.0)
        {
            return 1.0;
        }

        return rawRate.Value;
    }

    private static SmtcSnapshot BuildStoppedSnapshot(string appId, DateTimeOffset observedAt)
    {
        return new SmtcSnapshot(
            AppId: appId,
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
            LastUpdatedAt: observedAt,
            ObservedAt: observedAt);
    }

    private void OnSessionsChanged(
        GlobalSystemMediaTransportControlsSessionManager sender,
        SessionsChangedEventArgs args)
    {
        RefreshSessions();
    }

    private void RefreshSessions()
    {
        IReadOnlyList<GlobalSystemMediaTransportControlsSession> currentSessions;
        try
        {
            currentSessions = manager.GetSessions();
        }
        catch (Exception ex) when (IsWinRtDisconnect(ex))
        {
            return;
        }

        Dictionary<string, GlobalSystemMediaTransportControlsSession> seen = new(StringComparer.OrdinalIgnoreCase);
        for (int i = 0; i < currentSessions.Count; i++)
        {
            GlobalSystemMediaTransportControlsSession session = currentSessions[i];
            string appId;
            try
            {
                appId = session.SourceAppUserModelId ?? string.Empty;
            }
            catch (Exception ex) when (IsWinRtDisconnect(ex))
            {
                continue;
            }

            if (!string.IsNullOrWhiteSpace(appId))
            {
                seen[appId] = session;
            }
        }

        List<TrackedSession> removed = [];
        List<KeyValuePair<string, GlobalSystemMediaTransportControlsSession>> toSubscribe = [];

        lock (gate)
        {
            if (disposed)
            {
                return;
            }

            List<string> staleKeys = [];
            foreach (KeyValuePair<string, TrackedSession> pair in trackedSessions)
            {
                if (!seen.TryGetValue(pair.Key, out GlobalSystemMediaTransportControlsSession? current)
                    || !ReferenceEquals(pair.Value.Session, current))
                {
                    staleKeys.Add(pair.Key);
                    removed.Add(pair.Value);
                }
            }

            foreach (string key in staleKeys)
            {
                trackedSessions.Remove(key);
            }

            foreach (KeyValuePair<string, GlobalSystemMediaTransportControlsSession> pair in seen)
            {
                if (!trackedSessions.ContainsKey(pair.Key))
                {
                    toSubscribe.Add(pair);
                }
            }
        }

        // Subscribe to WinRT COM events outside lock (gate) so callbacks or disconnects never deadlock.
        List<TrackedSession> subscribed = [];
        foreach (KeyValuePair<string, GlobalSystemMediaTransportControlsSession> pair in toSubscribe)
        {
            TrackedSession? tracked = TrySubscribeSession(pair.Key, pair.Value);
            if (tracked is not null)
            {
                subscribed.Add(tracked);
            }
        }

        List<TrackedSession> discarded = [];
        List<GlobalSystemMediaTransportControlsSession> added = [];
        lock (gate)
        {
            foreach (TrackedSession tracked in subscribed)
            {
                if (disposed || trackedSessions.ContainsKey(tracked.AppId))
                {
                    discarded.Add(tracked);
                }
                else
                {
                    trackedSessions[tracked.AppId] = tracked;
                    added.Add(tracked.Session);
                }
            }
        }

        foreach (TrackedSession extra in discarded)
        {
            extra.Unsubscribe();
        }

        DateTimeOffset now = DateTimeOffset.UtcNow;
        foreach (TrackedSession oldSession in removed)
        {
            oldSession.Unsubscribe();
            if (!seen.ContainsKey(oldSession.AppId))
            {
                channel.Writer.TryWrite(BuildStoppedSnapshot(oldSession.AppId, now));
            }
        }

        foreach (GlobalSystemMediaTransportControlsSession newSession in added)
        {
            _ = CaptureSessionSafelyAsync(newSession);
        }
    }

    private TrackedSession? TrySubscribeSession(
        string appId,
        GlobalSystemMediaTransportControlsSession session)
    {
        TrackedSession tracked = new(appId, session, this);
        try
        {
            tracked.Subscribe();
            return tracked;
        }
        catch (Exception ex) when (IsWinRtDisconnect(ex))
        {
            tracked.Unsubscribe();
            return null;
        }
    }

    private async Task CaptureSessionSafelyAsync(GlobalSystemMediaTransportControlsSession session)
    {
        try
        {
            SmtcSnapshot? snapshot = await CaptureSnapshotAsync(session).ConfigureAwait(false);
            if (snapshot is not null)
            {
                channel.Writer.TryWrite(snapshot);
            }
        }
        catch (Exception ex) when (IsWinRtDisconnect(ex))
        {
            // Session closed, timed out, or disconnected while reading properties; SessionsChanged handles cleanup.
        }
#pragma warning disable CA1031 // Fire-and-forget WinRT event handler must log and contain unexpected failures.
        catch (Exception ex)
        {
            await Console.Error
                .WriteLineAsync($"WARN: SMTC snapshot capture failed: {ex.GetType().Name}: {ex.Message}")
                .ConfigureAwait(false);
        }
#pragma warning restore CA1031
    }

    private async Task<SmtcSnapshot?> CaptureSnapshotAsync(GlobalSystemMediaTransportControlsSession session)
    {
        CancellationToken disposeToken;
        lock (gate)
        {
            if (disposed)
            {
                return null;
            }

            disposeToken = disposeCts.Token;
        }

        using CancellationTokenSource timeoutCts = CancellationTokenSource.CreateLinkedTokenSource(disposeToken);
        timeoutCts.CancelAfter(MediaPropertiesTimeout);

        string appId = session.SourceAppUserModelId ?? string.Empty;
        if (string.IsNullOrWhiteSpace(appId))
        {
            return null;
        }

        GlobalSystemMediaTransportControlsSessionMediaProperties? media =
            await session.TryGetMediaPropertiesAsync().AsTask(timeoutCts.Token).ConfigureAwait(false);
        GlobalSystemMediaTransportControlsSessionPlaybackInfo? playback = session.GetPlaybackInfo();
        GlobalSystemMediaTransportControlsSessionTimelineProperties? timeline = session.GetTimelineProperties();

        DateTimeOffset observedAt = DateTimeOffset.UtcNow;
        MediaKind kind = MapMediaKind(playback?.PlaybackType ?? media?.PlaybackType);
        PlaybackState state = MapPlaybackState(playback?.PlaybackStatus);
        double positionSeconds = timeline is not null
            ? Math.Max(0.0, (timeline.Position - timeline.StartTime).TotalSeconds)
            : 0.0;
        double durationSeconds = timeline is not null
            ? Math.Max(0.0, (timeline.EndTime - timeline.StartTime).TotalSeconds)
            : 0.0;
        DateTimeOffset lastUpdatedAt = timeline is not null && timeline.LastUpdatedTime != default
            ? timeline.LastUpdatedTime
            : observedAt;

        return new SmtcSnapshot(
            AppId: appId,
            MediaKind: kind,
            State: state,
            Title: media?.Title ?? string.Empty,
            Artist: media?.Artist ?? string.Empty,
            AlbumTitle: media?.AlbumTitle ?? string.Empty,
            AlbumArtist: media?.AlbumArtist ?? string.Empty,
            TrackNumber: media?.TrackNumber ?? 0,
            AlbumTrackCount: media?.AlbumTrackCount ?? 0,
            Genre: PickFirstGenre(media?.Genres),
            PositionSeconds: positionSeconds,
            DurationSeconds: durationSeconds,
            PlaybackRate: NormalizePlaybackRate(playback?.PlaybackRate),
            LastUpdatedAt: lastUpdatedAt,
            ObservedAt: observedAt);
    }

    private sealed class TrackedSession
    {
        private readonly SmtcBridge owner;

        public TrackedSession(
            string appId,
            GlobalSystemMediaTransportControlsSession session,
            SmtcBridge owner)
        {
            AppId = appId;
            Session = session;
            this.owner = owner;
        }

        public string AppId { get; }

        public GlobalSystemMediaTransportControlsSession Session { get; }

        public void Subscribe()
        {
            Session.MediaPropertiesChanged += OnMediaPropertiesChanged;
            Session.PlaybackInfoChanged += OnPlaybackInfoChanged;
            Session.TimelinePropertiesChanged += OnTimelinePropertiesChanged;
        }

        public void Unsubscribe()
        {
            try
            {
                Session.MediaPropertiesChanged -= OnMediaPropertiesChanged;
                Session.PlaybackInfoChanged -= OnPlaybackInfoChanged;
                Session.TimelinePropertiesChanged -= OnTimelinePropertiesChanged;
            }
            catch (Exception ex) when (IsWinRtDisconnect(ex))
            {
                // Ignore disconnect errors when detaching from an exited player's session.
            }
        }

        private void OnMediaPropertiesChanged(
            GlobalSystemMediaTransportControlsSession sender,
            MediaPropertiesChangedEventArgs args)
        {
            _ = owner.CaptureSessionSafelyAsync(sender);
        }

        private void OnPlaybackInfoChanged(
            GlobalSystemMediaTransportControlsSession sender,
            PlaybackInfoChangedEventArgs args)
        {
            _ = owner.CaptureSessionSafelyAsync(sender);
        }

        private void OnTimelinePropertiesChanged(
            GlobalSystemMediaTransportControlsSession sender,
            TimelinePropertiesChangedEventArgs args)
        {
            _ = owner.CaptureSessionSafelyAsync(sender);
        }
    }
}
