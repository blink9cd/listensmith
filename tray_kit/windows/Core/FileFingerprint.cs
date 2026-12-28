namespace TrayKit.Core;

/// <summary>
/// Minimal file metadata identifying one version of a watched file on disk.
/// </summary>
/// <param name="LastWriteUtcTicks">Last-write timestamp in UTC ticks.</param>
/// <param name="Length">File size in bytes.</param>
public sealed record FileFingerprint(long LastWriteUtcTicks, long Length);
