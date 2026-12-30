using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;

namespace WindowsAdapter.Core;

/// <summary>
/// Configuration settings for the Windows SMTC adapter.
/// </summary>
/// <param name="StoreUrl">Base URL of the Listensmith store service.</param>
/// <param name="RelayUrl">Base URL of the Listensmith relay service.</param>
/// <param name="TokenPath">Filesystem path to the shared bearer token file.</param>
/// <param name="DataDir">Filesystem directory for adapter runtime state and queue data.</param>
/// <param name="Device">Optional user-specified device label, or <see langword="null"/>.</param>
/// <param name="DeviceType">Optional device type category, or <see langword="null"/>.</param>
/// <param name="IncludeDefaultPlayers">Whether built-in allowed and ignored player lists are active.</param>
/// <param name="AllowNonLoopback">Whether non-loopback store or relay URLs are permitted.</param>
/// <param name="AllowedPlayers">User-configured allowed player rules.</param>
/// <param name="IgnoredPlayers">User-configured ignored player identifiers.</param>
internal sealed record AdapterConfig(
    Uri StoreUrl,
    Uri RelayUrl,
    string TokenPath,
    string DataDir,
    string? Device,
    string? DeviceType,
    bool IncludeDefaultPlayers,
    bool AllowNonLoopback,
    IReadOnlyList<PlayerRule> AllowedPlayers,
    IReadOnlyList<string> IgnoredPlayers);

/// <summary>
/// Loads, validates, and atomically persists <see cref="AdapterConfig"/> JSON files.
/// </summary>
internal static class AdapterConfigLoader
{
    private const string DefaultConfigDisplay = "~/.config/listensmith/windows.json";
    private const int MaxDeviceLength = 64;
    private const int MaxConfigFileBytes = 256 * 1024;
    private static readonly Uri DefaultStoreUrl = new("http://127.0.0.1:47831");
    private static readonly Uri DefaultRelayUrl = new("http://127.0.0.1:47832");
    private static readonly Dictionary<string, string> ValidDeviceTypes = new(StringComparer.OrdinalIgnoreCase)
    {
        ["desktop"] = "desktop",
        ["laptop"] = "laptop",
        ["phone"] = "phone",
        ["tablet"] = "tablet",
        ["other"] = "other",
    };

    /// <summary>
    /// Returns the default adapter configuration rooted under <paramref name="homeDir"/>.
    /// </summary>
    /// <param name="homeDir">User home directory used to derive default token and data paths.</param>
    /// <returns>A default <see cref="AdapterConfig"/> instance.</returns>
    public static AdapterConfig Defaults(string homeDir)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(homeDir);

