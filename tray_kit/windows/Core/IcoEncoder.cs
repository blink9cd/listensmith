using System;
using System.Collections.Generic;
using System.IO;

namespace TrayKit.Core;

/// <summary>
/// Encodes one or more PNG-compressed icon frames into a Windows ICO container byte array.
/// </summary>
public static class IcoEncoder
{
    private const ushort IcoType = 1;
    private const int HeaderBytes = 6;
    private const int EntryBytes = 16;
    private const int MaxDimension = 256;
    private const ushort ColorPlanes = 1;
    private const ushort BitsPerPixel = 32;

    /// <summary>
    /// Packs <paramref name="frames"/> into a little-endian Windows PNG-in-ICO binary payload.
    /// </summary>
    /// <param name="frames">Ordered list of PNG frames to include in the icon directory.</param>
    /// <returns>The encoded <c>.ico</c> file bytes.</returns>
    /// <exception cref="ArgumentNullException">Thrown when <paramref name="frames"/> is <see langword="null"/>.</exception>
    /// <exception cref="ArgumentException">
    /// Thrown when <paramref name="frames"/> is empty, exceeds <see cref="ushort.MaxValue"/> entries,
    /// or contains a <see langword="null"/> frame, an out-of-range size, or an empty PNG payload.
    /// </exception>
    public static byte[] Encode(IReadOnlyList<IcoFrame> frames)
    {
        ArgumentNullException.ThrowIfNull(frames);

        if (frames.Count == 0 || frames.Count > ushort.MaxValue)
        {
            throw new ArgumentException("ICO must contain between 1 and 65535 frames.", nameof(frames));
        }

        foreach (IcoFrame frame in frames)
        {
            if (frame is null)
            {
                throw new ArgumentException("ICO frames cannot contain null entries.", nameof(frames));
            }

            if (frame.Size <= 0 || frame.Size > MaxDimension)
            {
                throw new ArgumentException("ICO frame size must be between 1 and 256 pixels.", nameof(frames));
            }

            if (frame.PngBytes.IsEmpty)
            {
                throw new ArgumentException("ICO frame PNG payload cannot be empty.", nameof(frames));
            }
        }

        using MemoryStream stream = new MemoryStream();
        using BinaryWriter writer = new BinaryWriter(stream);

        // ICONDIR (6 bytes)
        writer.Write((ushort)0);
        writer.Write(IcoType);
        writer.Write((ushort)frames.Count);

        // ICONDIRENTRY (16 bytes per frame)
        uint currentOffset = checked((uint)(HeaderBytes + (EntryBytes * frames.Count)));
        foreach (IcoFrame frame in frames)
        {
            byte dimension = frame.Size == MaxDimension ? (byte)0 : (byte)frame.Size;
            uint byteLength = checked((uint)frame.PngBytes.Length);

            writer.Write(dimension);
            writer.Write(dimension);
            writer.Write((byte)0);
            writer.Write((byte)0);
            writer.Write(ColorPlanes);
            writer.Write(BitsPerPixel);
            writer.Write(byteLength);
            writer.Write(currentOffset);

            currentOffset = checked(currentOffset + byteLength);
        }

        foreach (IcoFrame frame in frames)
        {
            writer.Write(frame.PngBytes.Span);
        }

        writer.Flush();
        return stream.ToArray();
    }
}
