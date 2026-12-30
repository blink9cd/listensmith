using System;
using System.IO;
using Xunit;

namespace WindowsAdapter.Core.Tests;

public sealed class AdapterConfigTests : IDisposable
{
    private readonly string tempDir;

    public AdapterConfigTests()
    {
        tempDir = Path.Combine(Path.GetTempPath(), $"listensmith-cfg-tests-{Guid.NewGuid():N}");
        Directory.CreateDirectory(tempDir);
    }

    public void Dispose()
    {
        if (Directory.Exists(tempDir))
        {
            Directory.Delete(tempDir, recursive: true);
        }
    }

    [Fact]
    public void Defaults_SetsExpectedValuesAndNullDeviceFields()
    {
        string homeDir = Path.Combine(tempDir, "home");
        AdapterConfig config = AdapterConfigLoader.Defaults(homeDir);

        Assert.Equal(new Uri("http://127.0.0.1:47831"), config.StoreUrl);
        Assert.Equal(new Uri("http://127.0.0.1:47832"), config.RelayUrl);
        Assert.Equal(Path.Combine(homeDir, ".config", "listensmith", "token"), config.TokenPath);
        Assert.Equal(Path.Combine(homeDir, ".local", "share", "listensmith", "windows"), config.DataDir);
        Assert.Null(config.Device);
        Assert.Null(config.DeviceType);
        Assert.True(config.IncludeDefaultPlayers);
        Assert.False(config.AllowNonLoopback);
        Assert.Empty(config.AllowedPlayers);
        Assert.Empty(config.IgnoredPlayers);
    }

    [Theory]
    [InlineData(null)]
    [InlineData("")]
    [InlineData("   ")]
    public void Defaults_RejectsMissingHomeDir(string? homeDir)
    {
        Assert.ThrowsAny<ArgumentException>(() => AdapterConfigLoader.Defaults(homeDir!));
    }

    [Fact]
    public void Load_ReturnsDefaultsWhenPathIsNullOrMissing()
    {
        string homeDir = Path.Combine(tempDir, "home");
        AdapterConfig expected = AdapterConfigLoader.Defaults(homeDir);

        AdapterConfig fromNull = AdapterConfigLoader.Load(null, homeDir);
        AdapterConfig fromWhitespace = AdapterConfigLoader.Load("   ", homeDir);
        AdapterConfig fromMissing = AdapterConfigLoader.Load(Path.Combine(tempDir, "missing.json"), homeDir);

        Assert.Equal(expected.StoreUrl, fromNull.StoreUrl);
        Assert.Equal(expected.StoreUrl, fromWhitespace.StoreUrl);
        Assert.Equal(expected.DataDir, fromMissing.DataDir);
    }

    [Fact]
    public void Load_ParsesFullSnakeCaseSchemaAndBothAllowedPlayerForms()
    {
        string homeDir = Path.Combine(tempDir, "home");
        string configPath = Path.Combine(tempDir, "config.json");
        string json = """
            {
              "store_url": "http://192.0.2.10:5000",
              "relay_url": "https://192.0.2.11:5001",
              "token_path": "/custom/token",
              "data_dir": "/custom/data",
              "device": "  Desk-PC  ",
              "device_type": "DESKTOP",
              "include_default_players": false,
              "allow_non_loopback": true,
              "allowed_players": [
                "CustomPlayer.exe",
                { "app_id": "MyVendor.AudioApp", "name": "My Audio" },
                { "app_id": "NoName.exe", "name": "   " },
                { "app_id": "NullName.exe", "name": null },
                { "app_id": "OmittedName.exe" }
              ],
              "ignored_players": ["Noise.exe", "OtherNoise.exe"]
            }
            """;
        File.WriteAllText(configPath, json);

        AdapterConfig config = AdapterConfigLoader.Load(configPath, homeDir);

        Assert.Equal(new Uri("http://192.0.2.10:5000"), config.StoreUrl);
        Assert.Equal(new Uri("https://192.0.2.11:5001"), config.RelayUrl);
        Assert.Equal("/custom/token", config.TokenPath);
        Assert.Equal("/custom/data", config.DataDir);
        Assert.Equal("Desk-PC", config.Device);
        Assert.Equal("desktop", config.DeviceType);
        Assert.False(config.IncludeDefaultPlayers);
        Assert.True(config.AllowNonLoopback);
        Assert.Equal(5, config.AllowedPlayers.Count);
        Assert.Equal(new PlayerRule("CustomPlayer.exe", null), config.AllowedPlayers[0]);
        Assert.Equal(new PlayerRule("MyVendor.AudioApp", "My Audio"), config.AllowedPlayers[1]);
        Assert.Equal(new PlayerRule("NoName.exe", null), config.AllowedPlayers[2]);
        Assert.Equal(new PlayerRule("NullName.exe", null), config.AllowedPlayers[3]);
        Assert.Equal(new PlayerRule("OmittedName.exe", null), config.AllowedPlayers[4]);
        Assert.Equal(["Noise.exe", "OtherNoise.exe"], config.IgnoredPlayers);
    }

