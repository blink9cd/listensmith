using System;
using System.Text.RegularExpressions;

namespace TrayKit.Core;

/// <summary>
/// Produces a steady cause fingerprint from a row's display text by stripping moving
/// elapsed-time and read-at phrases so acknowledged problems remain quiet across refreshes.
/// </summary>
public static class CauseSteady
{
    private const string LongUnit = "(?:seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?|months?|years?)";
    private const string ShortUnit = "[smhdw]";
    private const string Number = @"(?<![\w.,:/#$-])\d[\d,]*(?:\.\d+)?";
    private const string Piece = $"{Number}\\s?(?:{LongUnit}|{ShortUnit})(?!\\w)";
    private const string Chain = $"{Piece}(?:(?:,\\s*|\\s+and\\s+|\\s+){Piece})*";
    private const string Worded = $"(?<!\\w)(?:(?:an?|one|a few|several)\\s+{LongUnit}|(?:a moment|moments))";
    private const string Qualifier = @"(?:(?<!\w)(?:for|about|around|roughly|nearly|almost|over|more than|less than|at least)\s+|[<>~]=?\s*)";
    private const string Lead = @"(?<!\w)(?:in|within|after|past|last|idle)\s+";
    private const string Trail = @"\s+(?:ago|old)(?!\w)";

    private const string Moment =
        @"(?:an earlier check|\d{4}-\d\d-\d\d(?:[T ]\d\d:\d\d[\w:.+-]*(?: UTC)?)?"
        + @"|(?:yesterday |[a-z]{3} \d{1,2} )?\d{1,2}:\d\d(?: ?[ap]m)?)(?!\w)";

    private const RegexOptions CaseInsensitiveOptions =
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant | RegexOptions.Compiled;

    private const RegexOptions StructuralOptions =
        RegexOptions.CultureInvariant | RegexOptions.Compiled;

    private static readonly TimeSpan MatchTimeout = TimeSpan.FromSeconds(1);

    private static readonly char[] TrailingTrimChars = [' ', ':', ',', '-'];

    // Matches "as of <moment>" as a prefix ("As of 3:30 PM: ", "as of 3:30 PM, ") or suffix
    // (" as of 3:30 PM", ", as of 2026-12-19T08:30:00Z"). Non-time phrases ("As of build 12") stay.
    private static readonly Regex ReadAtRegex = new Regex(
        $@",?\s*(?<!\w)as of {Moment}(?:[:,]\s*)?",
        CaseInsensitiveOptions,
        MatchTimeout);

    // Matches moving elapsed ages and durations ("36 hours ago", "12 minutes ago", "for 3 days",
    // "2 h 15 min", "3-day-old", "just now", "a few minutes ago"), keeping lead words via group 1.
    private static readonly Regex ElapsedRegex = new Regex(
        string.Join(
            '|',
            $"{Qualifier}*(?:{Chain}|{Worded}){Trail}",
            $"{Number}-{LongUnit}-old(?!\\w)",
            @"(?<!\w)just now(?!\w)",
            $"{Qualifier}*{Chain}(?=\\s+(?:since|after)(?!\\w))",
            $"({Lead}){Qualifier}*{Chain}",
            $"{Qualifier}+{Chain}",
            $"(?:{Piece}\\s+)*{Number}\\s?{LongUnit}(?!\\w)(?:\\s+{Piece})*"),
        CaseInsensitiveOptions,
        MatchTimeout);

    private static readonly Regex EmptyParensRegex = CreateStructuralRegex(@"\(\s*\)");
    private static readonly Regex WhitespaceRegex = CreateStructuralRegex(@"\s+");
    private static readonly Regex SpaceBeforePunctuationRegex = CreateStructuralRegex(@" (?=[,;:.)])");

    /// <summary>
    /// Strips moving elapsed-time and <c>as of ...</c> phrases from <paramref name="text"/>,
    /// preserving dates, clock times, IDs, counts, and exit codes.
    /// </summary>
    /// <param name="text">The raw row display text.</param>
    /// <returns>
    /// The normalized steady cause string, or the trimmed original <paramref name="text"/> if
    /// stripping would leave an empty string.
    /// </returns>
    public static string Normalize(string text)
    {
        ArgumentNullException.ThrowIfNull(text);

        string cleaned = ReadAtRegex.Replace(text, string.Empty);
        cleaned = ElapsedRegex.Replace(cleaned, "$1");
        cleaned = EmptyParensRegex.Replace(cleaned, string.Empty);
        cleaned = WhitespaceRegex.Replace(cleaned, " ");
        cleaned = SpaceBeforePunctuationRegex.Replace(cleaned, string.Empty);
        cleaned = cleaned.Trim().TrimEnd(TrailingTrimChars).Trim();

        return cleaned.Length > 0 ? cleaned : text.Trim();
    }

    private static Regex CreateStructuralRegex(string pattern) =>
        new Regex(pattern, StructuralOptions, MatchTimeout);
}
