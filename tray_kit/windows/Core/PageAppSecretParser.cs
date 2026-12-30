using System;
using System.Collections.Generic;
using System.Text.Json;

namespace TrayKit.Core;

/// <summary>
/// Parses and validates the optional <c>secrets</c> array inside <c>page-app.json</c>.
/// </summary>
internal static class PageAppSecretParser
{
    private const int MaxSecrets = 16;
    private const int MaxSecretIdLength = 32;
    private const int MaxSecretLabelLength = 80;
    private const int MaxSecretHelpLength = 400;
    private const int MaxSecretEnvKeyLength = 64;
    private const int MaxTomlIdentifierLength = 64;
    private const int SecretModeReadWrite = 384;
    private const int SecretModeReadOnly = 256;

    /// <summary>
    /// Parses the optional <c>secrets</c> array from <paramref name="root"/>.
    /// </summary>
    /// <param name="root">Root JSON object of <c>page-app.json</c>.</param>
    /// <param name="secrets">Receives the parsed secret specifications on success.</param>
    /// <returns><see langword="true"/> if valid or absent; otherwise <see langword="false"/>.</returns>
    internal static bool TryParseOptionalSecrets(JsonElement root, out List<PageAppSecretSpec> secrets)
    {
        secrets = new List<PageAppSecretSpec>();
        if (!root.TryGetProperty("secrets", out JsonElement secretsElement))
        {
            return true;
        }

        if (secretsElement.ValueKind != JsonValueKind.Array)
        {
            return false;
        }

        HashSet<string> seenIds = new HashSet<string>(StringComparer.Ordinal);
        Dictionary<string, bool> targetIsToml = new Dictionary<string, bool>(StringComparer.OrdinalIgnoreCase);
        HashSet<(string Target, string Section, string Key)> seenTomlKeys = new HashSet<(string, string, string)>();

        foreach (JsonElement item in secretsElement.EnumerateArray())
        {
            if (secrets.Count == MaxSecrets
                || !TryParseSecretSpec(item, out PageAppSecretSpec? spec)
                || !seenIds.Add(spec!.Id)
                || !TryTrackTargetUniqueness(spec, targetIsToml, seenTomlKeys))
            {
                return false;
            }

            secrets.Add(spec);
        }

        return true;
    }

    private static bool TryTrackTargetUniqueness(
        PageAppSecretSpec spec,
        Dictionary<string, bool> targetIsToml,
        HashSet<(string Target, string Section, string Key)> seenTomlKeys)
    {
        if (spec.Format == PageAppSecretFormat.TomlKey)
        {
            if (targetIsToml.TryGetValue(spec.Target, out bool existingIsToml))
            {
                if (!existingIsToml)
                {
                    return false;
                }
            }
            else
            {
                targetIsToml[spec.Target] = true;
            }

            return seenTomlKeys.Add((spec.Target.ToUpperInvariant(), spec.Section!, spec.Key!));
        }

        return targetIsToml.TryAdd(spec.Target, false);
    }

    private static bool TryParseSecretSpec(JsonElement element, out PageAppSecretSpec? spec)
    {
        spec = null;
        if (element.ValueKind != JsonValueKind.Object
            || !StreamJsonHelper.TryGetRequiredString(element, "id", out string id)
            || !IsValidSecretId(id)
            || !StreamJsonHelper.TryGetRequiredString(element, "label", out string label)
            || !IsValidSecretLabel(label)
            || !TryParseOptionalSecretHelp(element, out string help)
            || !StreamJsonHelper.TryGetRequiredString(element, "target", out string target)
            || !PageAppSecretPath.TryParseTargetSegments(target, out _)
            || !TryParseOptionalEnvKey(element, out string? envKey)
            || !TryParseOptionalTomlIdentifier(element, "section", out string? section)
            || !TryParseOptionalTomlIdentifier(element, "key", out string? key)
            || !TryResolveFormat(element, envKey, section, key, out PageAppSecretFormat format)
            || !TryParseOptionalSecretMode(element, out int mode))
        {
            return false;
        }

        spec = new PageAppSecretSpec(id, label, help, target, envKey, mode, format, section, key);
        return true;
    }