    [Theory]
    [InlineData("desktop")]
    [InlineData("laptop")]
    [InlineData("phone")]
    [InlineData("tablet")]
    [InlineData("other")]
    public void Load_AcceptsAllValidDeviceTypes(string deviceType)
    {
        string configPath = Path.Combine(tempDir, $"dt-{deviceType}.json");
        File.WriteAllText(configPath, $$"""{"device_type": "{{deviceType}}"}""");

        AdapterConfig config = AdapterConfigLoader.Load(configPath, tempDir);

        Assert.Equal(deviceType, config.DeviceType);
    }

    [Fact]
    public void Load_NormalizesEmptyAndNullOptionalFieldsToNullOrDefaults()
    {
        string configPath = Path.Combine(tempDir, "empty-optionals.json");
        string json = """
            {
              "device": "   ",
              "device_type": "",
              "store_url": null,
              "relay_url": null,
              "token_path": null,
              "data_dir": null,
              "include_default_players": null,
              "allow_non_loopback": null,
              "allowed_players": null,
              "ignored_players": null
            }
            """;
        File.WriteAllText(configPath, json);

        AdapterConfig config = AdapterConfigLoader.Load(configPath, tempDir);
        AdapterConfig defaults = AdapterConfigLoader.Defaults(tempDir);

        Assert.Null(config.Device);
        Assert.Null(config.DeviceType);
        Assert.Equal(defaults.StoreUrl, config.StoreUrl);
        Assert.Equal(defaults.RelayUrl, config.RelayUrl);
        Assert.Equal(defaults.TokenPath, config.TokenPath);
        Assert.Equal(defaults.DataDir, config.DataDir);
        Assert.True(config.IncludeDefaultPlayers);
        Assert.False(config.AllowNonLoopback);
        Assert.Empty(config.AllowedPlayers);
        Assert.Empty(config.IgnoredPlayers);
    }

    [Fact]
    public void Load_AcceptsDeviceAtMaxLength64AndRejects65()
    {
        string max64 = new string('a', 64);
        string tooLong65 = new string('a', 65);
        string okPath = Path.Combine(tempDir, "ok64.json");
        string badPath = Path.Combine(tempDir, "bad65.json");
        File.WriteAllText(okPath, $$"""{"device": "{{max64}}"}""");
        File.WriteAllText(badPath, $$"""{"device": "{{tooLong65}}"}""");

        AdapterConfig ok = AdapterConfigLoader.Load(okPath, tempDir);
        Assert.Equal(max64, ok.Device);

        Assert.Throws<InvalidDataException>(() => AdapterConfigLoader.Load(badPath, tempDir));
    }

