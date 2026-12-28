using System;
using System.Buffers;
using System.Diagnostics.CodeAnalysis;

namespace TrayKit.Core;

/// <summary>
/// Validates external URLs before launching them with the shell's default browser.
/// </summary>
public static class UrlGuard
{
    /// <summary>
    /// Maximum length permitted for an external URL.
    /// </summary>
    public const int MaxUrlLength = 2048;

    private static readonly SearchValues<char> AuthorityDelimiters = SearchValues.Create("/?#\\");

    /// <summary>
    /// Returns <see langword="true"/> when <paramref name="url"/> is an allowlisted external URL:
    /// an <c>https://</c> URL with a non-empty host, or an <c>http://</c> URL targeting
    /// <c>127.0.0.1</c> or <c>localhost</c>, without userinfo, control characters, or surrounding whitespace.
    /// </summary>
    /// <param name="url">The raw URL string to validate.</param>
    /// <returns><see langword="true"/> if allowed; otherwise <see langword="false"/>.</returns>
    [SuppressMessage(
        "Design",
        "CA1054:URI-like parameters should not be strings",
        Justification = "Validates raw untrusted URL text prior to Uri parsing.")]
    public static bool IsAllowedExternalUrl(string? url)
    {
        if (string.IsNullOrEmpty(url)
            || url.Length > MaxUrlLength
            || char.IsWhiteSpace(url[0])
            || char.IsWhiteSpace(url[^1])
            || DisplayTextSanitizer.ContainsUnsafeControl(url))
        {
            return false;
        }

        if (!Uri.TryCreate(url, UriKind.Absolute, out Uri? uri))
        {
            return false;
        }

        if (!string.IsNullOrEmpty(uri.UserInfo)
            || HasAuthorityAtSign(url)
            || string.IsNullOrEmpty(uri.Host))
        {
            return false;
        }

        if (string.Equals(uri.Scheme, Uri.UriSchemeHttps, StringComparison.OrdinalIgnoreCase))
        {
            return true;
        }

        if (string.Equals(uri.Scheme, Uri.UriSchemeHttp, StringComparison.OrdinalIgnoreCase))
        {
            return string.Equals(uri.Host, "127.0.0.1", StringComparison.OrdinalIgnoreCase)
                || string.Equals(uri.Host, "localhost", StringComparison.OrdinalIgnoreCase);
        }

        return false;
    }

    private static bool HasAuthorityAtSign(string url)
    {
        int markerIndex = url.IndexOf("://", StringComparison.Ordinal);
        if (markerIndex < 0)
        {
            return false;
        }

        ReadOnlySpan<char> afterScheme = url.AsSpan(markerIndex + 3);
        int authorityEnd = afterScheme.IndexOfAny(AuthorityDelimiters);
        ReadOnlySpan<char> authority = authorityEnd >= 0 ? afterScheme[..authorityEnd] : afterScheme;
        return authority.Contains('@');
    }
}
