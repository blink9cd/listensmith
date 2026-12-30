using System;
using System.IO;
using Xunit;

namespace TrayKit.Core.Tests;

public sealed class StreamCopyHelperTests
{
    [Fact]
    public void CopyBounded_succeeds_when_source_equals_maxBytes()
    {
        byte[] payload = new byte[16];
        for (int i = 0; i < payload.Length; i++)
        {
            payload[i] = (byte)(i + 1);
        }

        using MemoryStream source = new MemoryStream(payload);
        using MemoryStream destination = new MemoryStream();

        StreamCopyHelper.CopyBounded(source, destination, maxBytes: payload.Length);

        Assert.Equal(payload, destination.ToArray());
    }

    [Fact]
    public void CopyBounded_succeeds_when_empty_stream_and_zero_maxBytes()
    {
        using MemoryStream source = new MemoryStream([]);
        using MemoryStream destination = new MemoryStream();

        StreamCopyHelper.CopyBounded(source, destination, maxBytes: 0);

        Assert.Empty(destination.ToArray());
    }

    [Fact]
    public void CopyBounded_throws_IOException_when_source_exceeds_maxBytes_without_writing_past_limit()
    {
        byte[] payload = new byte[17];
        using MemoryStream source = new MemoryStream(payload);
        using MemoryStream destination = new MemoryStream();

        Assert.Throws<IOException>(() => StreamCopyHelper.CopyBounded(source, destination, maxBytes: 16));
        Assert.True(destination.Length <= 16);
    }

    [Fact]
    public void CopyBounded_throws_IOException_on_overflowing_chunk_without_writing_overflow_chunk()
    {
        byte[] payload = new byte[20];
        for (int i = 0; i < payload.Length; i++)
        {
            payload[i] = (byte)(i + 1);
        }

        using ChunkedReadStream source = new ChunkedReadStream(payload, maxChunkSize: 10);
        using MemoryStream destination = new MemoryStream();

        Assert.Throws<IOException>(() => StreamCopyHelper.CopyBounded(source, destination, maxBytes: 16));
        Assert.Equal(10, destination.Length);
    }

    [Fact]
    public void CopyBounded_succeeds_with_multi_chunk_partial_reads()
    {
        byte[] payload = new byte[(64 * 1024) + 123];
        for (int i = 0; i < payload.Length; i++)
        {
            payload[i] = (byte)(i % 251);
        }

        using ChunkedReadStream source = new ChunkedReadStream(payload, maxChunkSize: 1009);
        using MemoryStream destination = new MemoryStream();

        StreamCopyHelper.CopyBounded(source, destination, maxBytes: payload.Length);

        Assert.Equal(payload, destination.ToArray());
    }

    [Fact]
    public void CopyBounded_validates_arguments()
    {
        using MemoryStream stream = new MemoryStream();

        Assert.Throws<ArgumentNullException>(() => StreamCopyHelper.CopyBounded(null!, stream, 10));
        Assert.Throws<ArgumentNullException>(() => StreamCopyHelper.CopyBounded(stream, null!, 10));
        Assert.Throws<ArgumentOutOfRangeException>(() => StreamCopyHelper.CopyBounded(stream, stream, -1));
    }

    private sealed class ChunkedReadStream : Stream
    {
        private readonly byte[] data;
        private readonly int maxChunkSize;
        private int position;

        public ChunkedReadStream(byte[] data, int maxChunkSize)
        {
            this.data = data;
            this.maxChunkSize = maxChunkSize;
        }

        public override bool CanRead => true;

        public override bool CanSeek => false;

        public override bool CanWrite => false;

        public override long Length => throw new NotSupportedException();

        public override long Position
        {
            get => throw new NotSupportedException();
            set => throw new NotSupportedException();
        }

        public override void Flush()
        {
        }

        public override int Read(byte[] buffer, int offset, int count)
        {
            return this.Read(buffer.AsSpan(offset, count));
        }

        public override int Read(Span<byte> buffer)
        {
            int remaining = this.data.Length - this.position;
            if (remaining <= 0)
            {
                return 0;
            }

            int toCopy = Math.Min(Math.Min(buffer.Length, this.maxChunkSize), remaining);
            this.data.AsSpan(this.position, toCopy).CopyTo(buffer);
            this.position += toCopy;
            return toCopy;
        }

        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();

        public override void SetLength(long value) => throw new NotSupportedException();

        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
    }
}