    [Theory]
    [InlineData("{not valid json")]
    [InlineData("[]")]
    [InlineData("""{"device": 123}""")]
    [InlineData("""{"device_type": 123}""")]
    [InlineData("""{"device_type": "fridge"}""")]
    [InlineData("""{"store_url": 123}""")]
    [InlineData("""{"store_url": "not-a-uri"}""")]
    [InlineData("""{"store_url": "ftp://127.0.0.1:47831"}""")]
    [InlineData("""{"store_url": "http://user:pass@127.0.0.1:47831"}""")]
    [InlineData("""{"store_url": "http://127.0.0.1:47831?foo=bar"}""")]
    [InlineData("""{"store_url": "http://127.0.0.1:47831?"}""")]
    [InlineData("""{"store_url": "http://127.0.0.1:47831#section"}""")]
    [InlineData("""{"store_url": "http://127.0.0.1:47831#"}""")]
    [InlineData("""{"relay_url": "https://user@127.0.0.1:47832"}""")]
    [InlineData("""{"relay_url": "http://127.0.0.1:47832?a=1"}""")]
    [InlineData("""{"relay_url": "http://127.0.0.1:47832#frag"}""")]
    [InlineData("""{"relay_url": "file:///tmp/x"}""")]
    [InlineData("""{"token_path": ""}""")]
    [InlineData("""{"token_path": 42}""")]
    [InlineData("""{"data_dir": "   "}""")]
    [InlineData("""{"include_default_players": "yes"}""")]
    [InlineData("""{"allow_non_loopback": 1}""")]
    [InlineData("""{"allowed_players": "Spotify.exe"}""")]
    [InlineData("""{"allowed_players": [123]}""")]
    [InlineData("""{"allowed_players": [""]}""")]
    [InlineData("""{"allowed_players": [{}]}""")]
    [InlineData("""{"allowed_players": [{"app_id": ""}]}""")]
    [InlineData("""{"allowed_players": [{"app_id": 123}]}""")]
    [InlineData("""{"allowed_players": [{"app_id": "X.exe", "name": 99}]}""")]
    [InlineData("""{"ignored_players": "chrome.exe"}""")]
    [InlineData("""{"ignored_players": [42]}""")]
    [InlineData("""{"ignored_players": ["   "]}""")]
    public void Load_RejectsMalformedOrInvalidConfig(string json)
    {
        string configPath = Path.Combine(tempDir, $"bad-{Guid.NewGuid():N}.json");
        File.WriteAllText(configPath, json);

        Assert.Throws<InvalidDataException>(() => AdapterConfigLoader.Load(configPath, tempDir));
    }

