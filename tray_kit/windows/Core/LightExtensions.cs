using System.Collections.Frozen;
using System.Collections.Generic;

namespace TrayKit.Core;

/// <summary>
/// Ranking and accessible speech helpers for <see cref="Light"/>.
/// </summary>
public static class LightExtensions
{
    private static readonly FrozenDictionary<Light, int> Ranks = new Dictionary<Light, int>
    {
        [Light.Failed] = 0,
        [Light.Attention] = 1,
        [Light.Unknown] = 2,
        [Light.Finding] = 3,
        [Light.Good] = 4,
        [Light.Off] = 4,
    }.ToFrozenDictionary();

    private static readonly FrozenDictionary<Light, string> SpokenNames = new Dictionary<Light, string>
    {
        [Light.Good] = "healthy",
        [Light.Attention] = "alert",
        [Light.Failed] = "failed",
        [Light.Unknown] = "cannot judge",
        [Light.Finding] = "finding",
        [Light.Off] = "switched off",
    }.ToFrozenDictionary();

    /// <summary>
    /// Returns the severity rank of <paramref name="light"/>, worst first (0 is worst, 4 is best).
    /// </summary>
    /// <param name="light">The light to rank.</param>
    /// <returns>An integer rank matching <c>MenubarKitCore.Light.rank</c>.</returns>
    public static int Rank(this Light light) => Ranks[light];

    /// <summary>
    /// Returns the accessible spoken description of <paramref name="light"/>.
    /// </summary>
    /// <param name="light">The light to describe.</param>
    /// <returns>The spoken phrase matching <c>MenubarKitCore.Light.spokenName</c>.</returns>
    public static string SpokenName(this Light light) => SpokenNames[light];
}
