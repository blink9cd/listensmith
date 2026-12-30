using System;
using System.IO;

namespace TrayKit.Core;

/// <summary>
/// Bounded stream copy helpers that refuse inputs exceeding a configured byte limit.
/// </summary>
public static class StreamCopyHelper
{
    private const int CopyBufferSize = 64 * 1024;

    /// <summary>
    /// Copies all bytes from <paramref name="source"/> to <paramref name="destination"/>,
    /// throwing <see cref="IOException"/> if the source yields more than <paramref name="maxBytes"/> bytes.
    /// </summary>
    /// <param name="source">Readable source stream.</param>
    /// <param name="destination">Writable destination stream.</param>
    /// <param name="maxBytes">Maximum number of bytes allowed to be copied (must be non-negative).</param>
    /// <exception cref="ArgumentNullException"><paramref name="source"/> or <paramref name="destination"/> is <see langword="null"/>.</exception>
    /// <exception cref="ArgumentOutOfRangeException"><paramref name="maxBytes"/> is negative.</exception>
    /// <exception cref="IOException">The source stream yields more than <paramref name="maxBytes"/> bytes.</exception>
    public static void CopyBounded(Stream source, Stream destination, long maxBytes)
    {
        ArgumentNullException.ThrowIfNull(source);
        ArgumentNullException.ThrowIfNull(destination);
        ArgumentOutOfRangeException.ThrowIfNegative(maxBytes);

        byte[] buffer = new byte[CopyBufferSize];
        long totalBytes = 0;
        int bytesRead;
        while ((bytesRead = source.Read(buffer.AsSpan())) > 0)
        {
            totalBytes += bytesRead;
            if (totalBytes > maxBytes)
            {
                throw new IOException("Source file exceeds maximum save size limit.");
            }

            destination.Write(buffer.AsSpan(0, bytesRead));
        }
    }
}
