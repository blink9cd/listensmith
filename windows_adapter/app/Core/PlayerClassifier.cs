using System;
using System.Collections.Generic;

namespace WindowsAdapter.Core;

/// <summary>
/// Classifies Windows SMTC source applications into allowed, ignored, or unknown buckets.
/// </summary>
internal sealed class PlayerClassifier
{
    private const string ExeSuffix = ".exe";
    private static readonly char[] PathSeparators = ['\\', '/'];

    private static readonly Dictionary<string, string> BuiltInAllowed = new(StringComparer.OrdinalIgnoreCase)
    {
        ["Spotify.exe"] = "Spotify",
        ["SpotifyAB.SpotifyMusic"] = "Spotify",
        ["AppleInc.AppleMusicWin"] = "Apple Music",
        ["iTunes.exe"] = "iTunes",
        ["AppleInc.iTunes"] = "iTunes",
        ["TIDAL.exe"] = "Tidal",
        ["Plexamp.exe"] = "Plexamp",
        ["Cider.exe"] = "Cider",
        ["Qobuz.exe"] = "Qobuz",
        ["foobar2000.exe"] = "foobar2000",
        ["MusicBee.exe"] = "MusicBee",
        ["vlc.exe"] = "VLC",
        ["winamp.exe"] = "Winamp",
        ["AIMP.exe"] = "AIMP",
        ["MediaMonkeyEngine.exe"] = "MediaMonkey",
        ["MediaMonkey.exe"] = "MediaMonkey",
    };

    private static readonly HashSet<string> BuiltInIgnored = new(StringComparer.OrdinalIgnoreCase)
    {
        "chrome.exe",
        "msedge.exe",
        "firefox.exe",
        "brave.exe",
        "opera.exe",
        "vivaldi.exe",
        "arc.exe",
        "waterfox.exe",
        "Discord.exe",
        "ms-teams.exe",
        "Teams.exe",
        "Zoom.exe",
        "slack.exe",
    };

    private readonly bool includeDefaultPlayers;
    private readonly Dictionary<string, string?> userAllowed;
    private readonly HashSet<string> userIgnored;

    /// <summary>
    /// Initializes a new instance of the <see cref="PlayerClassifier"/> class.
    /// </summary>
    /// <param name="config">Adapter configuration supplying user and default player lists.</param>
    public PlayerClassifier(AdapterConfig config)
    {
        ArgumentNullException.ThrowIfNull(config);

        includeDefaultPlayers = config.IncludeDefaultPlayers;
        userAllowed = new Dictionary<string, string?>(StringComparer.OrdinalIgnoreCase);
        foreach (PlayerRule rule in config.AllowedPlayers)
        {
            string key = rule.AppId.Trim();
            userAllowed[key] = rule.DisplayName;
        }

        userIgnored = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (string appId in config.IgnoredPlayers)
        {
            userIgnored.Add(appId.Trim());
        }
    }

    /// <summary>
    /// Classifies an SMTC session by its source application identifier and media kind.
    /// </summary>
    /// <param name="appId">Raw Windows source application identifier.</param>
    /// <param name="mediaKind">Media kind reported by the SMTC session.</param>
    /// <returns>The resulting <see cref="PlayerDecision"/>.</returns>
    public PlayerDecision Classify(string appId, MediaKind mediaKind)
    {
        string trimmed = appId.Trim();
        string normalized = NormalizeAppId(trimmed);

        if (mediaKind is MediaKind.Video or MediaKind.Image)
        {
            return new PlayerDecision(PlayerBucket.Ignored, normalized, DeriveDisplayName(normalized));
        }

        if (trimmed.Length == 0)
        {
            return new PlayerDecision(PlayerBucket.Unknown, string.Empty, string.Empty);
        }

        if (TryMatchAllowed(userAllowed, trimmed, normalized, out string? customName))
        {
            string displayName = ResolveAllowedDisplayName(customName, trimmed, normalized);
            return new PlayerDecision(PlayerBucket.Allowed, normalized, displayName);
        }

        if (MatchesSet(userIgnored, trimmed, normalized))
        {
            return new PlayerDecision(PlayerBucket.Ignored, normalized, DeriveDisplayName(normalized));
        }

        if (includeDefaultPlayers)
        {
            if (TryMatchBuiltInAllowed(trimmed, normalized, out string? builtInName))
            {
                return new PlayerDecision(PlayerBucket.Allowed, normalized, builtInName!);
            }

            if (MatchesSet(BuiltInIgnored, trimmed, normalized))
            {
                return new PlayerDecision(PlayerBucket.Ignored, normalized, DeriveDisplayName(normalized));
            }
        }

        return new PlayerDecision(PlayerBucket.Unknown, normalized, DeriveDisplayName(normalized));
    }

    private static string NormalizeAppId(string trimmed)
    {
        if (trimmed.Length == 0)
        {
            return string.Empty;
        }

        int sepIndex = trimmed.LastIndexOfAny(PathSeparators);
        if (sepIndex >= 0)
        {
            string basename = trimmed[(sepIndex + 1)..];
            return basename.Length > 0 ? basename : trimmed;
        }

        int bangIndex = trimmed.IndexOf('!', StringComparison.Ordinal);
        if (bangIndex > 0 && !trimmed.EndsWith(ExeSuffix, StringComparison.OrdinalIgnoreCase))
        {
            int underscoreIndex = trimmed.LastIndexOf('_', bangIndex - 1);
            if (underscoreIndex > 0)
            {
                return trimmed[..underscoreIndex];
            }
        }

        return trimmed;
    }

    private static bool TryMatchAllowed(
        Dictionary<string, string?> lookup,
        string exact,
        string normalized,
        out string? displayName)
    {
        if (lookup.TryGetValue(exact, out displayName))
        {
            return true;
        }

        return lookup.TryGetValue(normalized, out displayName);
    }

    private static bool TryMatchBuiltInAllowed(string exact, string normalized, out string? displayName)
    {
        if (BuiltInAllowed.TryGetValue(exact, out displayName))
        {
            return true;
        }

        return BuiltInAllowed.TryGetValue(normalized, out displayName);
    }

    private static bool MatchesSet(HashSet<string> set, string exact, string normalized)
    {
        return set.Contains(exact) || set.Contains(normalized);
    }

    private static string ResolveAllowedDisplayName(string? customName, string exact, string normalized)
    {
        if (!string.IsNullOrWhiteSpace(customName))
        {
            return customName;
        }

        if (TryMatchBuiltInAllowed(exact, normalized, out string? builtInName))
        {
            return builtInName!;
        }

        return DeriveDisplayName(normalized);
    }

    private static string DeriveDisplayName(string normalized)
    {
        if (normalized.EndsWith(ExeSuffix, StringComparison.OrdinalIgnoreCase)
            && normalized.Length > ExeSuffix.Length)
        {
            return normalized[..^ExeSuffix.Length];
        }

        return normalized;
    }
}