        return new AdapterConfig(
            StoreUrl: DefaultStoreUrl,
            RelayUrl: DefaultRelayUrl,
            TokenPath: Path.Combine(homeDir, ".config", "listensmith", "token"),
            DataDir: Path.Combine(homeDir, ".local", "share", "listensmith", "windows"),
            Device: null,
            DeviceType: null,
            IncludeDefaultPlayers: true,
            AllowNonLoopback: false,
            AllowedPlayers: Array.Empty<PlayerRule>(),
            IgnoredPlayers: Array.Empty<string>());
    }

    /// <summary>
    /// Loads adapter configuration from <paramref name="configPath"/>, or returns defaults when omitted or absent.
    /// </summary>
    /// <param name="configPath">Optional path to a JSON configuration file.</param>
    /// <param name="homeDir">User home directory used to derive default paths.</param>
    /// <returns>The loaded and validated <see cref="AdapterConfig"/>.</returns>
    public static AdapterConfig Load(string? configPath, string homeDir)
    {
        AdapterConfig defaults = Defaults(homeDir);
        if (string.IsNullOrWhiteSpace(configPath))
        {
            return defaults;
        }

        using JsonDocument? document = ParseDocument(configPath, homeDir);
        if (document is null)
        {
            return defaults;
        }

        JsonElement root = document.RootElement;
        if (root.ValueKind != JsonValueKind.Object)
        {
            throw new InvalidDataException("Configuration root must be a JSON object.");
        }

        return new AdapterConfig(
            StoreUrl: ReadHttpUri(root, "store_url", defaults.StoreUrl),
            RelayUrl: ReadHttpUri(root, "relay_url", defaults.RelayUrl),
            TokenPath: ReadNonEmptyString(root, "token_path", defaults.TokenPath),
            DataDir: ReadNonEmptyString(root, "data_dir", defaults.DataDir),
            Device: ReadDevice(root),
            DeviceType: ReadDeviceType(root),
            IncludeDefaultPlayers: ReadBool(root, "include_default_players", defaults.IncludeDefaultPlayers),
            AllowNonLoopback: ReadBool(root, "allow_non_loopback", defaults.AllowNonLoopback),
            AllowedPlayers: ReadAllowedPlayers(root),
            IgnoredPlayers: ReadIgnoredPlayers(root));
    }

    /// <summary>
    /// Resolves a CLI <c>--config</c> option against <paramref name="homeDir"/>, expanding bare <c>~</c>
    /// and <c>~/</c> or <c>~\</c> prefixes.
    /// </summary>
    /// <param name="configOption">Optional CLI config path argument.</param>
    /// <param name="homeDir">Resolved user home directory.</param>
    /// <returns>The resolved configuration file path.</returns>
    /// <exception cref="InvalidDataException">Thrown when <paramref name="homeDir"/> is empty or whitespace.</exception>
    public static string ResolveConfigPath(string? configOption, string? homeDir)
    {
        if (string.IsNullOrWhiteSpace(homeDir))
        {
            throw new InvalidDataException("Unable to determine user profile directory.");
        }

        if (string.IsNullOrWhiteSpace(configOption))
        {
            return Path.Combine(homeDir, ".config", "listensmith", "windows.json");
        }

        string trimmed = configOption.Trim();
        if (string.Equals(trimmed, DefaultConfigDisplay, StringComparison.Ordinal))
        {
            return Path.Combine(homeDir, ".config", "listensmith", "windows.json");
        }

        if (string.Equals(trimmed, "~", StringComparison.Ordinal))
        {
            return homeDir;
        }

        if (trimmed.StartsWith("~/", StringComparison.Ordinal)
            || trimmed.StartsWith("~\\", StringComparison.Ordinal))
        {
            return Path.Combine(homeDir, trimmed[2..]);
        }

        return trimmed;
    }

    /// <summary>
    /// Atomically writes <paramref name="config"/> as JSON to <paramref name="configPath"/>.
    /// </summary>
    /// <param name="configPath">Destination file path.</param>
    /// <param name="config">Configuration to serialize.</param>
    /// <param name="homeDir">Optional home directory boundary below which ancestors are checked.</param>
    public static void SaveAtomic(string configPath, AdapterConfig config, string? homeDir = null)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(configPath);
        ArgumentNullException.ThrowIfNull(config);

        ThrowIfLinkedPath(configPath, "Configuration", homeDir);
        string fullPath = Path.GetFullPath(configPath);
        string? directory = Path.GetDirectoryName(fullPath);
        if (string.IsNullOrEmpty(directory))
        {
            throw new InvalidDataException("Configuration path must include a parent directory.");
        }

        Directory.CreateDirectory(directory);

        string tempPath = Path.Combine(directory, $".{Path.GetFileName(fullPath)}.{Guid.NewGuid():N}.tmp");
        try
        {
            byte[] payload = SerializeConfig(config);
            File.WriteAllBytes(tempPath, payload);
            File.Move(tempPath, fullPath, overwrite: true);
        }
        catch
        {
            PathSafety.TryDeleteFile(tempPath);
            throw;
        }
    }

    /// <inheritdoc cref="PathSafety.ThrowIfLinkedPath"/>
    internal static void ThrowIfLinkedPath(string path, string subject, string? stopUnder = null) =>
        PathSafety.ThrowIfLinkedPath(path, subject, stopUnder);

    /// <inheritdoc cref="PathSafety.IsReparsePointOrLink"/>
    internal static bool IsReparsePointOrLink(string path, bool isDirectory) =>
        PathSafety.IsReparsePointOrLink(path, isDirectory);

    private static JsonDocument? ParseDocument(string configPath, string homeDir)
    {
        try
        {
            ThrowIfLinkedPath(configPath, "Configuration", homeDir);
            string fullPath = Path.GetFullPath(configPath);

            using FileStream stream = File.OpenRead(fullPath);
            byte[] buffer = new byte[MaxConfigFileBytes + 1];
            int totalRead = 0;
            while (totalRead < buffer.Length)
            {
                int read = stream.Read(buffer, totalRead, buffer.Length - totalRead);
                if (read == 0)
                {
                    break;
                }

                totalRead += read;
            }

            if (totalRead > MaxConfigFileBytes)
            {
                throw new InvalidDataException($"Configuration file exceeds the {MaxConfigFileBytes}-byte limit.");
            }

            return JsonDocument.Parse(buffer.AsMemory(0, totalRead));
        }
        catch (Exception ex) when (ex is FileNotFoundException or DirectoryNotFoundException)
        {
            return null;
        }
        catch (JsonException ex)
        {
            throw new InvalidDataException($"Configuration file contains invalid JSON: {ex.Message}", ex);
        }
    }

    private static Uri ReadHttpUri(JsonElement root, string key, Uri fallback)
    {
        if (!root.TryGetProperty(key, out JsonElement element) || element.ValueKind == JsonValueKind.Null)
        {
            return fallback;
        }

        if (element.ValueKind != JsonValueKind.String)
        {
            throw new InvalidDataException($"Configuration key '{key}' must be a URL string.");
        }

        string raw = element.GetString()!.Trim();
        if (!Uri.TryCreate(raw, UriKind.Absolute, out Uri? uri)
            || (!string.Equals(uri.Scheme, Uri.UriSchemeHttp, StringComparison.OrdinalIgnoreCase)
                && !string.Equals(uri.Scheme, Uri.UriSchemeHttps, StringComparison.OrdinalIgnoreCase)))
        {
            throw new InvalidDataException($"Configuration key '{key}' must be an absolute HTTP or HTTPS URL.");
        }

        if (!string.IsNullOrEmpty(uri.UserInfo)
            || !string.IsNullOrEmpty(uri.Query)
            || !string.IsNullOrEmpty(uri.Fragment)
            || raw.Contains('?', StringComparison.Ordinal)
            || raw.Contains('#', StringComparison.Ordinal))
        {
            throw new InvalidDataException($"Configuration key '{key}' must not include userinfo, query, or fragment components.");
        }

        return uri;
    }

    private static string ReadNonEmptyString(JsonElement root, string key, string fallback)
    {
        if (!root.TryGetProperty(key, out JsonElement element) || element.ValueKind == JsonValueKind.Null)
        {
            return fallback;
        }

        if (element.ValueKind != JsonValueKind.String)
        {
            throw new InvalidDataException($"Configuration key '{key}' must be a string.");
        }

        string value = element.GetString()!.Trim();
        if (value.Length == 0)
        {
            throw new InvalidDataException($"Configuration key '{key}' must not be empty.");
        }

        return value;
    }

    private static string? ReadDevice(JsonElement root)
    {
        if (!root.TryGetProperty("device", out JsonElement element) || element.ValueKind == JsonValueKind.Null)
        {
            return null;
        }

        if (element.ValueKind != JsonValueKind.String)
        {
            throw new InvalidDataException("Configuration key 'device' must be a string or null.");
        }

        string trimmed = element.GetString()!.Trim();
        if (trimmed.Length == 0)
        {
            return null;
        }

        if (trimmed.Length > MaxDeviceLength)
        {
            throw new InvalidDataException($"Configuration key 'device' must be at most {MaxDeviceLength} characters.");
        }

        return trimmed;
    }

    private static string? ReadDeviceType(JsonElement root)
    {
        if (!root.TryGetProperty("device_type", out JsonElement element) || element.ValueKind == JsonValueKind.Null)
        {
            return null;
        }

        if (element.ValueKind != JsonValueKind.String)
        {
            throw new InvalidDataException("Configuration key 'device_type' must be a string or null.");
        }

        string trimmed = element.GetString()!.Trim();
        if (trimmed.Length == 0)
        {
            return null;
        }

        if (!ValidDeviceTypes.TryGetValue(trimmed, out string? canonical))
        {
            throw new InvalidDataException("Configuration key 'device_type' must be desktop, laptop, phone, tablet, or other.");
        }

        return canonical;
    }

    private static bool ReadBool(JsonElement root, string key, bool fallback)
    {
        if (!root.TryGetProperty(key, out JsonElement element) || element.ValueKind == JsonValueKind.Null)
        {
            return fallback;
        }

        if (element.ValueKind is JsonValueKind.True or JsonValueKind.False)
        {
            return element.GetBoolean();
        }

        throw new InvalidDataException($"Configuration key '{key}' must be a boolean.");
    }

    private static List<PlayerRule> ReadAllowedPlayers(JsonElement root)
    {
        List<PlayerRule> rules = [];
        if (!root.TryGetProperty("allowed_players", out JsonElement element) || element.ValueKind == JsonValueKind.Null)
        {
            return rules;
        }

        if (element.ValueKind != JsonValueKind.Array)
        {
            throw new InvalidDataException("Configuration key 'allowed_players' must be an array.");
        }

        foreach (JsonElement item in element.EnumerateArray())
        {
            rules.Add(ParsePlayerRule(item));
        }

        return rules;
    }

    private static PlayerRule ParsePlayerRule(JsonElement item)
    {
        if (item.ValueKind == JsonValueKind.String)
        {
            string appId = item.GetString()!.Trim();
            if (appId.Length == 0)
            {
                throw new InvalidDataException("Entries in 'allowed_players' must not be empty.");
            }

            return new PlayerRule(appId, null);
        }

        if (item.ValueKind != JsonValueKind.Object)
        {
            throw new InvalidDataException("Entries in 'allowed_players' must be strings or objects.");
        }

        if (!item.TryGetProperty("app_id", out JsonElement appIdElement)
            || appIdElement.ValueKind != JsonValueKind.String)
        {
            throw new InvalidDataException("Object entries in 'allowed_players' require a string 'app_id'.");
        }

        string objAppId = appIdElement.GetString()!.Trim();
        if (objAppId.Length == 0)
        {
            throw new InvalidDataException("Object entries in 'allowed_players' require a non-empty 'app_id'.");
        }

        string? displayName = null;
        if (item.TryGetProperty("name", out JsonElement nameElement) && nameElement.ValueKind != JsonValueKind.Null)
        {
            if (nameElement.ValueKind != JsonValueKind.String)
            {
                throw new InvalidDataException("Optional 'name' in 'allowed_players' must be a string or null.");
            }

            string trimmedName = nameElement.GetString()!.Trim();
            displayName = trimmedName.Length == 0 ? null : trimmedName;
        }

        return new PlayerRule(objAppId, displayName);
    }

    private static List<string> ReadIgnoredPlayers(JsonElement root)
    {
        List<string> ignored = [];
        if (!root.TryGetProperty("ignored_players", out JsonElement element) || element.ValueKind == JsonValueKind.Null)
        {
            return ignored;
        }

        if (element.ValueKind != JsonValueKind.Array)
        {
            throw new InvalidDataException("Configuration key 'ignored_players' must be an array.");
        }

        foreach (JsonElement item in element.EnumerateArray())
        {
            if (item.ValueKind != JsonValueKind.String)
            {
                throw new InvalidDataException("Entries in 'ignored_players' must be strings.");
            }

            string appId = item.GetString()!.Trim();
            if (appId.Length == 0)
            {
                throw new InvalidDataException("Entries in 'ignored_players' must not be empty.");
            }

            ignored.Add(appId);
        }

        return ignored;
    }

    private static byte[] SerializeConfig(AdapterConfig config)
    {
        using MemoryStream buffer = new();
        using (Utf8JsonWriter writer = new(buffer, new JsonWriterOptions { Indented = true }))
        {
            writer.WriteStartObject();
            writer.WriteString("store_url", config.StoreUrl.AbsoluteUri.TrimEnd('/'));
            writer.WriteString("relay_url", config.RelayUrl.AbsoluteUri.TrimEnd('/'));
            writer.WriteString("token_path", config.TokenPath);
            writer.WriteString("data_dir", config.DataDir);
            writer.WriteString("device", config.Device);
            writer.WriteString("device_type", config.DeviceType);
            writer.WriteBoolean("include_default_players", config.IncludeDefaultPlayers);
            writer.WriteBoolean("allow_non_loopback", config.AllowNonLoopback);

            writer.WriteStartArray("allowed_players");
            foreach (PlayerRule rule in config.AllowedPlayers)
            {
                if (rule.DisplayName is null)
                {
                    writer.WriteStringValue(rule.AppId);
                }
                else
                {
                    writer.WriteStartObject();
                    writer.WriteString("app_id", rule.AppId);
                    writer.WriteString("name", rule.DisplayName);
                    writer.WriteEndObject();
                }
            }

            writer.WriteEndArray();

            writer.WriteStartArray("ignored_players");
            foreach (string appId in config.IgnoredPlayers)
            {
                writer.WriteStringValue(appId);
            }

            writer.WriteEndArray();
            writer.WriteEndObject();
        }

        return buffer.ToArray();
    }
}
