using System;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using Xunit;

namespace WindowsAdapter.Core.Tests;

public sealed class LoopbackHttpClientTests : IDisposable
{
    private static readonly byte[] SampleBody = Encoding.UTF8.GetBytes("{\"ok\":true}");
    private static readonly string ValidToken = string.Concat(Enumerable.Repeat("0123456789abcdef", 4));

    private readonly string tempDir;
    private readonly string tokenPath;

    public LoopbackHttpClientTests()
    {
        tempDir = Path.Combine(Path.GetTempPath(), $"listensmith-http-tests-{Guid.NewGuid():N}");
        Directory.CreateDirectory(tempDir);
        tokenPath = Path.Combine(tempDir, "token");
        File.WriteAllText(tokenPath, ValidToken + "\n");
    }

    public void Dispose()
    {
        if (Directory.Exists(tempDir))
        {
            Directory.Delete(tempDir, recursive: true);
        }
    }

    [Fact]
    public void Constructors_RejectInvalidArguments()
    {
        using StubHttpMessageHandler handler = new((_, _) => Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK)));

        Assert.ThrowsAny<ArgumentException>(() => new LoopbackHttpClient("  "));
        Assert.ThrowsAny<ArgumentException>(() => new LoopbackHttpClient(string.Empty, false, handler));
        Assert.Throws<ArgumentNullException>(() => new LoopbackHttpClient(tokenPath, false, (HttpMessageHandler)null!));
    }

    [Fact]
    public async Task PostJsonAsync_RejectsNullArguments()
    {
        using StubHttpMessageHandler handler = new((_, _) => Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK)));
        using LoopbackHttpClient client = new(tokenPath, false, handler);

        await Assert.ThrowsAsync<ArgumentNullException>(() =>
            client.PostJsonAsync(null!, SampleBody, TimeSpan.FromSeconds(1), CancellationToken.None));
        await Assert.ThrowsAsync<ArgumentNullException>(() =>
            client.PostJsonAsync(new Uri("http://127.0.0.1:47831/v1"), null!, TimeSpan.FromSeconds(1), CancellationToken.None));
    }

    [Theory]
    [InlineData("http://127.0.0.1:47831/v1/scrobbles")]
    [InlineData("http://localhost:47831/v1/scrobbles")]
    [InlineData("http://LOCALHOST:47831/v1/scrobbles")]
    [InlineData("http://[::1]:47831/v1/scrobbles")]
    [InlineData("https://127.0.0.1:47831/v1/scrobbles")]
    public async Task PostJsonAsync_AllowsLoopbackHostsAndSendsExpectedHeadersAndBufferedBody(string endpoint)
    {
        HttpRequestMessage? captured = null;
        long? capturedContentLength = null;
        string? capturedContentType = null;
        byte[]? capturedBody = null;

        using StubHttpMessageHandler handler = new(async (request, ct) =>
        {
            captured = request;
            capturedContentLength = request.Content?.Headers.ContentLength;
            capturedContentType = request.Content?.Headers.ContentType?.MediaType;
            capturedBody = request.Content is null
                ? null
                : await request.Content.ReadAsByteArrayAsync(ct).ConfigureAwait(false);
            return new HttpResponseMessage(HttpStatusCode.OK)
            {
                Content = new StringContent("accepted", Encoding.UTF8, "text/plain"),
            };
        });
        using LoopbackHttpClient client = new(tokenPath, allowNonLoopback: false, handler);

        HttpPostResult result = await client.PostJsonAsync(
            new Uri(endpoint),
            SampleBody,
            TimeSpan.FromSeconds(5),
            CancellationToken.None);

        Assert.Equal(200, result.StatusCode);
        Assert.Equal("accepted", result.BodyExcerpt);
        Assert.Null(result.Error);
        Assert.NotNull(captured);
        Assert.Equal(HttpMethod.Post, captured.Method);
        Assert.Equal("Token", captured.Headers.Authorization?.Scheme);
        Assert.Equal(ValidToken, captured.Headers.Authorization?.Parameter);
        Assert.Equal("application/json", capturedContentType);
        Assert.Equal(SampleBody.Length, capturedContentLength);
        Assert.False(captured.Headers.TransferEncodingChunked == true);
        Assert.Equal(SampleBody, capturedBody);
    }

    [Theory]
    [InlineData("http://192.0.2.10:47831/v1/scrobbles")]
    [InlineData("https://example.com/v1/scrobbles")]
    public async Task PostJsonAsync_RefusesNonLoopbackHostByDefault(string endpoint)
    {
        bool called = false;
        using StubHttpMessageHandler handler = new((_, _) =>
        {
            called = true;
            return Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK));
        });
        using LoopbackHttpClient client = new(tokenPath, allowNonLoopback: false, handler);

        HttpPostResult result = await client.PostJsonAsync(
            new Uri(endpoint),
            SampleBody,
            TimeSpan.FromSeconds(5),
            CancellationToken.None);

        Assert.False(called);
        Assert.Null(result.StatusCode);
        Assert.Null(result.BodyExcerpt);
        Assert.NotNull(result.Error);
        Assert.Contains("loopback", result.Error, StringComparison.OrdinalIgnoreCase);
    }

    [Fact]
    public async Task PostJsonAsync_ProductionConstructorEnforcesLoopbackAndDisposesCleanly()
    {
        using LoopbackHttpClient client = new(tokenPath, allowNonLoopback: false);

        HttpPostResult result = await client.PostJsonAsync(
            new Uri("http://192.0.2.20:47831/v1/scrobbles"),
            SampleBody,
            TimeSpan.FromSeconds(5),
            CancellationToken.None);

        Assert.Null(result.StatusCode);
        Assert.NotNull(result.Error);
    }

    [Fact]
    public void CreateDefaultHandler_DisablesProxyForLoopbackOnly()
    {
        using SocketsHttpHandler loopbackHandler = LoopbackHttpClient.CreateDefaultHandler(allowNonLoopback: false);
        using SocketsHttpHandler nonLoopbackHandler = LoopbackHttpClient.CreateDefaultHandler(allowNonLoopback: true);

        Assert.False(loopbackHandler.AllowAutoRedirect);
        Assert.False(loopbackHandler.UseProxy);
        Assert.False(nonLoopbackHandler.AllowAutoRedirect);
        Assert.True(nonLoopbackHandler.UseProxy);
    }

    [Fact]
    public async Task PostJsonAsync_RefusesSymlinkAndOversizedTokenFiles()
    {
        using StubHttpMessageHandler handler = new((_, _) =>
            Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK)));

        string oversizedTokenPath = Path.Combine(tempDir, "oversized-token");
        await File.WriteAllTextAsync(oversizedTokenPath, new string('a', 5000), CancellationToken.None);
        using LoopbackHttpClient oversizedClient = new(oversizedTokenPath, allowNonLoopback: false, handler);
        HttpPostResult oversizedResult = await oversizedClient.PostJsonAsync(
            new Uri("http://127.0.0.1:47831/v1/scrobbles"),
            SampleBody,
            TimeSpan.FromSeconds(5),
            CancellationToken.None);
        Assert.Null(oversizedResult.StatusCode);
        Assert.NotNull(oversizedResult.Error);
        Assert.Contains("limit", oversizedResult.Error, StringComparison.OrdinalIgnoreCase);

        string linkTokenPath = Path.Combine(tempDir, "link-token");
        File.CreateSymbolicLink(linkTokenPath, tokenPath);
        using LoopbackHttpClient linkClient = new(linkTokenPath, allowNonLoopback: false, handler);
        HttpPostResult linkResult = await linkClient.PostJsonAsync(
            new Uri("http://127.0.0.1:47831/v1/scrobbles"),
            SampleBody,
            TimeSpan.FromSeconds(5),
            CancellationToken.None);
        Assert.Null(linkResult.StatusCode);
        Assert.NotNull(linkResult.Error);
        Assert.Contains("reparse", linkResult.Error, StringComparison.OrdinalIgnoreCase);

        string realDir = Path.Combine(tempDir, "real-token-dir");
        Directory.CreateDirectory(realDir);
        await File.WriteAllTextAsync(Path.Combine(realDir, "token"), ValidToken + "\n", CancellationToken.None);
        string linkDir = Path.Combine(tempDir, "link-token-dir");
        Directory.CreateSymbolicLink(linkDir, realDir);
        using LoopbackHttpClient parentLinkClient = new(Path.Combine(linkDir, "token"), allowNonLoopback: false, handler);
        HttpPostResult parentLinkResult = await parentLinkClient.PostJsonAsync(
            new Uri("http://127.0.0.1:47831/v1/scrobbles"),
            SampleBody,
            TimeSpan.FromSeconds(5),
            CancellationToken.None);
        Assert.Null(parentLinkResult.StatusCode);
        Assert.NotNull(parentLinkResult.Error);
        Assert.Contains("parent", parentLinkResult.Error, StringComparison.OrdinalIgnoreCase);

        string nestedRealDir = Path.Combine(realDir, "sub");
        Directory.CreateDirectory(nestedRealDir);
        await File.WriteAllTextAsync(Path.Combine(nestedRealDir, "token"), ValidToken + "\n", CancellationToken.None);
        using LoopbackHttpClient ancestorLinkClient = new(Path.Combine(linkDir, "sub", "token"), allowNonLoopback: false, handler);
        HttpPostResult ancestorLinkResult = await ancestorLinkClient.PostJsonAsync(
            new Uri("http://127.0.0.1:47831/v1/scrobbles"),
            SampleBody,
            TimeSpan.FromSeconds(5),
            CancellationToken.None);
        Assert.Null(ancestorLinkResult.StatusCode);
        Assert.NotNull(ancestorLinkResult.Error);
        Assert.Contains("parent", ancestorLinkResult.Error, StringComparison.OrdinalIgnoreCase);

        // Symlinked homeDir itself is allowed when the token lies beneath it.
        using LoopbackHttpClient linkHomeClient = new(
            Path.Combine(linkDir, "sub", "token"),
            allowNonLoopback: false,
            handler,
            homeDir: linkDir);
        HttpPostResult linkHomeResult = await linkHomeClient.PostJsonAsync(
            new Uri("http://127.0.0.1:47831/v1/scrobbles"),
            SampleBody,
            TimeSpan.FromSeconds(5),
            CancellationToken.None);
        Assert.Equal(200, linkHomeResult.StatusCode);
        Assert.Null(linkHomeResult.Error);
    }

    [Fact]
    public async Task PostJsonAsync_AllowsNonLoopbackWhenOptedIn()
    {
        using StubHttpMessageHandler handler = new((_, _) =>
            Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK)));
        using LoopbackHttpClient client = new(tokenPath, allowNonLoopback: true, handler);

        HttpPostResult result = await client.PostJsonAsync(
            new Uri("http://192.0.2.10:47831/v1/scrobbles"),
            SampleBody,
            TimeSpan.FromSeconds(5),
            CancellationToken.None);

        Assert.Equal(200, result.StatusCode);
        Assert.Null(result.BodyExcerpt);
        Assert.Null(result.Error);
    }

    [Fact]
    public async Task PostJsonAsync_RefusesNonHttpScheme()
    {
        using StubHttpMessageHandler handler = new((_, _) =>
            Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK)));
        using LoopbackHttpClient client = new(tokenPath, allowNonLoopback: true, handler);

        HttpPostResult result = await client.PostJsonAsync(
            new Uri("ftp://127.0.0.1/v1/scrobbles"),
            SampleBody,
            TimeSpan.FromSeconds(5),
            CancellationToken.None);

        Assert.Null(result.StatusCode);
        Assert.NotNull(result.Error);
        Assert.Contains("scheme", result.Error, StringComparison.OrdinalIgnoreCase);
    }

    [Fact]
    public async Task PostJsonAsync_ReturnsErrorWithoutThrowingWhenTokenFileMissing()
    {
        string missingPath = Path.Combine(tempDir, "does-not-exist");
        using StubHttpMessageHandler handler = new((_, _) =>
            Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK)));
        using LoopbackHttpClient client = new(missingPath, allowNonLoopback: false, handler);

        HttpPostResult result = await client.PostJsonAsync(
            new Uri("http://127.0.0.1:47831/v1/scrobbles"),
            SampleBody,
            TimeSpan.FromSeconds(5),
            CancellationToken.None);

        Assert.Null(result.StatusCode);
        Assert.Null(result.BodyExcerpt);
        Assert.NotNull(result.Error);
    }

    [Theory]
    [InlineData("short", false)]
    [InlineData("G", true)]
    [InlineData("A", true)]
    [InlineData("/", true)]
    [InlineData(":", true)]
    public async Task PostJsonAsync_ReturnsErrorWithoutThrowingWhenTokenMalformed(string sample, bool appendToPrefix)
    {
        string badToken = appendToPrefix ? ValidToken[..63] + sample : sample;
        await File.WriteAllTextAsync(tokenPath, badToken, CancellationToken.None);
        using StubHttpMessageHandler handler = new((_, _) =>
            Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK)));
        using LoopbackHttpClient client = new(tokenPath, allowNonLoopback: false, handler);

        HttpPostResult result = await client.PostJsonAsync(
            new Uri("http://127.0.0.1:47831/v1/scrobbles"),
            SampleBody,
            TimeSpan.FromSeconds(5),
            CancellationToken.None);

        Assert.Null(result.StatusCode);
        Assert.Null(result.BodyExcerpt);
        Assert.NotNull(result.Error);
    }

    [Theory]
    [InlineData(HttpStatusCode.MovedPermanently, 301)]
    [InlineData(HttpStatusCode.Found, 302)]
    [InlineData(HttpStatusCode.TemporaryRedirect, 307)]
    public async Task PostJsonAsync_TreatsRedirectsAsError(HttpStatusCode status, int expectedCode)
    {
        using StubHttpMessageHandler handler = new((_, _) =>
            Task.FromResult(new HttpResponseMessage(status)
            {
                Headers = { Location = new Uri("http://192.0.2.99/steal") },
                Content = new StringContent("moved", Encoding.UTF8, "text/plain"),
            }));
        using LoopbackHttpClient client = new(tokenPath, allowNonLoopback: false, handler);

        HttpPostResult result = await client.PostJsonAsync(
            new Uri("http://127.0.0.1:47831/v1/scrobbles"),
            SampleBody,
            TimeSpan.FromSeconds(5),
            CancellationToken.None);

        Assert.Equal(expectedCode, result.StatusCode);
        Assert.Equal("moved", result.BodyExcerpt);
        Assert.Equal("redirect refused", result.Error);
    }

    [Fact]
    public async Task PostJsonAsync_ReturnsNonSuccessStatusAndTruncatesLongBody()
    {
        string longBody = new('x', 800);
        using StubHttpMessageHandler handler = new((_, _) =>
            Task.FromResult(new HttpResponseMessage(HttpStatusCode.BadRequest)
            {
                Content = new StringContent(longBody, Encoding.UTF8, "text/plain"),
            }));
        using LoopbackHttpClient client = new(tokenPath, allowNonLoopback: false, handler);

        HttpPostResult result = await client.PostJsonAsync(
            new Uri("http://127.0.0.1:47831/v1/scrobbles"),
            SampleBody,
            TimeSpan.FromSeconds(5),
            CancellationToken.None);

        Assert.Equal(400, result.StatusCode);
        Assert.NotNull(result.BodyExcerpt);
        Assert.Equal(512, result.BodyExcerpt.Length);
        Assert.Equal("HTTP 400", result.Error);
    }

    [Fact]
    public async Task PostJsonAsync_CatchesHttpRequestException()
    {
        using StubHttpMessageHandler handler = new((_, _) =>
            throw new HttpRequestException("connection refused"));
        using LoopbackHttpClient client = new(tokenPath, allowNonLoopback: false, handler);

        HttpPostResult result = await client.PostJsonAsync(
            new Uri("http://127.0.0.1:47831/v1/scrobbles"),
            SampleBody,
            TimeSpan.FromSeconds(5),
            CancellationToken.None);

        Assert.Null(result.StatusCode);
        Assert.Null(result.BodyExcerpt);
        Assert.Equal("connection refused", result.Error);
    }

    [Fact]
    public async Task PostJsonAsync_ReturnsTimeoutErrorWhenPerRequestTimeoutExpires()
    {
        using StubHttpMessageHandler handler = new(async (_, ct) =>
        {
            await Task.Delay(TimeSpan.FromSeconds(10), ct).ConfigureAwait(false);
            return new HttpResponseMessage(HttpStatusCode.OK);
        });
        using LoopbackHttpClient client = new(tokenPath, allowNonLoopback: false, handler);

        HttpPostResult result = await client.PostJsonAsync(
            new Uri("http://127.0.0.1:47831/v1/scrobbles"),
            SampleBody,
            TimeSpan.FromMilliseconds(50),
            CancellationToken.None);

        Assert.Null(result.StatusCode);
        Assert.Null(result.BodyExcerpt);
        Assert.NotNull(result.Error);
        Assert.Contains("timed out", result.Error, StringComparison.OrdinalIgnoreCase);
    }

    [Fact]
    public async Task PostJsonAsync_PropagatesCallerCancellation()
    {
        using CancellationTokenSource callerCts = new();
        using StubHttpMessageHandler handler = new(async (_, ct) =>
        {
            await callerCts.CancelAsync().ConfigureAwait(false);
            await Task.Delay(TimeSpan.FromSeconds(10), ct).ConfigureAwait(false);
            return new HttpResponseMessage(HttpStatusCode.OK);
        });
        using LoopbackHttpClient client = new(tokenPath, allowNonLoopback: false, handler);

        await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
            client.PostJsonAsync(
                new Uri("http://127.0.0.1:47831/v1/scrobbles"),
                SampleBody,
                TimeSpan.FromSeconds(5),
                callerCts.Token));
    }

    private sealed class StubHttpMessageHandler : HttpMessageHandler
    {
        private readonly Func<HttpRequestMessage, CancellationToken, Task<HttpResponseMessage>> responder;

        public StubHttpMessageHandler(Func<HttpRequestMessage, CancellationToken, Task<HttpResponseMessage>> responder)
        {
            this.responder = responder;
        }

        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
        {
            return responder(request, cancellationToken);
        }
    }
}
