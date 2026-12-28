namespace TrayKit.Core;

/// <summary>
/// Stat metadata gathered by the OS seam before reading a tray file.
/// </summary>
/// <param name="Exists">Whether the target path exists.</param>
/// <param name="IsRegularFile">Whether the target path is a regular file.</param>
/// <param name="IsReparsePoint">Whether the target path is a Windows reparse point (symlink or junction).</param>
/// <param name="Length">The reported file length in bytes.</param>
public sealed record FileFacts(bool Exists, bool IsRegularFile, bool IsReparsePoint, long Length);
