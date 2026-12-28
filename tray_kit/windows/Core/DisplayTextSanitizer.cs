using System;
using System.Text;

namespace TrayKit.Core;

/// <summary>
/// Sanitizes untrusted display strings for WPF menus, tooltips, and flyout banners by removing
/// control and bidirectional override characters and capping display length.
/// </summary>
public static class DisplayTextSanitizer
{
    private const string Ellipsis = "...";

    /// <summary>
    /// Returns <see langword="true"/> when <paramref name="text"/> contains any C0, DEL, C1,
    /// or Unicode bidirectional control character.
    /// </summary>
    /// <param name="text">The text to inspect.</param>
    /// <returns><see langword="true"/> if an unsafe control character is present.</returns>
    public static bool ContainsUnsafeControl(string text)
    {
        ArgumentNullException.ThrowIfNull(text);

        foreach (char ch in text)
        {
            if (IsUnsafeControl(ch))
            {
                return true;
            }
        }

        return false;
    }

    /// <summary>
    /// Strips C0, DEL, C1, and bidirectional control characters from <paramref name="text"/>,
    /// normalizes whitespace controls (<c>\r</c>, <c>\n</c>, <c>\t</c>) to single spaces, and
    /// truncates the result to <paramref name="maxLength"/> characters.
    /// </summary>
    /// <param name="text">The untrusted display text.</param>
    /// <param name="maxLength">Maximum length of the returned string.</param>
    /// <returns>The sanitized, length-bounded display text.</returns>
    public static string Sanitize(string text, int maxLength)
    {
        ArgumentNullException.ThrowIfNull(text);
        ArgumentOutOfRangeException.ThrowIfNegative(maxLength);

        StringBuilder builder = new StringBuilder(Math.Min(text.Length, maxLength));
        bool lastWasSpace = false;

        foreach (char ch in text)
        {
            if (ch == '\r' || ch == '\n' || ch == '\t')
            {
                if (!lastWasSpace && builder.Length > 0)
                {
                    builder.Append(' ');
                    lastWasSpace = true;
                }

                continue;
            }

            if (IsUnsafeControl(ch))
            {
                continue;
            }

            builder.Append(ch);
            lastWasSpace = ch == ' ';
        }

        string cleaned = builder.ToString().Trim();
        if (cleaned.Length <= maxLength)
        {
            return cleaned;
        }

        if (maxLength <= Ellipsis.Length)
        {
            return cleaned[..maxLength];
        }

        return string.Concat(cleaned.AsSpan(0, maxLength - Ellipsis.Length), Ellipsis);
    }

    private static bool IsUnsafeControl(char ch)
    {
        return ch < 0x20
            || ch == 0x7F
            || (ch >= 0x80 && ch <= 0x9F)
            || ch == '\u061C'
            || ch == '\u200E'
            || ch == '\u200F'
            || (ch >= '\u202A' && ch <= '\u202E')
            || (ch >= '\u2066' && ch <= '\u2069');
    }
}