    private static bool TryResolveFormat(
        JsonElement element,
        string? envKey,
        string? section,
        string? key,
        out PageAppSecretFormat format)
    {
        format = PageAppSecretFormat.Raw;
        if (!element.TryGetProperty("format", out JsonElement formatElement))
        {
            if (section is not null || key is not null)
            {
                return false;
            }

            format = envKey is not null ? PageAppSecretFormat.Env : PageAppSecretFormat.Raw;
            return true;
        }

        if (formatElement.ValueKind != JsonValueKind.String)
        {
            return false;
        }

        string rawFormat = formatElement.GetString()!;
        if (string.Equals(rawFormat, "raw", StringComparison.Ordinal))
        {
            format = PageAppSecretFormat.Raw;
            return envKey is null && section is null && key is null;
        }

        if (string.Equals(rawFormat, "env", StringComparison.Ordinal))
        {
            format = PageAppSecretFormat.Env;
            return envKey is not null && section is null && key is null;
        }

        if (string.Equals(rawFormat, "toml_key", StringComparison.Ordinal))
        {
            format = PageAppSecretFormat.TomlKey;
            return envKey is null && section is not null && key is not null;
        }

        return false;
    }

    private static bool TryParseOptionalSecretHelp(JsonElement element, out string help)
    {
        help = string.Empty;
        if (!element.TryGetProperty("help", out JsonElement helpElement))
        {
            return true;
        }

        if (helpElement.ValueKind != JsonValueKind.String)
        {
            return false;
        }

        string candidate = helpElement.GetString()!;
        if (candidate.Length > MaxSecretHelpLength
            || DisplayTextSanitizer.ContainsUnsafeControl(candidate.Replace("\n", string.Empty, StringComparison.Ordinal)))
        {
            return false;
        }

        help = candidate;
        return true;
    }

    private static bool TryParseOptionalEnvKey(JsonElement element, out string? envKey)
    {
        envKey = null;
        if (!element.TryGetProperty("env_key", out JsonElement envKeyElement)
            || envKeyElement.ValueKind == JsonValueKind.Null)
        {
            return true;
        }

        if (envKeyElement.ValueKind != JsonValueKind.String)
        {
            return false;
        }

        string candidate = envKeyElement.GetString()!;
        if (!IsValidEnvKey(candidate))
        {
            return false;
        }

        envKey = candidate;
        return true;
    }

    private static bool TryParseOptionalTomlIdentifier(JsonElement element, string propertyName, out string? identifier)
    {
        identifier = null;
        if (!element.TryGetProperty(propertyName, out JsonElement propElement)
            || propElement.ValueKind == JsonValueKind.Null)
        {
            return true;
        }

        if (propElement.ValueKind != JsonValueKind.String)
        {
            return false;
        }

        string candidate = propElement.GetString()!;
        if (candidate.Length > MaxTomlIdentifierLength || !TomlKeyUpdater.IsValidBareKey(candidate))
        {
            return false;
        }

        identifier = candidate;
        return true;
    }

    private static bool TryParseOptionalSecretMode(JsonElement element, out int mode)
    {
        mode = SecretModeReadWrite;
        if (!element.TryGetProperty("mode", out JsonElement modeElement))
        {
            return true;
        }

        return StreamJsonHelper.TryGetStrictInt32(modeElement, out mode)
            && (mode == SecretModeReadWrite || mode == SecretModeReadOnly);
    }

    private static bool IsValidSecretId(string value)
    {
        if (value.Length == 0 || value.Length > MaxSecretIdLength || !char.IsAsciiLetterLower(value[0]))
        {
            return false;
        }

        for (int i = 1; i < value.Length; i++)
        {
            char ch = value[i];
            if (!char.IsAsciiLetterLower(ch) && !char.IsAsciiDigit(ch) && ch != '-' && ch != '_')
            {
                return false;
            }
        }

        return true;
    }

    private static bool IsValidSecretLabel(string value) =>
        !string.IsNullOrWhiteSpace(value)
        && value.Length <= MaxSecretLabelLength
        && !DisplayTextSanitizer.ContainsUnsafeControl(value);

    private static bool IsValidEnvKey(string value)
    {
        if (value.Length == 0 || value.Length > MaxSecretEnvKeyLength || !char.IsAsciiLetterUpper(value[0]))
        {
            return false;
        }

        for (int i = 1; i < value.Length; i++)
        {
            char ch = value[i];
            if (!char.IsAsciiLetterUpper(ch) && !char.IsAsciiDigit(ch) && ch != '_')
            {
                return false;
            }
        }

        return true;
    }
}
