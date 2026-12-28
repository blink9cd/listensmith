using System;
using System.IO;
using System.Text;
using Xunit;

namespace TrayKit.Core.Tests;

public sealed class ClosedRecordTests
{
    private const long SignInTime = 134110080000000005;
    private const string SignInText = "134110080000000005";

    [Fact]
    public void File_name_is_the_one_the_installer_deletes()
    {
        Assert.Equal("closed-until-sign-in.txt", ClosedRecord.FileName);
    }

    [Fact]
    public void Format_is_plain_digits_without_a_newline()
    {
        Assert.Equal(SignInText, ClosedRecord.Format(SignInTime));
    }

    [Theory]
    [InlineData(5)]
    [InlineData(SignInTime)]
    [InlineData(long.MaxValue)]
    public void KeepsClosed_accepts_a_record_of_the_same_sign_in(long signInTime)
    {
        Assert.True(KeepsClosed(ClosedRecord.Format(signInTime), signInTime));
    }

    [Theory]
    [InlineData(SignInTime + 1)]
    [InlineData(SignInTime - 1)]
    [InlineData(1L)]
    [InlineData(null)]
    public void KeepsClosed_rejects_another_or_unknown_sign_in(long? signInTime)
    {
        Assert.False(KeepsClosed(SignInText, signInTime));
    }

    [Theory]
    [InlineData(0)]
    [InlineData(-5)]
    public void KeepsClosed_rejects_a_time_that_is_not_positive_even_when_recorded(long signInTime)
    {
        Assert.False(KeepsClosed(ClosedRecord.Format(signInTime), signInTime));
    }

    [Theory]
    [InlineData("")]
    [InlineData("+5")]
    [InlineData("-5")]
    [InlineData(" 5")]
    [InlineData("5 ")]
    [InlineData("5\n")]
    [InlineData("5x")]
    [InlineData("x")]
    [InlineData("05")]
    [InlineData("\uFEFF5")]
    [InlineData("\u0665")]
    [InlineData("55555555555555555555")]
    [InlineData("000000000000000000000000000000005")]
    public void KeepsClosed_rejects_a_malformed_record(string text)
    {
        Assert.False(KeepsClosed(text, 5));
    }

    [Theory]
    [InlineData("5", 0)]
    [InlineData("5", -1)]
    [InlineData("5", 2)]
    [InlineData("5", long.MaxValue)]
    [InlineData("", 1)]
    [InlineData("55", 1)]
    [InlineData("5x", 1)]
    public void KeepsClosed_rejects_a_length_that_does_not_match_the_content(string text, long length)
    {
        using MemoryStream stream = new MemoryStream(Encoding.UTF8.GetBytes(text));

        Assert.False(ClosedRecord.KeepsClosed(stream, length, 5));
    }

    [Fact]
    public void KeepsClosed_reads_a_stream_that_returns_one_byte_at_a_time()
    {
        using TestStream stream = new TestStream(Encoding.ASCII.GetBytes(SignInText));

        Assert.True(ClosedRecord.KeepsClosed(stream, SignInText.Length, SignInTime));
    }

    [Fact]
    public void KeepsClosed_rejects_a_stream_that_fails()
    {
        using TestStream stream = new TestStream(null);

        Assert.False(ClosedRecord.KeepsClosed(stream, SignInText.Length, SignInTime));
    }

    [Fact]
    public void KeepsClosed_refuses_a_null_stream()
    {
        Assert.Throws<ArgumentNullException>(() => ClosedRecord.KeepsClosed(null!, 1, 5));
    }

    private static bool KeepsClosed(string text, long? signInTime)
    {
        byte[] bytes = Encoding.UTF8.GetBytes(text);
        using MemoryStream stream = new MemoryStream(bytes);
        return ClosedRecord.KeepsClosed(stream, bytes.Length, signInTime);
    }

    /// <summary>
    /// Returns its content one byte per read, or fails every read when it has none.
    /// </summary>
    private sealed class TestStream(byte[]? content) : Stream
    {
        private int next;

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
            if (content is null)
            {
                throw new IOException("Simulated read failure.");
            }

            if (count == 0 || next == content.Length)
            {
                return 0;
            }

            buffer[offset] = content[next++];
            return 1;
        }

        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();

        public override void SetLength(long value) => throw new NotSupportedException();

        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
    }
}
