using System;
using System.Buffers.Binary;
using System.Collections;
using System.Collections.Generic;
using Xunit;

namespace TrayKit.Core.Tests;

public sealed class IcoEncoderTests
{
    [Fact]
    public void Encode_writes_valid_multi_frame_ico_header_entries_and_payloads()
    {
        byte[] png16 = [0x89, 0x50, 0x4E, 0x47, 0x01, 0x02];
        byte[] png32 = [0x89, 0x50, 0x4E, 0x47, 0x03, 0x04, 0x05];
        byte[] png256 = [0x89, 0x50, 0x4E, 0x47, 0x06, 0x07, 0x08, 0x09];

        IcoFrame[] frames =
        [
            new IcoFrame(16, png16),
            new IcoFrame(32, png32),
            new IcoFrame(256, png256),
        ];

        byte[] ico = IcoEncoder.Encode(frames);

        int expectedHeaderAndDir = 6 + (16 * 3);
        Assert.Equal(expectedHeaderAndDir + png16.Length + png32.Length + png256.Length, ico.Length);

        // ICONDIR (6 bytes)
        Assert.Equal((ushort)0, BinaryPrimitives.ReadUInt16LittleEndian(ico.AsSpan(0, 2)));
        Assert.Equal((ushort)1, BinaryPrimitives.ReadUInt16LittleEndian(ico.AsSpan(2, 2)));
        Assert.Equal((ushort)3, BinaryPrimitives.ReadUInt16LittleEndian(ico.AsSpan(4, 2)));

        // Entry 0: 16x16 -- prose: ignore[entry-tag] ICO directory index
        int offset0 = expectedHeaderAndDir;
        AssertEntry(ico.AsSpan(6, 16), 16, 16, (uint)png16.Length, (uint)offset0);
        Assert.Equal(png16, ico.AsSpan(offset0, png16.Length).ToArray());

        // Entry 1: 32x32 -- prose: ignore[entry-tag] ICO directory index
        int offset1 = offset0 + png16.Length;
        AssertEntry(ico.AsSpan(22, 16), 32, 32, (uint)png32.Length, (uint)offset1);
        Assert.Equal(png32, ico.AsSpan(offset1, png32.Length).ToArray());

        // Entry 2: 256x256 encoded as 0x0 -- prose: ignore[entry-tag] ICO directory index
        int offset2 = offset1 + png32.Length;
        AssertEntry(ico.AsSpan(38, 16), 0, 0, (uint)png256.Length, (uint)offset2);
        Assert.Equal(png256, ico.AsSpan(offset2, png256.Length).ToArray());
    }

    [Fact]
    public void Encode_rejects_null_frames_list()
    {
        Assert.Throws<ArgumentNullException>(() => IcoEncoder.Encode(null!));
    }

    [Fact]
    public void Encode_rejects_empty_frames_list()
    {
        Assert.Throws<ArgumentException>(() => IcoEncoder.Encode([]));
    }

    [Fact]
    public void Encode_rejects_too_many_frames()
    {
        IReadOnlyList<IcoFrame> oversized = new OversizedFrameList(ushort.MaxValue + 1);
        Assert.Throws<ArgumentException>(() => IcoEncoder.Encode(oversized));
    }

    [Fact]
    public void Encode_rejects_null_frame_element()
    {
        IcoFrame[] frames = [null!];
        Assert.Throws<ArgumentException>(() => IcoEncoder.Encode(frames));
    }

    [Theory]
    [InlineData(0)]
    [InlineData(-1)]
    [InlineData(257)]
    public void Encode_rejects_out_of_range_frame_size(int badSize)
    {
        IcoFrame[] frames = [new IcoFrame(badSize, new byte[] { 0x89, 0x50 })];
        Assert.Throws<ArgumentException>(() => IcoEncoder.Encode(frames));
    }

    [Fact]
    public void Encode_rejects_empty_png_bytes()
    {
        IcoFrame[] frames = [new IcoFrame(16, ReadOnlyMemory<byte>.Empty)];
        Assert.Throws<ArgumentException>(() => IcoEncoder.Encode(frames));
    }

    private static void AssertEntry(
        ReadOnlySpan<byte> entry,
        byte expectedWidth,
        byte expectedHeight,
        uint expectedLength,
        uint expectedOffset)
    {
        Assert.Equal(expectedWidth, entry[0]);
        Assert.Equal(expectedHeight, entry[1]);
        Assert.Equal((byte)0, entry[2]);
        Assert.Equal((byte)0, entry[3]);
        Assert.Equal((ushort)1, BinaryPrimitives.ReadUInt16LittleEndian(entry.Slice(4, 2)));
        Assert.Equal((ushort)32, BinaryPrimitives.ReadUInt16LittleEndian(entry.Slice(6, 2)));
        Assert.Equal(expectedLength, BinaryPrimitives.ReadUInt32LittleEndian(entry.Slice(8, 4)));
        Assert.Equal(expectedOffset, BinaryPrimitives.ReadUInt32LittleEndian(entry.Slice(12, 4)));
    }

    private sealed class OversizedFrameList(int count) : IReadOnlyList<IcoFrame>
    {
        public int Count => count;

        public IcoFrame this[int index] => throw new NotSupportedException();

        public IEnumerator<IcoFrame> GetEnumerator() => throw new NotSupportedException();

        IEnumerator IEnumerable.GetEnumerator() => throw new NotSupportedException();
    }
}