    [Fact]
    public void Load_RejectsSymlinkAndOversizedConfigFiles()
    {
        string targetPath = Path.Combine(tempDir, "target.json");
        File.WriteAllText(targetPath, """{"device": "Desk"}""");
        string linkPath = Path.Combine(tempDir, "link.json");
        File.CreateSymbolicLink(linkPath, targetPath);

        Assert.Throws<InvalidDataException>(() => AdapterConfigLoader.Load(linkPath, tempDir));

        string oversizedPath = Path.Combine(tempDir, "oversized.json");
        string padding = new(' ', (256 * 1024) + 16);
        File.WriteAllText(oversizedPath, $$"""{"device": "Desk"}{{padding}}""");

        Assert.Throws<InvalidDataException>(() => AdapterConfigLoader.Load(oversizedPath, tempDir));

        // Broken symlink must throw InvalidDataException instead of returning defaults.
        string brokenLink = Path.Combine(tempDir, "broken-link.json");
        File.CreateSymbolicLink(brokenLink, Path.Combine(tempDir, "does-not-exist.json"));
        Assert.Throws<InvalidDataException>(() => AdapterConfigLoader.Load(brokenLink, tempDir));

        // Symlinked parent directory is rejected on both Load and SaveAtomic.
        string realDir = Path.Combine(tempDir, "real-dir");
        Directory.CreateDirectory(realDir);
        string linkDir = Path.Combine(tempDir, "link-dir");
        Directory.CreateSymbolicLink(linkDir, realDir);
        string configInLinkDir = Path.Combine(linkDir, "config.json");
        Assert.Throws<InvalidDataException>(() => AdapterConfigLoader.Load(configInLinkDir, tempDir));
        Assert.Throws<InvalidDataException>(() => AdapterConfigLoader.SaveAtomic(configInLinkDir, AdapterConfigLoader.Defaults(tempDir)));
        Assert.Throws<InvalidDataException>(() => AdapterConfigLoader.SaveAtomic(linkPath, AdapterConfigLoader.Defaults(tempDir)));

        // Symlinked ancestor above missing or existing intermediate dirs is rejected.
        string nestedInLinkDir = Path.Combine(linkDir, "missing", "nested", "config.json");
        Assert.Throws<InvalidDataException>(() => AdapterConfigLoader.Load(nestedInLinkDir, tempDir));
        Assert.Throws<InvalidDataException>(() => AdapterConfigLoader.SaveAtomic(nestedInLinkDir, AdapterConfigLoader.Defaults(tempDir)));
        Directory.CreateDirectory(Path.Combine(realDir, "existing"));
        string existingSubInLinkDir = Path.Combine(linkDir, "existing", "config.json");
        Assert.Throws<InvalidDataException>(() => AdapterConfigLoader.Load(existingSubInLinkDir, tempDir));
        Assert.Throws<InvalidDataException>(() => AdapterConfigLoader.SaveAtomic(existingSubInLinkDir, AdapterConfigLoader.Defaults(tempDir)));

        // Symlinked homeDir itself is allowed when the config path lies beneath it.
        string configUnderLinkHome = Path.Combine(linkDir, "existing", "ok.json");
        AdapterConfigLoader.SaveAtomic(configUnderLinkHome, AdapterConfigLoader.Defaults(linkDir), homeDir: linkDir);
        AdapterConfig loadedUnderLinkHome = AdapterConfigLoader.Load(configUnderLinkHome, linkDir);
        Assert.Equal(AdapterConfigLoader.Defaults(linkDir).StoreUrl, loadedUnderLinkHome.StoreUrl);

        // Raw ".." segments are refused so "<symlink>/.." cannot bypass symlink detection.
        string traversalPath = Path.Combine(linkDir, "..", "real-dir", "existing", "ok.json");
        Assert.Throws<InvalidDataException>(() => PathSafety.ThrowIfLinkedPath(traversalPath, "Configuration", tempDir));
        Assert.Throws<InvalidDataException>(() => AdapterConfigLoader.Load(traversalPath, tempDir));
        Assert.Throws<InvalidDataException>(() => AdapterConfigLoader.SaveAtomic(traversalPath, AdapterConfigLoader.Defaults(tempDir)));
        string traversalStop = Path.Combine(tempDir, "real-dir", "..");
        Assert.Throws<InvalidDataException>(() => PathSafety.ThrowIfLinkedPath(configUnderLinkHome, "Configuration", traversalStop));
    }

    [Fact]
    public void SaveAtomic_RoundTripsConfigAndCreatesParentDirectory()
    {
        string configPath = Path.Combine(tempDir, "nested", "dir", "config.json");
        AdapterConfig original = new(
            StoreUrl: new Uri("http://127.0.0.1:47831"),
            RelayUrl: new Uri("http://127.0.0.1:47832"),
            TokenPath: Path.Combine(tempDir, "token"),
            DataDir: Path.Combine(tempDir, "data"),
            Device: "Studio-Box",
            DeviceType: "desktop",
            IncludeDefaultPlayers: false,
            AllowNonLoopback: true,
            AllowedPlayers:
            [
                new PlayerRule("Custom.exe", null),
                new PlayerRule("Vendor.Music", "Vendor Music"),
            ],
            IgnoredPlayers: ["noise.exe"]);

        AdapterConfigLoader.SaveAtomic(configPath, original);

        Assert.True(File.Exists(configPath));
        Assert.Single(Directory.GetFiles(Path.GetDirectoryName(configPath)!));

        AdapterConfig loaded = AdapterConfigLoader.Load(configPath, tempDir);
        Assert.Equal(original.StoreUrl, loaded.StoreUrl);
        Assert.Equal(original.RelayUrl, loaded.RelayUrl);
        Assert.Equal(original.TokenPath, loaded.TokenPath);
        Assert.Equal(original.DataDir, loaded.DataDir);
        Assert.Equal(original.Device, loaded.Device);
        Assert.Equal(original.DeviceType, loaded.DeviceType);
        Assert.Equal(original.IncludeDefaultPlayers, loaded.IncludeDefaultPlayers);
        Assert.Equal(original.AllowNonLoopback, loaded.AllowNonLoopback);
        Assert.Equal(original.AllowedPlayers, loaded.AllowedPlayers);
        Assert.Equal(original.IgnoredPlayers, loaded.IgnoredPlayers);
    }

