using System;
using System.IO;
using System.Text;
using System.Text.Json;
using Xunit;

namespace WindowsAdapter.Core.Tests;

public sealed class RecordBuilderTests
{
    private static readonly DateTimeOffset BaseTime = new(2025, 1, 1, 0, 0, 0, TimeSpan.Zero);

    [Fact]
    public void BuildMethods_ThrowOnNullArguments()
    {
        AdapterConfig config = MakeConfig();
        SmtcSnapshot track = MakeTrack();
        ClosedPlay play = new("Spotify", "11111111-2222-3333-4444-555555555555", 1, BaseTime.ToUnixTimeSeconds(), 120, track);
        NowPlayingEvent evt = new("Spotify", "11111111-2222-3333-4444-555555555555", PlaybackState.Playing, 10.0, 1.0, BaseTime.ToUnixTimeSeconds(), track);

        Assert.Throws<ArgumentNullException>(() => RecordBuilder.BuildSingleListenJson(null!, config));
        Assert.Throws<ArgumentNullException>(() => RecordBuilder.BuildSingleListenJson(play, null!));
        Assert.Throws<ArgumentNullException>(() => RecordBuilder.BuildNowPlayingJson(null!, config));
        Assert.Throws<ArgumentNullException>(() => RecordBuilder.BuildNowPlayingJson(evt, null!));
    }

    [Fact]
    public void BuildSingleListenJson_MatchesGoldenSingleFullByteForByte()
    {
        AdapterConfig config = MakeConfig(device: "Study PC", deviceType: "desktop");
        SmtcSnapshot track = MakeTrack(
            title: "Morning Light",
            artist: "The Example Band",
            album: "First Light",
            albumArtist: "Various Artists",
            trackNumber: 3,
            albumTrackCount: 12,
            genre: "Indie Rock",
            duration: 215.0);
        ClosedPlay play = new(
            MediaPlayer: "Spotify",
            PlayId: "11111111-2222-3333-4444-555555555555",
            Piece: 1,
            ListenedAtUnix: 1735689600,
            DurationPlayedSeconds: 214,
            Track: track);

        byte[] actual = RecordBuilder.BuildSingleListenJson(play, config);
        byte[] expected = ReadGoldenBytes("single_full.json");

        Assert.Equal(expected, actual);
    }

    [Fact]
    public void BuildSingleListenJson_MatchesGoldenSingleMinimalByteForByte()
    {
        AdapterConfig config = MakeConfig();
        SmtcSnapshot track = MakeTrack(
            title: "Untitled Sketch",
            artist: "Solo Artist",
            album: string.Empty,
            albumArtist: "Solo Artist",
            trackNumber: 0,
            albumTrackCount: 0,
            genre: null,
            duration: 0.0);
        ClosedPlay play = new(
            MediaPlayer: "foobar2000",
            PlayId: "22222222-3333-4444-5555-666666666666",
            Piece: 1,
            ListenedAtUnix: 1735689600,
            DurationPlayedSeconds: 45,
            Track: track);

        byte[] actual = RecordBuilder.BuildSingleListenJson(play, config);
        byte[] expected = ReadGoldenBytes("single_minimal.json");

        Assert.Equal(expected, actual);
    }

    [Fact]
    public void BuildSingleListenJson_MatchesGoldenSinglePiece2ByteForByte()
    {
        AdapterConfig config = MakeConfig(device: "Study PC", deviceType: "desktop");
        SmtcSnapshot track = MakeTrack(
            title: "Morning Light",
            artist: "The Example Band",
            album: "First Light",
            albumArtist: string.Empty,
            trackNumber: 3,
            albumTrackCount: 12,
            genre: "Indie Rock",
            duration: 215.0);
        ClosedPlay play = new(
            MediaPlayer: "Spotify",
            PlayId: "11111111-2222-3333-4444-555555555555",
            Piece: 2,
            ListenedAtUnix: 1735691400,
            DurationPlayedSeconds: 95,
            Track: track);

        byte[] actual = RecordBuilder.BuildSingleListenJson(play, config);
        byte[] expected = ReadGoldenBytes("single_piece2.json");

        Assert.Equal(expected, actual);
    }

