using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;

namespace TrayKit.Core;

/// <summary>
/// Pure, line-preserving reader and updater for string keys inside TOML <c>[section]</c> tables.
/// </summary>
public static class TomlKeyUpdater
{
    /// <summary>
    /// Returns <see langword="true"/> when <paramref name="content"/> contains a non-empty string
    /// value for <paramref name="key"/> inside <c>[<paramref name="section"/>]</c>.
    /// </summary>
    /// <param name="content">Full TOML document text.</param>
    /// <param name="section">Target TOML bare-key section name.</param>
    /// <param name="key">Target TOML bare-key entry name.</param>
    /// <returns><see langword="true"/> if the key exists with a non-empty quoted string value; otherwise <see langword="false"/>.</returns>
    public static bool HasValue(string content, string section, string key)
    {
        ArgumentNullException.ThrowIfNull(content);
        ValidateBareKey(section, nameof(section));
        ValidateBareKey(key, nameof(key));

        List<TomlLine> lines = SplitLines(content);
        string[] lineTexts = GetLineTexts(lines);
        bool inSection = false;
        TomlScanner.ScanState state = default;
        for (int i = 0; i < lines.Count; i++)
        {
            string trimmed = lines[i].Text.Trim();
            if (state.AtTopLevel)
            {
                if (trimmed.Length == 0 || trimmed[0] == '#')
                {
                    continue;
                }

                if (trimmed[0] == '[')
                {
                    inSection = IsMatchingSectionHeader(trimmed, section);
                    continue;
                }

                if (inSection && TrySplitKeyAssignment(trimmed, key, out string rawValue))
                {
                    return IsNonEmptyQuotedString(rawValue, lineTexts, i);
                }
            }

            state = TomlScanner.Advance(lines[i].Text, state);
        }

        return false;
    }

    /// <summary>
    /// Inserts or replaces <paramref name="key"/> inside <c>[<paramref name="section"/>]</c> with
    /// a TOML basic string representation of <paramref name="value"/>, preserving sibling keys,
    /// comments, and line endings.
    /// </summary>
    /// <param name="content">Existing TOML document text (may be empty).</param>
    /// <param name="section">Target TOML bare-key section name.</param>
    /// <param name="key">Target TOML bare-key entry name.</param>
    /// <param name="value">String value to store.</param>
    /// <returns>The updated TOML document text.</returns>
    public static string UpsertStringValue(string content, string section, string key, string value)
    {
        ArgumentNullException.ThrowIfNull(content);
        ValidateBareKey(section, nameof(section));
        ValidateBareKey(key, nameof(key));
        ArgumentNullException.ThrowIfNull(value);

        string newline = content.Contains("\r\n", StringComparison.Ordinal) ? "\r\n" : "\n";
        string formattedEntry = $"{key} = {FormatBasicString(value)}";
        List<TomlLine> lines = SplitLines(content);

        int sectionHeaderIndex = -1;
        int sectionEndIndex = lines.Count;
        string[] lineTexts = GetLineTexts(lines);
        bool inSection = false;
        TomlScanner.ScanState state = default;

        for (int i = 0; i < lines.Count; i++)
        {
            string trimmed = lines[i].Text.Trim();
            if (state.AtTopLevel)
            {
                if (trimmed.Length == 0 || trimmed[0] == '#')
                {
                    continue;
                }

                if (trimmed[0] == '[')
                {
                    if (inSection)
                    {
                        sectionEndIndex = i;
                        break;
                    }

                    if (IsMatchingSectionHeader(trimmed, section))
                    {
                        inSection = true;
                        sectionHeaderIndex = i;
                    }

                    continue;
                }

                if (inSection && TrySplitKeyAssignment(trimmed, key, out _))
                {
                    int endIdx = TomlScanner.FindValueEndLine(lineTexts, i);
                    lines[i] = new TomlLine(formattedEntry, lines[endIdx].Ending);
                    if (endIdx > i)
                    {
                        lines.RemoveRange(i + 1, endIdx - i);
                    }

                    return JoinLines(lines);
                }
            }

            state = TomlScanner.Advance(lines[i].Text, state);
        }

        if (sectionHeaderIndex >= 0)
        {
            InsertIntoExistingSection(lines, sectionHeaderIndex, sectionEndIndex, formattedEntry, newline);
        }
        else
        {
            AppendNewSection(lines, section, formattedEntry, newline);
        }

        return JoinLines(lines);
    }