    [Fact]
    public void SaveAtomic_OverwritesExistingFileAndLeavesNoTempFiles()
    {
        string configPath = Path.Combine(tempDir, "config.json");
        AdapterConfig first = AdapterConfigLoader.Defaults(tempDir);
        AdapterConfig second = first with { Device = "Updated", DeviceType = "laptop" };

        AdapterConfigLoader.SaveAtomic(configPath, first);
        AdapterConfigLoader.SaveAtomic(configPath, second);

        AdapterConfig loaded = AdapterConfigLoader.Load(configPath, tempDir);
        Assert.Equal("Updated", loaded.Device);
        Assert.Equal("laptop", loaded.DeviceType);
        Assert.Single(Directory.GetFiles(tempDir, "*.json"));
        Assert.Empty(Directory.GetFiles(tempDir, "*.tmp"));
    }

    [Fact]
    public void SaveAtomic_CleansUpTempFileWhenMoveFails()
    {
        string blockingDir = Path.Combine(tempDir, "config-as-dir");
        Directory.CreateDirectory(blockingDir);
        AdapterConfig config = AdapterConfigLoader.Defaults(tempDir);

        Assert.ThrowsAny<Exception>(() => AdapterConfigLoader.SaveAtomic(blockingDir, config));
        Assert.Empty(Directory.GetFiles(tempDir, "*.tmp"));
    }

    [Fact]
    public void SaveAtomic_ValidatesArguments()
    {
        AdapterConfig config = AdapterConfigLoader.Defaults(tempDir);

        Assert.ThrowsAny<ArgumentException>(() => AdapterConfigLoader.SaveAtomic("   ", config));
        Assert.Throws<ArgumentNullException>(() => AdapterConfigLoader.SaveAtomic(Path.Combine(tempDir, "c.json"), null!));
        Assert.Throws<InvalidDataException>(() => AdapterConfigLoader.SaveAtomic(Path.GetPathRoot(tempDir)!, config));
    }

    [Fact]
    public void ResolveConfigPath_ExpandsTildeAndRejectsEmptyHomeDir()
    {
        string homeDir = Path.Combine(tempDir, "home");

        Assert.Throws<InvalidDataException>(() => AdapterConfigLoader.ResolveConfigPath(null, string.Empty));
        Assert.Throws<InvalidDataException>(() => AdapterConfigLoader.ResolveConfigPath("~/cfg.json", "   "));
        Assert.Equal(Path.Combine(homeDir, ".config", "listensmith", "windows.json"), AdapterConfigLoader.ResolveConfigPath(null, homeDir));
        Assert.Equal(Path.Combine(homeDir, ".config", "listensmith", "windows.json"), AdapterConfigLoader.ResolveConfigPath("~/.config/listensmith/windows.json", homeDir));
        Assert.Equal(homeDir, AdapterConfigLoader.ResolveConfigPath("~", homeDir));
        Assert.Equal(homeDir, AdapterConfigLoader.ResolveConfigPath("  ~  ", homeDir));
        Assert.Equal(Path.Combine(homeDir, "custom.json"), AdapterConfigLoader.ResolveConfigPath("~/custom.json", homeDir));
        Assert.Equal(Path.Combine(homeDir, "custom.json"), AdapterConfigLoader.ResolveConfigPath(@"~\custom.json", homeDir));
        Assert.Equal("/abs/config.json", AdapterConfigLoader.ResolveConfigPath("/abs/config.json", homeDir));
    }
}
