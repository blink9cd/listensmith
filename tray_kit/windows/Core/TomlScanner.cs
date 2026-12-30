using System;
using System.Collections.Generic;

namespace TrayKit.Core;

/// <summary>
/// Tracks TOML multiline-string and array bracket nesting while scanning line by line.
/// </summary>
internal static class TomlScanner
{
    /// <summary>
    /// Returns <see langword="true"/> when a triple-quoted TOML string starting at <paramref name="lineIndex"/>
    /// contains non-empty content and closes cleanly.
    /// </summary>
    /// <param name="rawValue">Raw trimmed value substring beginning with <c>"""</c> or <c>'''</c>.</param>
    /// <param name="lineTexts">All document line texts without line endings.</param>
    /// <param name="lineIndex">Zero-based index of the starting line.</param>
    /// <returns><see langword="true"/> if non-empty and properly closed; otherwise <see langword="false"/>.</returns>
    internal static bool IsNonEmptyMultilineString(
        string rawValue,
        IReadOnlyList<string> lineTexts,
        int lineIndex)
    {
        string delim = rawValue[..3];
        bool isBasic = delim[0] == '"';
        string rest = rawValue[3..];
        int sameLineClose = FindMultilineClose(rest, delim, isBasic);
        if (sameLineClose >= 0)
        {
            ReadOnlySpan<char> trailing = rest.AsSpan(sameLineClose + 3).Trim();
            return sameLineClose > 0 && (trailing.Length == 0 || trailing[0] == '#');
        }

        bool trimLeadingWs = false;
        ReadOnlySpan<char> firstLine = isBasic
            ? StripLineEndingBackslash(rest.AsSpan(), out trimLeadingWs)
            : rest.AsSpan();
        bool hasContent = firstLine.Length > 0;

        for (int i = lineIndex + 1; i < lineTexts.Count; i++)
        {
            string text = lineTexts[i];
            int start = 0;
            if (trimLeadingWs)
            {
                while (start < text.Length && (text[start] == ' ' || text[start] == '\t'))
                {
                    start++;
                }

                if (start == text.Length)
                {
                    continue;
                }

                trimLeadingWs = false;
            }

            string slice = start > 0 ? text[start..] : text;
            int closeIdx = FindMultilineClose(slice, delim, isBasic);
            if (closeIdx >= 0)
            {
                if (closeIdx > 0)
                {
                    hasContent = true;
                }

                ReadOnlySpan<char> trailing = slice.AsSpan(closeIdx + 3).Trim();
                return hasContent && (trailing.Length == 0 || trailing[0] == '#');
            }

            ReadOnlySpan<char> lineContent = isBasic
                ? StripLineEndingBackslash(slice.AsSpan(), out trimLeadingWs)
                : slice.AsSpan();
            if (lineContent.Length > 0)
            {
                hasContent = true;
            }
        }

        return false;
    }

    /// <summary>
    /// Finds the zero-based index of the final line belonging to the value starting at <paramref name="startIndex"/>.
    /// </summary>
    /// <param name="lineTexts">All document line texts without line endings.</param>
    /// <param name="startIndex">Starting line index of the assignment.</param>
    /// <returns>The closing line index.</returns>
    internal static int FindValueEndLine(IReadOnlyList<string> lineTexts, int startIndex)
    {
        ScanState state = Advance(lineTexts[startIndex], default);
        int idx = startIndex;
        while (!state.AtTopLevel && idx + 1 < lineTexts.Count)
        {
            idx++;
            state = Advance(lineTexts[idx], state);
        }

        return idx;
    }

    /// <summary>
    /// Advances TOML multiline-string and array bracket nesting state across <paramref name="line"/>.
    /// </summary>
    /// <param name="line">One line of TOML text without line ending.</param>
    /// <param name="state">Nesting state entering <paramref name="line"/>.</param>
    /// <returns>Updated nesting state after scanning <paramref name="line"/>.</returns>
    internal static ScanState Advance(string line, ScanState state)
    {
        string? ml = state.MultilineQuote;
        int depth = state.BracketDepth;
        int i = 0;
        int n = line.Length;
        while (i < n)
        {
            if (ml is not null)
            {
                if (ml[0] == '"' && line[i] == '\\')
                {
                    i += 2;
                    continue;
                }

                if (i + 3 <= n && line.AsSpan(i, 3).Equals(ml.AsSpan(), StringComparison.Ordinal))
                {
                    char quoteChar = ml[0];
                    int extra = 0;
                    while (extra < 2 && i + 3 + extra < n && line[i + 3 + extra] == quoteChar)
                    {
                        extra++;
                    }

                    ml = null;
                    i += 3 + extra;
                    continue;
                }

                i++;
                continue;
            }

            char ch = line[i];
            if (ch == '#')
            {
                break;
            }

            if (i + 3 <= n && (line.AsSpan(i, 3).Equals("\"\"\"", StringComparison.Ordinal)
                || line.AsSpan(i, 3).Equals("'''", StringComparison.Ordinal)))
            {
                ml = line.Substring(i, 3);
                i += 3;
                continue;
            }

            if (ch == '"')
            {
                i++;
                while (i < n && line[i] != '"')
                {
                    i += line[i] == '\\' ? 2 : 1;
                }

                i++;
                continue;
            }

            if (ch == '\'')
            {
                i++;
                while (i < n && line[i] != '\'')
                {
                    i++;
                }

                i++;
                continue;
            }

            if (ch == '[')
            {
                depth++;
            }
            else if (ch == ']')
            {
                depth = Math.Max(0, depth - 1);
            }

            i++;
        }

        return new ScanState(ml, depth);
    }

    private static ReadOnlySpan<char> StripLineEndingBackslash(
        ReadOnlySpan<char> line,
        out bool hasLineContinuation)
    {
        ReadOnlySpan<char> trimmedEnd = line.TrimEnd(" \t");
        if (trimmedEnd.Length > 0 && trimmedEnd[^1] == '\\')
        {
            int backslashes = 0;
            for (int j = trimmedEnd.Length - 1; j >= 0 && trimmedEnd[j] == '\\'; j--)
            {
                backslashes++;
            }

            if ((backslashes & 1) == 1)
            {
                hasLineContinuation = true;
                return trimmedEnd[..^1];
            }
        }

        hasLineContinuation = false;
        return line;
    }

    private static int FindMultilineClose(string text, string delim, bool isBasic)
    {
        char quoteChar = delim[0];
        int i = 0;
        while (i <= text.Length - 3)
        {
            if (isBasic && text[i] == '\\')
            {
                i += 2;
                continue;
            }

            if (text.AsSpan(i, 3).Equals(delim.AsSpan(), StringComparison.Ordinal))
            {
                int extra = 0;
                while (extra < 2 && i + 3 + extra < text.Length && text[i + 3 + extra] == quoteChar)
                {
                    extra++;
                }

                return i + extra;
            }

            i++;
        }

        return -1;
    }

    /// <summary>
    /// Line-to-line TOML nesting state for multiline strings and arrays.
    /// </summary>
    /// <param name="MultilineQuote">Active triple-quote delimiter (<c>"""</c> or <c>'''</c>), or <see langword="null"/>.</param>
    /// <param name="BracketDepth">Current open array bracket depth.</param>
    internal readonly record struct ScanState(string? MultilineQuote, int BracketDepth)
    {
        /// <summary>Gets a value indicating whether the scanner is outside multiline strings and arrays.</summary>
        public bool AtTopLevel => MultilineQuote is null && BracketDepth == 0;
    }
}
