using System;
using Xunit;

namespace WindowsAdapter.Core.Tests;

public sealed class PlayerClassifierTests
{
    [Fact]
    public void Constructor_ThrowsOnNullConfig()
    {
        Assert.Throws<ArgumentNullException>(() => new PlayerClassifier(null!));
    }

    [Theory]
    [InlineData("Spotify.exe", "Spotify")]
    [InlineData("spotify.exe", "Spotify")]
    [InlineData(@"C:\Program Files\Spotify\Spotify.exe", "Spotify")]
    [InlineData("/opt/players/Spotify.exe", "Spotify")]
    [InlineData("SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify", "Spotify")]
    [InlineData("AppleInc.AppleMusicWin_nzyj5cx40ttqa!App", "Apple Music")]
    [InlineData("iTunes.exe", "iTunes")]
    [InlineData("AppleInc.iTunes_nzyj5cx40ttqa!App", "iTunes")]
    [InlineData("TIDAL.exe", "Tidal")]
    [InlineData("Plexamp.exe", "Plexamp")]
    [InlineData("Cider.exe", "Cider")]
    [InlineData("Qobuz.exe", "Qobuz")]
    [InlineData("foobar2000.exe", "foobar2000")]
    [InlineData("MusicBee.exe", "MusicBee")]
    [InlineData("vlc.exe", "VLC")]
    [InlineData("winamp.exe", "Winamp")]
    [InlineData("AIMP.exe", "AIMP")]
    [InlineData("MediaMonkeyEngine.exe", "MediaMonkey")]
    [InlineData("MediaMonkey.exe", "MediaMonkey")]
    public void Classify_BuiltInAllowedPlayersReturnAllowedWithFriendlyName(string appId, string expectedName)
    {
        PlayerClassifier classifier = new(MakeConfig());

        PlayerDecision decision = classifier.Classify(appId, MediaKind.Music);

        Assert.Equal(PlayerBucket.Allowed, decision.Bucket);
        Assert.Equal(expectedName, decision.DisplayName);
    }

    [Theory]
    [InlineData("chrome.exe")]
    [InlineData(@"C:\Program Files\Google\Chrome\Application\chrome.exe")]
    [InlineData("msedge.exe")]
    [InlineData("firefox.exe")]
    [InlineData("brave.exe")]
    [InlineData("opera.exe")]
    [InlineData("vivaldi.exe")]
    [InlineData("arc.exe")]
    [InlineData("waterfox.exe")]
    [InlineData("Discord.exe")]
    [InlineData("ms-teams.exe")]
    [InlineData("Teams.exe")]
    [InlineData("Zoom.exe")]
    [InlineData("slack.exe")]
    public void Classify_BuiltInIgnoredPlayersReturnIgnored(string appId)
    {
        PlayerClassifier classifier = new(MakeConfig());

        PlayerDecision decision = classifier.Classify(appId, MediaKind.Music);

        Assert.Equal(PlayerBucket.Ignored, decision.Bucket);
    }

    [Theory]
    [InlineData("Video")]
    [InlineData("Image")]
    public void Classify_VideoAndImageAlwaysIgnoredEvenWhenUserAllowed(string kindName)
    {
        MediaKind kind = Enum.Parse<MediaKind>(kindName);
        PlayerClassifier classifier = new(
            MakeConfig(allowed: [new PlayerRule("Spotify.exe", "My Spotify")]));

        PlayerDecision decision = classifier.Classify("Spotify.exe", kind);

        Assert.Equal(PlayerBucket.Ignored, decision.Bucket);
    }

    [Fact]
    public void Classify_UnknownMediaKindIsAcceptedForAllowedPlayer()
    {
        PlayerClassifier classifier = new(MakeConfig());

        PlayerDecision decision = classifier.Classify("Spotify.exe", MediaKind.Unknown);

        Assert.Equal(PlayerBucket.Allowed, decision.Bucket);
        Assert.Equal("Spotify", decision.DisplayName);
    }

    [Fact]
    public void Classify_Precedence_UserAllowedBeatsUserIgnoredAndBuiltInIgnored()
    {
        PlayerClassifier classifier = new(
            MakeConfig(
                allowed: [new PlayerRule("chrome.exe", "Browser Music")],
                ignored: ["chrome.exe"]));

        PlayerDecision decision = classifier.Classify("chrome.exe", MediaKind.Music);

        Assert.Equal(PlayerBucket.Allowed, decision.Bucket);
        Assert.Equal("Browser Music", decision.DisplayName);
    }

