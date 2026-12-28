using Xunit;

namespace TrayKit.Core.Tests;

public sealed class DisplayTextSanitizerTests
{
    [Fact]
    public void Sanitize_strips_control_del_c1_and_bidi_characters()
    {
        string input = "Hello\u0000\u0007\u007f\u0085\u202e\u2066World\u200f!";

        Assert.Equal("HelloWorld!", DisplayTextSanitizer.Sanitize(input, 100));
    }

    [Fact]
    public void Sanitize_normalizes_whitespace_controls_and_truncates_long_text()
    {
        Assert.Equal("line one line two", DisplayTextSanitizer.Sanitize("line one\r\nline\ttwo", 100));
        Assert.Equal("abcde...", DisplayTextSanitizer.Sanitize("abcdefghijk", 8));
        Assert.Equal("abc", DisplayTextSanitizer.Sanitize("abcdef", 3));
        Assert.Equal(string.Empty, DisplayTextSanitizer.Sanitize(string.Empty, 10));
    }
}