    [Fact]
    public void BuildNowPlayingJson_MatchesGoldenPlayingPausedAndStoppedByteForByte()
    {
        AdapterConfig withDevice = MakeConfig(device: "Study PC", deviceType: "desktop");
        AdapterConfig noDevice = MakeConfig();
        SmtcSnapshot fullTrack = MakeTrack(
            title: "Morning Light",
            artist: "The Example Band",
            album: "First Light",
            duration: 215.0);
        SmtcSnapshot noAlbumTrack = MakeTrack(
            title: "Morning Light",
            artist: "The Example Band",
            album: string.Empty,
            duration: 0.0);

        byte[] playing = RecordBuilder.BuildNowPlayingJson(
            new NowPlayingEvent("Spotify", "11111111-2222-3333-4444-555555555555", PlaybackState.Playing, 42.5, 1.0, 1735689642, fullTrack),
            withDevice);
        byte[] paused = RecordBuilder.BuildNowPlayingJson(
            new NowPlayingEvent("Spotify", "11111111-2222-3333-4444-555555555555", PlaybackState.Paused, 120.0, 1.0, 1735689720, fullTrack),
            noDevice);
        byte[] stopped = RecordBuilder.BuildNowPlayingJson(
            new NowPlayingEvent("Spotify", "11111111-2222-3333-4444-555555555555", PlaybackState.Stopped, 0.0, 1.0, 1735689900, noAlbumTrack),
            noDevice);

        Assert.Equal(ReadGoldenBytes("now_playing_playing.json"), playing);
        Assert.Equal(ReadGoldenBytes("now_playing_paused.json"), paused);
        Assert.Equal(ReadGoldenBytes("now_playing_stopped.json"), stopped);
    }

    [Fact]
    public void BuildNowPlayingJson_HandlesBufferingRateClampingAndInvalidState()
    {
        AdapterConfig config = MakeConfig();
        SmtcSnapshot track = MakeTrack(duration: 180.0);

        byte[] buffering = RecordBuilder.BuildNowPlayingJson(
            new NowPlayingEvent("Spotify", "11111111-2222-3333-4444-555555555555", PlaybackState.Buffering, -5.0, 0.0, 1735689600, track),
            config);
        using JsonDocument doc = JsonDocument.Parse(buffering);
        JsonElement info = doc.RootElement.GetProperty("payload")[0].GetProperty("track_metadata").GetProperty("additional_info");

        Assert.Equal("buffering", info.GetProperty("ls_state").GetString());
        Assert.Equal(0.0, info.GetProperty("ls_position_seconds").GetDouble());
        Assert.Equal(1.0, info.GetProperty("ls_rate").GetDouble());
        Assert.False(info.TryGetProperty("ls_source", out _));
        Assert.False(info.TryGetProperty("ls_file_path", out _));
        Assert.False(info.TryGetProperty("ls_catalog_id", out _));
        Assert.False(info.TryGetProperty("ls_catalog_provider", out _));
        Assert.False(info.TryGetProperty("ls_artwork_url", out _));

        byte[] highRate = RecordBuilder.BuildNowPlayingJson(
            new NowPlayingEvent("Spotify", "AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE", PlaybackState.Playing, 10.0, 32.0, 1735689600, track),
            config);
        using JsonDocument highDoc = JsonDocument.Parse(highRate);
        JsonElement highInfo = highDoc.RootElement.GetProperty("payload")[0].GetProperty("track_metadata").GetProperty("additional_info");
        Assert.Equal(16.0, highInfo.GetProperty("ls_rate").GetDouble());
        Assert.Equal("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", highInfo.GetProperty("ls_play_id").GetString());

        Assert.Throws<ArgumentOutOfRangeException>(() => RecordBuilder.BuildNowPlayingJson(
            new NowPlayingEvent("Spotify", "11111111-2222-3333-4444-555555555555", (PlaybackState)999, 0.0, 1.0, 1735689600, track),
            config));
    }

