using System;
using System.Text.Json;
using Xunit;

namespace TrayKit.Core.Tests;

public sealed class PageAppPdfRenderRequestTests
{
    [Fact]
    public void Constants_match_cross_platform_contract()
    {
        Assert.Equal(5, PageAppPdfRenderRequest.DefaultMaxPages);
        Assert.Equal(1, PageAppPdfRenderRequest.MinMaxPages);
        Assert.Equal(10, PageAppPdfRenderRequest.MaxMaxPages);
        Assert.Equal(1000, PageAppPdfRenderRequest.DefaultMaxWidth);
        Assert.Equal(200, PageAppPdfRenderRequest.MinMaxWidth);
        Assert.Equal(2000, PageAppPdfRenderRequest.MaxMaxWidth);
        Assert.Equal(25_000_000, PageAppPdfRenderRequest.MaxPdfBytes);
        Assert.Equal(2.0, PageAppPdfRenderRequest.MaxScale);
    }

    [Fact]
    public void TryParse_accepts_minimal_request_with_defaults()
    {
        using JsonDocument doc = JsonDocument.Parse("""{"path":"C:\\Example\\report.pdf"}""");

        bool ok = PageAppPdfRenderRequest.TryParse(doc.RootElement, out PageAppPdfRenderRequest? parsed, out string? error);

        Assert.True(ok);
        Assert.Null(error);
        Assert.NotNull(parsed);
        Assert.Equal(@"C:\Example\report.pdf", parsed.Path);
        Assert.Equal(PageAppPdfRenderRequest.DefaultMaxPages, parsed.MaxPages);
        Assert.Equal(PageAppPdfRenderRequest.DefaultMaxWidth, parsed.MaxWidth);
    }

    [Theory]
    [InlineData(1, 200)]
    [InlineData(10, 2000)]
    [InlineData(3, 800)]
    public void TryParse_accepts_explicit_bounds(int maxPages, int maxWidth)
    {
        string json = $$"""{"path":"D:/Docs/sample.pdf","max_pages":{{maxPages}},"max_width":{{maxWidth}}}""";
        using JsonDocument doc = JsonDocument.Parse(json);

        bool ok = PageAppPdfRenderRequest.TryParse(doc.RootElement, out PageAppPdfRenderRequest? parsed, out string? error);

        Assert.True(ok);
        Assert.Null(error);
        Assert.NotNull(parsed);
        Assert.Equal("D:/Docs/sample.pdf", parsed.Path);
        Assert.Equal(maxPages, parsed.MaxPages);
        Assert.Equal(maxWidth, parsed.MaxWidth);
    }

    [Theory]
    [InlineData("[]")]
    [InlineData("\"C:\\\\a.pdf\"")]
    [InlineData("123")]
    [InlineData("null")]
    [InlineData("true")]
    public void TryParse_rejects_non_object_request(string rawJson)
    {
        using JsonDocument doc = JsonDocument.Parse(rawJson);

        bool ok = PageAppPdfRenderRequest.TryParse(doc.RootElement, out PageAppPdfRenderRequest? parsed, out string? error);

        Assert.False(ok);
        Assert.Null(parsed);
        Assert.False(string.IsNullOrWhiteSpace(error));
    }

    [Theory]
    [InlineData("""{"path":"C:\\a.pdf","extra":1}""")]
    [InlineData("""{"path":"C:\\a.pdf","max_pages":2,"unknown":"x"}""")]
    public void TryParse_rejects_unknown_keys(string rawJson)
    {
        using JsonDocument doc = JsonDocument.Parse(rawJson);

        bool ok = PageAppPdfRenderRequest.TryParse(doc.RootElement, out PageAppPdfRenderRequest? parsed, out string? error);

        Assert.False(ok);
        Assert.Null(parsed);
        Assert.Contains("unknown", error, StringComparison.OrdinalIgnoreCase);
    }

    [Theory]
    [InlineData("""{}""")]
    [InlineData("""{"path":null}""")]
    [InlineData("""{"path":123}""")]
    [InlineData("""{"path":""}""")]
    [InlineData("""{"path":"   "}""")]
    [InlineData("""{"path":"relative\\doc.pdf"}""")]
    [InlineData("""{"path":"C:\\Docs\\..\\secret.pdf"}""")]
    [InlineData("""{"path":"\\\\server\\share\\doc.pdf"}""")]
    [InlineData("""{"path":"\\\\?\\C:\\doc.pdf"}""")]
    [InlineData("""{"path":"\\\\.\\C:\\doc.pdf"}""")]
    [InlineData("""{"path":"//server/share/doc.pdf"}""")]
    [InlineData("""{"path":"C:\\Docs\\bad\u0007.pdf"}""")]
    [InlineData("""{"path":"C:\\Docs\\bad\u007F.pdf"}""")]
    [InlineData("""{"path":"C:\\Docs\\bad\u0085.pdf"}""")]
    [InlineData("""{"path":"C:\\Docs\\bad\u202E.pdf"}""")]
    public void TryParse_rejects_invalid_path(string rawJson)
    {
        using JsonDocument doc = JsonDocument.Parse(rawJson);

        bool ok = PageAppPdfRenderRequest.TryParse(doc.RootElement, out PageAppPdfRenderRequest? parsed, out string? error);

        Assert.False(ok);
        Assert.Null(parsed);
        Assert.False(string.IsNullOrWhiteSpace(error));
    }

