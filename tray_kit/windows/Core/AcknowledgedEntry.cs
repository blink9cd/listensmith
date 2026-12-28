namespace TrayKit.Core;

/// <summary>
/// One persisted acknowledged problem entry.
/// </summary>
/// <param name="Key">The normalized steady-cause key of the acknowledged problem row.</param>
/// <param name="Light">The severity light at which the problem was acknowledged.</param>
public sealed record AcknowledgedEntry(string Key, Light Light);