    [Fact]
    public void BuildMethods_EnforceMaxListenBytesOnPayloadZeroObject()
    {
        AdapterConfig config = MakeConfig();
        string hugeTitle = new('A', RecordBuilder.MaxListenBytes);
        SmtcSnapshot hugeTrack = MakeTrack(title: hugeTitle);
        ClosedPlay hugePlay = new("Spotify", "11111111-2222-3333-4444-555555555555", 1, 1735689600, 60, hugeTrack);
        NowPlayingEvent hugeEvt = new("Spotify", "11111111-2222-3333-4444-555555555555", PlaybackState.Playing, 10.0, 1.0, 1735689600, hugeTrack);

        Assert.Throws<InvalidDataException>(() => RecordBuilder.BuildSingleListenJson(hugePlay, config));
        Assert.Throws<InvalidDataException>(() => RecordBuilder.BuildNowPlayingJson(hugeEvt, config));

        // Exact boundary on payload[0]: 10,240 bytes succeeds; 10,241 bytes throws even though envelope < 14,336.
        SmtcSnapshot baseTrack = MakeTrack(title: "X");
        ClosedPlay basePlay = new("Spotify", "11111111-2222-3333-4444-555555555555", 1, 1735689600, 60, baseTrack);
        byte[] baseJson = RecordBuilder.BuildSingleListenJson(basePlay, config);
        int baseListenBytes;
        using (JsonDocument doc = JsonDocument.Parse(baseJson))
        {
            baseListenBytes = Encoding.UTF8.GetByteCount(doc.RootElement.GetProperty("payload")[0].GetRawText());
        }

        int padToExactLimit = RecordBuilder.MaxListenBytes - baseListenBytes + 1;
        ClosedPlay exactPlay = basePlay with { Track = MakeTrack(title: new string('B', padToExactLimit)) };
        byte[] exactJson = RecordBuilder.BuildSingleListenJson(exactPlay, config);
        using (JsonDocument exactDoc = JsonDocument.Parse(exactJson))
        {
            int actualBytes = Encoding.UTF8.GetByteCount(exactDoc.RootElement.GetProperty("payload")[0].GetRawText());
            Assert.Equal(RecordBuilder.MaxListenBytes, actualBytes);
        }

        ClosedPlay oneByteOverPlay = basePlay with { Track = MakeTrack(title: new string('B', padToExactLimit + 1)) };
        Assert.Throws<InvalidDataException>(() => RecordBuilder.BuildSingleListenJson(oneByteOverPlay, config));
    }

    private static AdapterConfig MakeConfig(string? device = null, string? deviceType = null)
    {
        AdapterConfig defaults = AdapterConfigLoader.Defaults("home");
        return defaults with
        {
            Device = device,
            DeviceType = deviceType,
        };
    }

    private static SmtcSnapshot MakeTrack(
        string title = "Track",
        string artist = "Artist",
        string album = "Album",
        string albumArtist = "",
        int trackNumber = 1,
        int albumTrackCount = 10,
        string? genre = "Rock",
        double duration = 200.0)
    {
        return new SmtcSnapshot(
            AppId: "Spotify.exe",
            MediaKind: MediaKind.Music,
            State: PlaybackState.Playing,
            Title: title,
            Artist: artist,
            AlbumTitle: album,
            AlbumArtist: albumArtist,
            TrackNumber: trackNumber,
            AlbumTrackCount: albumTrackCount,
            Genre: genre,
            PositionSeconds: 0.0,
            DurationSeconds: duration,
            PlaybackRate: 1.0,
            LastUpdatedAt: BaseTime,
            ObservedAt: BaseTime);
    }

    private static byte[] ReadGoldenBytes(string fileName)
    {
        DirectoryInfo? dir = new(AppContext.BaseDirectory);
        while (dir is not null)
        {
            string candidate = Path.Combine(dir.FullName, "tests", "golden", fileName);
            if (File.Exists(candidate))
            {
                string text = File.ReadAllText(candidate, Encoding.UTF8).TrimEnd('\r', '\n');
                return Encoding.UTF8.GetBytes(text);
            }

            dir = dir.Parent;
        }

        throw new FileNotFoundException($"Could not locate golden fixture '{fileName}'.");
    }
}
