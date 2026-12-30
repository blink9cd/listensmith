using System;
using System.Globalization;
using System.IO;
using System.Text.Json;

namespace WindowsAdapter.Core;

/// <summary>
/// Builds Listensmith contract-compliant UTF-8 JSON payloads for single listens and now-playing updates.
/// </summary>
internal static class RecordBuilder
{
    /// <summary>
    /// Submission client identifier written to every record's <c>additional_info</c>.
    /// </summary>
    public const string SubmissionClient = "listensmith-windows";

    /// <summary>
    /// Submission client version written to every record's <c>additional_info</c>.
    /// </summary>
    public const string SubmissionClientVersion = "0.1.0";

    /// <summary>
    /// Maximum allowed UTF-8 byte length for the serialized listen object (<c>payload[0]</c>),
    /// matching <c>max_listen_size</c> in <c>contract/defaults.json</c>.
    /// </summary>
    public const int MaxListenBytes = 10240;

    private const int MaxDurationSeconds = 2073600;
    private const int MaxTrackCount = 9999;
    private const double MaxPlaybackRate = 16.0;

    /// <summary>
    /// Serializes a <see cref="ClosedPlay"/> into a contract-compliant <c>single</c> listen JSON payload.
    /// </summary>
    /// <param name="play">Completed play to serialize.</param>
    /// <param name="config">Adapter configuration supplying optional device metadata.</param>
    /// <returns>UTF-8 JSON bytes.</returns>
    /// <exception cref="InvalidDataException">Thrown when the serialized <c>payload[0]</c> object exceeds <see cref="MaxListenBytes"/>.</exception>
    public static byte[] BuildSingleListenJson(ClosedPlay play, AdapterConfig config)
    {
        ArgumentNullException.ThrowIfNull(play);
        ArgumentNullException.ThrowIfNull(config);

        using MemoryStream buffer = new();
        long listenByteLength;
        using (Utf8JsonWriter writer = new(buffer))
        {
            writer.WriteStartObject();
            writer.WriteString("listen_type", "single");
            writer.WriteStartArray("payload");
            writer.Flush();
            long listenStart = buffer.Length;
            writer.WriteStartObject();
            writer.WriteNumber("listened_at", play.ListenedAtUnix);

            WriteTrackMetadata(writer, play.Track, () =>
            {
                string artist = play.Track.Artist.Trim();
                writer.WriteString("submission_client", SubmissionClient);
                writer.WriteString("submission_client_version", SubmissionClientVersion);
                writer.WriteString("media_player", play.MediaPlayer.Trim());
                writer.WriteString("ls_play_id", LowercaseAscii(play.PlayId));
                writer.WriteNumber("ls_piece", play.Piece);
                writer.WriteNumber("duration_played", Math.Clamp(play.DurationPlayedSeconds, 0, MaxDurationSeconds));

                WriteOptionalDuration(writer, play.Track.DurationSeconds);

                string albumArtist = play.Track.AlbumArtist.Trim();
                if (albumArtist.Length > 0 && !string.Equals(albumArtist, artist, StringComparison.Ordinal))
                {
                    writer.WriteString("ls_album_artist", albumArtist);
                }

                if (play.Track.TrackNumber > 0)
                {
                    writer.WriteString("tracknumber", play.Track.TrackNumber.ToString(CultureInfo.InvariantCulture));
                }

                if (play.Track.AlbumTrackCount is > 0 and <= MaxTrackCount)
                {
                    writer.WriteNumber("ls_track_count", play.Track.AlbumTrackCount);
                }

                if (!string.IsNullOrWhiteSpace(play.Track.Genre))
                {
                    writer.WriteString("ls_genre", play.Track.Genre.Trim());
                }

                WriteOptionalDevice(writer, config);
            });

            writer.WriteEndObject();
            writer.Flush();
            listenByteLength = buffer.Length - listenStart;
            writer.WriteEndArray();
            writer.WriteEndObject();
        }

        return EnsureListenWithinByteLimit(buffer.ToArray(), listenByteLength);
    }

