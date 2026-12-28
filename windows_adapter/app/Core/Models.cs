using System;

namespace WindowsAdapter.Core;

/// <summary>
/// Media playback type reported by a Windows SMTC session.
/// </summary>
internal enum MediaKind
{
    /// <summary>
    /// Playback type was not specified by the media session.
    /// </summary>
    Unknown,

    /// <summary>
    /// Audio/music playback.
    /// </summary>
    Music,

    /// <summary>
    /// Video playback.
    /// </summary>
    Video,

    /// <summary>
    /// Image slideshow or static media.
    /// </summary>
    Image,
}

/// <summary>
/// Normalized playback transport state for an SMTC session.
/// </summary>
internal enum PlaybackState
{
    /// <summary>
    /// Playback is stopped or closed.
    /// </summary>
    Stopped,

    /// <summary>
    /// Media is actively playing.
    /// </summary>
    Playing,

    /// <summary>
    /// Playback is paused.
    /// </summary>
    Paused,

    /// <summary>
    /// Playback is buffering or changing tracks.
    /// </summary>
    Buffering,
}

/// <summary>
/// Classification bucket assigned to a media player application.
/// </summary>
internal enum PlayerBucket
{
    /// <summary>
    /// Player is allowed to submit scrobbles and now-playing updates.
    /// </summary>
    Allowed,

    /// <summary>
    /// Player is explicitly ignored and produces no events.
    /// </summary>
    Ignored,

    /// <summary>
    /// Player is neither allowed nor ignored and is surfaced for user triage.
    /// </summary>
    Unknown,
}

/// <summary>
/// Point-in-time snapshot of a Windows SMTC media session.
/// </summary>
/// <param name="AppId">Raw Windows source app user model ID or executable identifier.</param>
/// <param name="MediaKind">Media type reported by the session.</param>
/// <param name="State">Current playback transport state.</param>
/// <param name="Title">Track title.</param>
/// <param name="Artist">Track artist.</param>
/// <param name="AlbumTitle">Album title.</param>
/// <param name="AlbumArtist">Album artist.</param>
/// <param name="TrackNumber">One-based track number, or zero when unknown.</param>
/// <param name="AlbumTrackCount">Total tracks on the album, or zero when unknown.</param>
/// <param name="Genre">Primary genre, or <see langword="null"/> when unavailable.</param>
/// <param name="PositionSeconds">Playback position in seconds at <paramref name="LastUpdatedAt"/>.</param>
/// <param name="DurationSeconds">Total track duration in seconds.</param>
/// <param name="PlaybackRate">Playback speed multiplier.</param>
/// <param name="LastUpdatedAt">Timestamp when the session last updated timeline properties.</param>
/// <param name="ObservedAt">Timestamp when the adapter observed this snapshot.</param>
internal sealed record SmtcSnapshot(
    string AppId,
    MediaKind MediaKind,
    PlaybackState State,
    string Title,
    string Artist,
    string AlbumTitle,
    string AlbumArtist,
    int TrackNumber,
    int AlbumTrackCount,
    string? Genre,
    double PositionSeconds,
    double DurationSeconds,
    double PlaybackRate,
    DateTimeOffset LastUpdatedAt,
    DateTimeOffset ObservedAt);

/// <summary>
/// User-configured rule allowing a media player application.
/// </summary>
/// <param name="AppId">Application identifier, executable basename, or MSIX package family prefix.</param>
/// <param name="DisplayName">Optional friendly display name overriding the default.</param>
internal sealed record PlayerRule(string AppId, string? DisplayName);

/// <summary>
/// Result of classifying a media session's source application and media kind.
/// </summary>
/// <param name="Bucket">Assigned classification bucket.</param>
/// <param name="NormalizedAppId">Normalized application identifier used for matching and reporting.</param>
/// <param name="DisplayName">Friendly display name for the player.</param>
internal sealed record PlayerDecision(PlayerBucket Bucket, string NormalizedAppId, string DisplayName);

/// <summary>
/// Summary of an active allowed media player reported in adapter status.
/// </summary>
/// <param name="AppId">Normalized application identifier.</param>
/// <param name="Name">Friendly display name.</param>
/// <param name="State">String representation of the current playback state.</param>
internal sealed record ActivePlayerEntry(string AppId, string Name, string State);

/// <summary>
/// Summary of an unclassified media player observed by the adapter.
/// </summary>
/// <param name="AppId">Normalized application identifier.</param>
/// <param name="FirstSeenAt">Unix timestamp in seconds when first observed.</param>
/// <param name="LastSeenAt">Unix timestamp in seconds when most recently observed.</param>
/// <param name="SampleTitle">Most recent non-empty track title, or <see langword="null"/>.</param>
/// <param name="SampleArtist">Most recent non-empty track artist, or <see langword="null"/>.</param>
internal sealed record UnknownPlayerEntry(
    string AppId,
    long FirstSeenAt,
    long LastSeenAt,
    string? SampleTitle,
    string? SampleArtist);
