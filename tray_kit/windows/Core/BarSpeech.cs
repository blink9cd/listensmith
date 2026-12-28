using System;
using System.Collections.Frozen;
using System.Collections.Generic;
using System.Globalization;

namespace TrayKit.Core;

/// <summary>
/// Produces accessible spoken descriptions of a tray summary, mirroring <c>MenubarKitCore.BarSpeech</c>.
/// </summary>
public static class BarSpeech
{
    private static readonly FrozenDictionary<Light, string> ZeroCountWords = new Dictionary<Light, string>
    {
        [Light.Good] = "all clear",
        [Light.Attention] = "alert",
        [Light.Failed] = "failed",
        [Light.Unknown] = "status unknown",
        [Light.Finding] = "to triage",
        [Light.Off] = "switched off",
    }.ToFrozenDictionary();

    /// <summary>
    /// Formats the status words for <paramref name="s"/> without an application name prefix.
    /// </summary>
    /// <param name="s">The current tray summary.</param>
    /// <returns>The status phrase string.</returns>
    public static string Words(TraySummary s)
    {
        ArgumentNullException.ThrowIfNull(s);

        if (s.Count == 0)
        {
            return ZeroCountWords[s.Worst];
        }

        string phrase = s.Worst switch
        {
            Light.Finding => "to triage",
            Light.Attention => s.Count == 1 ? "alert" : "alerts",
            Light.Failed => s.Count == 1 ? "failure" : "failures",
            Light.Unknown => "unknown",
            _ => s.Count == 1 ? "alert" : "alerts",
        };
        return string.Format(CultureInfo.InvariantCulture, "{0} {1}", s.Count, phrase);
    }

    /// <summary>
    /// Formats the accessible spoken label for <paramref name="app"/> showing <paramref name="s"/>.
    /// </summary>
    /// <param name="app">The tool's display name.</param>
    /// <param name="s">The current tray summary.</param>
    /// <returns>The spoken description string.</returns>
    public static string Describe(string app, TraySummary s)
    {
        ArgumentNullException.ThrowIfNull(app);
        ArgumentNullException.ThrowIfNull(s);

        return string.Format(CultureInfo.InvariantCulture, "{0}: {1}", app, Words(s));
    }
}