    /// <summary>
    /// Removes <paramref name="key"/> from <c>[<paramref name="section"/>]</c> while preserving
    /// sibling keys, comments, other sections, and line endings.
    /// </summary>
    /// <param name="content">Existing TOML document text.</param>
    /// <param name="section">Target TOML bare-key section name.</param>
    /// <param name="key">Target TOML bare-key entry name.</param>
    /// <returns>The updated TOML document text.</returns>
    public static string RemoveKey(string content, string section, string key)
    {
        ArgumentNullException.ThrowIfNull(content);
        ValidateBareKey(section, nameof(section));
        ValidateBareKey(key, nameof(key));

        List<TomlLine> lines = SplitLines(content);
        string[] lineTexts = GetLineTexts(lines);
        bool inSection = false;
        bool removed = false;
        TomlScanner.ScanState state = default;

        List<TomlLine> output = new List<TomlLine>(lines.Count);
        for (int i = 0; i < lines.Count; i++)
        {
            TomlLine line = lines[i];
            string trimmed = line.Text.Trim();
            if (state.AtTopLevel)
            {
                if (trimmed.Length > 0 && trimmed[0] == '[')
                {
                    inSection = IsMatchingSectionHeader(trimmed, section);
                    output.Add(line);
                    continue;
                }

                if (inSection
                    && trimmed.Length > 0
                    && trimmed[0] != '#'
                    && TrySplitKeyAssignment(trimmed, key, out _))
                {
                    removed = true;
                    i = TomlScanner.FindValueEndLine(lineTexts, i);
                    continue;
                }
            }

            state = TomlScanner.Advance(line.Text, state);
            output.Add(line);
        }

        return removed ? JoinLines(output) : content;
    }

    /// <summary>
    /// Returns <see langword="true"/> when <paramref name="identifier"/> is a non-empty TOML bare key
    /// matching <c>^[A-Za-z0-9_-]+$</c>.
    /// </summary>
    /// <param name="identifier">Candidate TOML bare-key identifier.</param>
    /// <returns><see langword="true"/> if valid; otherwise <see langword="false"/>.</returns>
    internal static bool IsValidBareKey(string identifier)
    {
        if (string.IsNullOrEmpty(identifier))
        {
            return false;
        }

        foreach (char ch in identifier)
        {
            if (!char.IsAsciiLetterOrDigit(ch) && ch != '_' && ch != '-')
            {
                return false;
            }
        }

        return true;
    }

    private static void ValidateBareKey(string identifier, string paramName)
    {
        if (!IsValidBareKey(identifier))
        {
            throw new ArgumentException("TOML identifier must be non-empty and match [A-Za-z0-9_-]+.", paramName);
        }
    }

    private static void InsertIntoExistingSection(
        List<TomlLine> lines,
        int sectionHeaderIndex,
        int sectionEndIndex,
        string formattedEntry,
        string newline)
    {
        int insertAt = sectionEndIndex;
        while (insertAt > sectionHeaderIndex + 1 && string.IsNullOrWhiteSpace(lines[insertAt - 1].Text))
        {
            insertAt--;
        }

        if (lines[insertAt - 1].Ending.Length == 0)
        {
            lines[insertAt - 1] = new TomlLine(lines[insertAt - 1].Text, newline);
        }

        lines.Insert(insertAt, new TomlLine(formattedEntry, newline));
    }

    private static void AppendNewSection(
        List<TomlLine> lines,
        string section,
        string formattedEntry,
        string newline)
    {
        if (lines.Count > 0)
        {
            TomlLine last = lines[^1];
            if (last.Ending.Length == 0)
            {
                lines[^1] = new TomlLine(last.Text, newline);
            }

            if (!string.IsNullOrWhiteSpace(lines[^1].Text))
            {
                lines.Add(new TomlLine(string.Empty, newline));
            }
        }

        lines.Add(new TomlLine($"[{section}]", newline));
        lines.Add(new TomlLine(formattedEntry, newline));
    }

    private static bool IsMatchingSectionHeader(string trimmed, string section)
    {
        if (trimmed.StartsWith("[[", StringComparison.Ordinal))
        {
            return false;
        }

        int closeBracket = trimmed.IndexOf(']', StringComparison.Ordinal);
        if (closeBracket < 2)
        {
            return false;
        }

        ReadOnlySpan<char> trailing = trimmed.AsSpan(closeBracket + 1).Trim();
        if (trailing.Length > 0 && trailing[0] != '#')
        {
            return false;
        }

        ReadOnlySpan<char> headerName = trimmed.AsSpan(1, closeBracket - 1).Trim();
        return headerName.Equals(section.AsSpan(), StringComparison.Ordinal);
    }