    [Fact]
    public void Classify_Precedence_UserIgnoredBeatsBuiltInAllowed()
    {
        PlayerClassifier classifier = new(
            MakeConfig(ignored: ["vlc.exe"]));

        PlayerDecision decision = classifier.Classify("vlc.exe", MediaKind.Music);

        Assert.Equal(PlayerBucket.Ignored, decision.Bucket);
    }

    [Fact]
    public void Classify_IncludeDefaultPlayersFalse_DisablesBuiltInLists()
    {
        PlayerClassifier classifier = new(MakeConfig(includeDefaults: false));

        PlayerDecision spotify = classifier.Classify("Spotify.exe", MediaKind.Music);
        PlayerDecision chrome = classifier.Classify("chrome.exe", MediaKind.Music);

        Assert.Equal(PlayerBucket.Unknown, spotify.Bucket);
        Assert.Equal("Spotify.exe", spotify.NormalizedAppId);
        Assert.Equal("Spotify", spotify.DisplayName);
        Assert.Equal(PlayerBucket.Unknown, chrome.Bucket);
    }

    [Theory]
    [InlineData("NotSpotify.exe")]
    [InlineData("Spotify.exe.bak")]
    [InlineData("MySpotify.exe")]
    [InlineData("FakeSpotifyAB.SpotifyMusic_zpdnekdrzrea0!App")]
    [InlineData("SpotifyAB.SpotifyMusicExtra_zpdnekdrzrea0!App")]
    [InlineData("notchrome.exe")]
    [InlineData("UnknownPlayer.exe")]
    public void Classify_GuardsAgainstFalseSubstringCollisions(string appId)
    {
        PlayerClassifier classifier = new(MakeConfig());

        PlayerDecision decision = classifier.Classify(appId, MediaKind.Music);

        Assert.Equal(PlayerBucket.Unknown, decision.Bucket);
    }

    [Fact]
    public void Classify_UserAllowedWithoutCustomNameUsesBuiltInOrDerivedName()
    {
        PlayerClassifier classifier = new(
            MakeConfig(
                allowed:
                [
                    new PlayerRule("Spotify.exe", null),
                    new PlayerRule("CustomAudio.exe", null),
                    new PlayerRule("Vendor.MsixPlayer", null),
                ]));

        PlayerDecision spotify = classifier.Classify("Spotify.exe", MediaKind.Music);
        PlayerDecision custom = classifier.Classify(@"D:\Apps\CustomAudio.exe", MediaKind.Music);
        PlayerDecision msix = classifier.Classify("Vendor.MsixPlayer_abc123!App", MediaKind.Music);

        Assert.Equal(PlayerBucket.Allowed, spotify.Bucket);
        Assert.Equal("Spotify", spotify.DisplayName);

        Assert.Equal(PlayerBucket.Allowed, custom.Bucket);
        Assert.Equal("CustomAudio.exe", custom.NormalizedAppId);
        Assert.Equal("CustomAudio", custom.DisplayName);

        Assert.Equal(PlayerBucket.Allowed, msix.Bucket);
        Assert.Equal("Vendor.MsixPlayer", msix.NormalizedAppId);
        Assert.Equal("Vendor.MsixPlayer", msix.DisplayName);
    }