    /// <summary>
    /// Serializes a <see cref="NowPlayingEvent"/> into a contract-compliant <c>playing_now</c> JSON payload.
    /// </summary>
    /// <param name="evt">Now-playing event to serialize.</param>
    /// <param name="config">Adapter configuration supplying optional device metadata.</param>
    /// <returns>UTF-8 JSON bytes.</returns>
    /// <exception cref="InvalidDataException">Thrown when the serialized <c>payload[0]</c> object exceeds <see cref="MaxListenBytes"/>.</exception>
    public static byte[] BuildNowPlayingJson(NowPlayingEvent evt, AdapterConfig config)
    {
        ArgumentNullException.ThrowIfNull(evt);
        ArgumentNullException.ThrowIfNull(config);

        string stateName = MapPlaybackState(evt.State);
        double position = Math.Clamp(Math.Round(evt.PositionSeconds, 3, MidpointRounding.AwayFromZero), 0.0, MaxDurationSeconds);
        double rate = evt.PlaybackRate > 0.0 ? Math.Min(evt.PlaybackRate, MaxPlaybackRate) : 1.0;

        using MemoryStream buffer = new();
        long listenByteLength;
        using (Utf8JsonWriter writer = new(buffer))
        {
            writer.WriteStartObject();
            writer.WriteString("listen_type", "playing_now");
            writer.WriteStartArray("payload");
            writer.Flush();
            long listenStart = buffer.Length;
            writer.WriteStartObject();

            WriteTrackMetadata(writer, evt.Track, () =>
            {
                writer.WriteString("submission_client", SubmissionClient);
                writer.WriteString("submission_client_version", SubmissionClientVersion);
                writer.WriteString("media_player", evt.MediaPlayer.Trim());
                writer.WriteNumber("ls_position_seconds", position);
                writer.WriteString("ls_state", stateName);
                writer.WriteNumber("ls_measured_at", evt.MeasuredAtUnix);
                writer.WriteNumber("ls_rate", rate);
                writer.WriteString("ls_play_id", LowercaseAscii(evt.PlayId));

                WriteOptionalDuration(writer, evt.Track.DurationSeconds);
                WriteOptionalDevice(writer, config);
            });

            writer.WriteEndObject();
            writer.Flush();
            listenByteLength = buffer.Length - listenStart;
            writer.WriteEndArray();
            writer.WriteEndObject();
        }

        return EnsureListenWithinByteLimit(buffer.ToArray(), listenByteLength);
    }

    private static void WriteTrackMetadata(Utf8JsonWriter writer, SmtcSnapshot track, Action writeAdditionalInfo)
    {
        writer.WriteStartObject("track_metadata");
        writer.WriteString("artist_name", track.Artist.Trim());
        writer.WriteString("track_name", track.Title.Trim());

        string releaseName = track.AlbumTitle.Trim();
        if (releaseName.Length > 0)
        {
            writer.WriteString("release_name", releaseName);
        }

        writer.WriteStartObject("additional_info");
        writeAdditionalInfo();
        writer.WriteEndObject();
        writer.WriteEndObject();
    }

    private static void WriteOptionalDuration(Utf8JsonWriter writer, double durationSeconds)
    {
        int rounded = (int)Math.Round(durationSeconds, MidpointRounding.AwayFromZero);
        if (rounded > 0)
        {
            writer.WriteNumber("duration", Math.Min(rounded, MaxDurationSeconds));
        }
    }

    private static void WriteOptionalDevice(Utf8JsonWriter writer, AdapterConfig config)
    {
        if (!string.IsNullOrWhiteSpace(config.Device))
        {
            writer.WriteString("ls_device", config.Device.Trim());
        }

        if (!string.IsNullOrWhiteSpace(config.DeviceType))
        {
            writer.WriteString("ls_device_type", config.DeviceType.Trim());
        }
    }

    private static string MapPlaybackState(PlaybackState state)
    {
        return state switch
        {
            PlaybackState.Playing => "playing",
            PlaybackState.Paused => "paused",
            PlaybackState.Buffering => "buffering",
            PlaybackState.Stopped => "stopped",
            _ => throw new ArgumentOutOfRangeException(nameof(state), state, "Unsupported playback state."),
        };
    }

    private static string LowercaseAscii(string value)
    {
        return string.Create(value.Length, value, static (span, source) =>
        {
            for (int i = 0; i < source.Length; i++)
            {
                span[i] = char.ToLowerInvariant(source[i]);
            }
        });
    }

    private static byte[] EnsureListenWithinByteLimit(byte[] payload, long listenByteLength)
    {
        if (listenByteLength > MaxListenBytes)
        {
            throw new InvalidDataException(
                $"Serialized listen object size {listenByteLength} bytes exceeds limit of {MaxListenBytes} bytes.");
        }

        return payload;
    }
}