    private static bool TrySplitKeyAssignment(string trimmed, string key, out string rawValue)
    {
        rawValue = string.Empty;
        int equalsIndex = trimmed.IndexOf('=', StringComparison.Ordinal);
        if (equalsIndex <= 0)
        {
            return false;
        }

        ReadOnlySpan<char> leftKey = trimmed.AsSpan(0, equalsIndex).Trim();
        if (!leftKey.Equals(key.AsSpan(), StringComparison.Ordinal))
        {
            return false;
        }

        rawValue = trimmed[(equalsIndex + 1)..].Trim();
        return true;
    }

    private static string[] GetLineTexts(List<TomlLine> lines)
    {
        string[] texts = new string[lines.Count];
        for (int i = 0; i < lines.Count; i++)
        {
            texts[i] = lines[i].Text;
        }

        return texts;
    }

    private static bool IsNonEmptyQuotedString(string rawValue, IReadOnlyList<string> lineTexts, int lineIndex)
    {
        if (rawValue.Length < 2)
        {
            return false;
        }

        if (rawValue.StartsWith("\"\"\"", StringComparison.Ordinal)
            || rawValue.StartsWith("'''", StringComparison.Ordinal))
        {
            return TomlScanner.IsNonEmptyMultilineString(rawValue, lineTexts, lineIndex);
        }

        if (rawValue[0] == '"')
        {
            bool escaped = false;
            for (int i = 1; i < rawValue.Length; i++)
            {
                char ch = rawValue[i];
                if (escaped)
                {
                    escaped = false;
                    continue;
                }

                if (ch == '\\')
                {
                    escaped = true;
                    continue;
                }

                if (ch == '"')
                {
                    ReadOnlySpan<char> trailing = rawValue.AsSpan(i + 1).Trim();
                    return i > 1 && (trailing.Length == 0 || trailing[0] == '#');
                }
            }

            return false;
        }

        if (rawValue[0] == '\'')
        {
            int closeQuote = rawValue.IndexOf('\'', 1);
            if (closeQuote < 0)
            {
                return false;
            }

            ReadOnlySpan<char> trailing = rawValue.AsSpan(closeQuote + 1).Trim();
            return closeQuote > 1 && (trailing.Length == 0 || trailing[0] == '#');
        }

        return false;
    }

    private static string FormatBasicString(string value)
    {
        StringBuilder builder = new StringBuilder(value.Length + 2);
        builder.Append('"');
        foreach (char ch in value)
        {
            switch (ch)
            {
                case '\\':
                    builder.Append("\\\\");
                    break;
                case '"':
                    builder.Append("\\\"");
                    break;
                case '\n':
                    builder.Append("\\n");
                    break;
                case '\r':
                    builder.Append("\\r");
                    break;
                case '\t':
                    builder.Append("\\t");
                    break;
                default:
                    if (ch < 0x20 || ch == 0x7F)
                    {
                        builder.Append(CultureInfo.InvariantCulture, $"\\u{(int)ch:X4}");
                    }
                    else
                    {
                        builder.Append(ch);
                    }

                    break;
            }
        }

        builder.Append('"');
        return builder.ToString();
    }

    private static List<TomlLine> SplitLines(string content)
    {
        List<TomlLine> lines = new List<TomlLine>();
        int start = 0;
        for (int i = 0; i < content.Length; i++)
        {
            if (content[i] == '\n')
            {
                if (i > start && content[i - 1] == '\r')
                {
                    lines.Add(new TomlLine(content[start..(i - 1)], "\r\n"));
                }
                else
                {
                    lines.Add(new TomlLine(content[start..i], "\n"));
                }

                start = i + 1;
            }
        }

        if (start < content.Length)
        {
            lines.Add(new TomlLine(content[start..], string.Empty));
        }

        return lines;
    }

    private static string JoinLines(List<TomlLine> lines)
    {
        StringBuilder builder = new StringBuilder();
        foreach (TomlLine line in lines)
        {
            builder.Append(line.Text);
            builder.Append(line.Ending);
        }

        return builder.ToString();
    }

    private readonly record struct TomlLine(string Text, string Ending);
}