    [Fact]
    public void Classify_HandlesEmptyWhitespaceAndPathWithUnderscoreInDirectory()
    {
        PlayerClassifier classifier = new(MakeConfig());

        PlayerDecision empty = classifier.Classify("   ", MediaKind.Music);
        PlayerDecision underscoreDir = classifier.Classify(@"C:\SpotifyAB.SpotifyMusic_dir\OtherApp.exe", MediaKind.Music);
        PlayerDecision trailingSlash = classifier.Classify(@"C:\Apps\", MediaKind.Music);
        PlayerDecision leadingUnderscore = classifier.Classify("_weird!App", MediaKind.Music);
        PlayerDecision bangOnly = classifier.Classify("PlainApp!Entry", MediaKind.Music);

        Assert.Equal(PlayerBucket.Unknown, empty.Bucket);
        Assert.Equal(string.Empty, empty.NormalizedAppId);
        Assert.Equal(string.Empty, empty.DisplayName);

        Assert.Equal(PlayerBucket.Unknown, underscoreDir.Bucket);
        Assert.Equal("OtherApp.exe", underscoreDir.NormalizedAppId);

        Assert.Equal(PlayerBucket.Unknown, trailingSlash.Bucket);
        Assert.Equal(PlayerBucket.Unknown, leadingUnderscore.Bucket);
        Assert.Equal(PlayerBucket.Unknown, bangOnly.Bucket);
    }

    [Fact]
    public void Classify_MatchesExactFullPathOrFullAumidUserRule()
    {
        const string fullAumid = "Vendor.Specific_12345!MainApp";
        PlayerClassifier classifier = new(
            MakeConfig(allowed: [new PlayerRule(fullAumid, "Specific")]));

        PlayerDecision exact = classifier.Classify(fullAumid, MediaKind.Music);
        PlayerDecision differentEntry = classifier.Classify("Vendor.Specific_12345!OtherApp", MediaKind.Music);

        Assert.Equal(PlayerBucket.Allowed, exact.Bucket);
        Assert.Equal("Specific", exact.DisplayName);
        Assert.Equal(PlayerBucket.Unknown, differentEntry.Bucket);
    }

    [Fact]
    public void Classify_PreservesUnderscoresInExeNamesAndStripsOnlyMsixPublisherSuffix()
    {
        PlayerClassifier classifier = new(
            MakeConfig(
                allowed:
                [
                    new PlayerRule("my_music_player.exe", null),
                    new PlayerRule("My_Vendor.MusicApp", "Vendor Music"),
                ]));

        PlayerDecision exeWithUnderscore = classifier.Classify("my_music_player.exe", MediaKind.Music);
        PlayerDecision unknownExeWithUnderscore = classifier.Classify("other_player_x64.exe", MediaKind.Music);
        PlayerDecision exeWithBang = classifier.Classify("weird_app!v1.exe", MediaKind.Music);
        PlayerDecision msixWithUnderscoreInName = classifier.Classify("My_Vendor.MusicApp_zpdnekdrzrea0!App", MediaKind.Music);

        Assert.Equal(PlayerBucket.Allowed, exeWithUnderscore.Bucket);
        Assert.Equal("my_music_player.exe", exeWithUnderscore.NormalizedAppId);
        Assert.Equal("my_music_player", exeWithUnderscore.DisplayName);

        Assert.Equal(PlayerBucket.Unknown, unknownExeWithUnderscore.Bucket);
        Assert.Equal("other_player_x64.exe", unknownExeWithUnderscore.NormalizedAppId);
        Assert.Equal("other_player_x64", unknownExeWithUnderscore.DisplayName);

        Assert.Equal(PlayerBucket.Unknown, exeWithBang.Bucket);
        Assert.Equal("weird_app!v1.exe", exeWithBang.NormalizedAppId);

        Assert.Equal(PlayerBucket.Allowed, msixWithUnderscoreInName.Bucket);
        Assert.Equal("My_Vendor.MusicApp", msixWithUnderscoreInName.NormalizedAppId);
        Assert.Equal("Vendor Music", msixWithUnderscoreInName.DisplayName);
    }

    [Fact]
    public void Models_CanBeInstantiatedWithExpectedProperties()
    {
        DateTimeOffset now = DateTimeOffset.UtcNow;
        SmtcSnapshot snap = new(
            AppId: "Spotify.exe",
            MediaKind: MediaKind.Music,
            State: PlaybackState.Playing,
            Title: "Track",
            Artist: "Artist",
            AlbumTitle: "Album",
            AlbumArtist: "Album Artist",
            TrackNumber: 1,
            AlbumTrackCount: 10,
            Genre: "Rock",
            PositionSeconds: 12.5,
            DurationSeconds: 210.0,
            PlaybackRate: 1.0,
            LastUpdatedAt: now,
            ObservedAt: now);
        ActivePlayerEntry active = new("Spotify.exe", "Spotify", "Playing");
        UnknownPlayerEntry unknown = new("Mystery.exe", 100, 200, "Song", "Band");

        Assert.Equal("Spotify.exe", snap.AppId);
        Assert.Equal(PlaybackState.Playing, snap.State);
        Assert.Equal("Spotify", active.Name);
        Assert.Equal("Mystery.exe", unknown.AppId);
    }

    private static AdapterConfig MakeConfig(
        bool includeDefaults = true,
        PlayerRule[]? allowed = null,
        string[]? ignored = null)
    {
        AdapterConfig defaults = AdapterConfigLoader.Defaults("home");
        return defaults with
        {
            IncludeDefaultPlayers = includeDefaults,
            AllowedPlayers = allowed ?? [],
            IgnoredPlayers = ignored ?? [],
        };
    }
}