    [Theory]
    [InlineData("""{"path":"C:\\a.pdf","max_pages":0}""")]
    [InlineData("""{"path":"C:\\a.pdf","max_pages":-1}""")]
    [InlineData("""{"path":"C:\\a.pdf","max_pages":11}""")]
    [InlineData("""{"path":"C:\\a.pdf","max_pages":1.5}""")]
    [InlineData("""{"path":"C:\\a.pdf","max_pages":5.0}""")]
    [InlineData("""{"path":"C:\\a.pdf","max_pages":"5"}""")]
    [InlineData("""{"path":"C:\\a.pdf","max_pages":true}""")]
    [InlineData("""{"path":"C:\\a.pdf","max_pages":null}""")]
    public void TryParse_rejects_invalid_max_pages(string rawJson)
    {
        using JsonDocument doc = JsonDocument.Parse(rawJson);

        bool ok = PageAppPdfRenderRequest.TryParse(doc.RootElement, out PageAppPdfRenderRequest? parsed, out string? error);

        Assert.False(ok);
        Assert.Null(parsed);
        Assert.Contains("max_pages", error, StringComparison.Ordinal);
    }

    [Theory]
    [InlineData("""{"path":"C:\\a.pdf","max_width":199}""")]
    [InlineData("""{"path":"C:\\a.pdf","max_width":0}""")]
    [InlineData("""{"path":"C:\\a.pdf","max_width":2001}""")]
    [InlineData("""{"path":"C:\\a.pdf","max_width":800.5}""")]
    [InlineData("""{"path":"C:\\a.pdf","max_width":800.0}""")]
    [InlineData("""{"path":"C:\\a.pdf","max_width":"800"}""")]
    [InlineData("""{"path":"C:\\a.pdf","max_width":false}""")]
    [InlineData("""{"path":"C:\\a.pdf","max_width":null}""")]
    public void TryParse_rejects_invalid_max_width(string rawJson)
    {
        using JsonDocument doc = JsonDocument.Parse(rawJson);

        bool ok = PageAppPdfRenderRequest.TryParse(doc.RootElement, out PageAppPdfRenderRequest? parsed, out string? error);

        Assert.False(ok);
        Assert.Null(parsed);
        Assert.Contains("max_width", error, StringComparison.Ordinal);
    }

    [Theory]
    [InlineData(612.0, 792.0, 1000, 1000, 1294)]
    [InlineData(200.0, 300.0, 1000, 400, 600)]
    [InlineData(2000.0, 1000.0, 500, 500, 250)]
    [InlineData(100.0, 0.2, 200, 200, 1)]
    [InlineData(500.0, 500.5, 500, 500, 501)]
    [InlineData(10.0, 50000.0, 1000, 1, 4096)]
    public void ComputePixelSize_scales_and_clamps_correctly(
        double pageWidth,
        double pageHeight,
        int maxWidth,
        int expectedWidth,
        int expectedHeight)
    {
        (int width, int height) = PageAppPdfRenderRequest.ComputePixelSize(pageWidth, pageHeight, maxWidth);

        Assert.Equal(expectedWidth, width);
        Assert.Equal(expectedHeight, height);
    }

    [Theory]
    [InlineData(0.0, 100.0, 1000)]
    [InlineData(-10.0, 100.0, 1000)]
    [InlineData(100.0, 0.0, 1000)]
    [InlineData(double.NaN, 100.0, 1000)]
    [InlineData(double.PositiveInfinity, 100.0, 1000)]
    [InlineData(100.0, 100.0, 0)]
    public void ComputePixelSize_rejects_non_positive_or_non_finite_dimensions(
        double pageWidth,
        double pageHeight,
        int maxWidth)
    {
        Assert.Throws<ArgumentOutOfRangeException>(
            () => PageAppPdfRenderRequest.ComputePixelSize(pageWidth, pageHeight, maxWidth));
    }
}
