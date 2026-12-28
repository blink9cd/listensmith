using System;
using System.Diagnostics.CodeAnalysis;
using System.Globalization;
using System.IO;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

namespace WindowsAdapter.Core;

/// <summary>
/// Sends JSON payloads to Listensmith store or relay HTTP endpoints.
/// </summary>
internal interface IHubPoster
{
    /// <summary>
    /// Posts a UTF-8 JSON payload to <paramref name="endpoint"/> with a per-call timeout.
    /// </summary>
    /// <param name="endpoint">Target HTTP or HTTPS endpoint URI.</param>
    /// <param name="utf8Json">UTF-8 encoded JSON request body.</param>
    /// <param name="timeout">Maximum duration allowed for this single request.</param>
    /// <param name="cancellationToken">Cancellation token controlled by the caller.</param>
    /// <returns>The structured result of the HTTP POST attempt.</returns>
    Task<HttpPostResult> PostJsonAsync(
        Uri endpoint,
        byte[] utf8Json,
        TimeSpan timeout,
        CancellationToken cancellationToken);
}

/// <summary>
/// Outcome of an HTTP JSON POST attempt to a Listensmith hub endpoint.
/// </summary>
/// <param name="StatusCode">HTTP status code returned by the server, or <see langword="null"/> on local or transport failure.</param>
/// <param name="BodyExcerpt">Truncated response body text, or <see langword="null"/> when empty or unavailable.</param>
/// <param name="Error">Human-readable error description, or <see langword="null"/> on HTTP 2xx success.</param>
internal sealed record HttpPostResult(int? StatusCode, string? BodyExcerpt, string? Error);

/// <summary>
/// Authenticated HTTP JSON client that enforces loopback targets by default, disables redirects,
/// sends buffered explicit-length payloads, and applies per-request timeouts.
/// </summary>
internal sealed class LoopbackHttpClient : IHubPoster, IDisposable
{
    private const int TokenHexLength = 64;
    private const int MaxTokenFileBytes = 4 * 1024;
    private const int MaxBodyExcerptLength = 512;

    private readonly string tokenPath;
    private readonly bool allowNonLoopback;
    private readonly string? homeDir;
    private readonly HttpClient client;

    /// <summary>
    /// Initializes a new instance of the <see cref="LoopbackHttpClient"/> class using a non-redirecting sockets handler.
    /// </summary>
    /// <param name="tokenPath">Filesystem path to the 64-character lowercase hex bearer token file.</param>
    /// <param name="allowNonLoopback">Whether non-loopback target hosts are permitted.</param>
    /// <param name="homeDir">Optional home directory boundary below which ancestors are checked for links.</param>
    public LoopbackHttpClient(string tokenPath, bool allowNonLoopback = false, string? homeDir = null)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(tokenPath);

        this.tokenPath = tokenPath;
        this.allowNonLoopback = allowNonLoopback;
        this.homeDir = homeDir;
        client = CreateDefaultClient(allowNonLoopback);
    }

    /// <summary>
    /// Initializes a new instance of the <see cref="LoopbackHttpClient"/> class with a caller-supplied message handler.
    /// </summary>
    /// <param name="tokenPath">Filesystem path to the 64-character lowercase hex bearer token file.</param>
    /// <param name="allowNonLoopback">Whether non-loopback target hosts are permitted.</param>
    /// <param name="handler">HTTP message handler used to dispatch requests.</param>
    /// <param name="disposeHandler">Whether disposing this client also disposes <paramref name="handler"/>.</param>
    /// <param name="homeDir">Optional home directory boundary below which ancestors are checked for links.</param>
    internal LoopbackHttpClient(
        string tokenPath,
        bool allowNonLoopback,
        HttpMessageHandler handler,
        bool disposeHandler = false,
        string? homeDir = null)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(tokenPath);
        ArgumentNullException.ThrowIfNull(handler);

        this.tokenPath = tokenPath;
        this.allowNonLoopback = allowNonLoopback;
        this.homeDir = homeDir;
        client = new HttpClient(handler, disposeHandler)
        {
            Timeout = Timeout.InfiniteTimeSpan,
        };
    }

    /// <inheritdoc/>
    public async Task<HttpPostResult> PostJsonAsync(
        Uri endpoint,
        byte[] utf8Json,
        TimeSpan timeout,
        CancellationToken cancellationToken)
    {
        ArgumentNullException.ThrowIfNull(endpoint);
        ArgumentNullException.ThrowIfNull(utf8Json);

        string? targetError = ValidateEndpoint(endpoint, allowNonLoopback);
        if (targetError is not null)
        {
            return new HttpPostResult(null, null, targetError);
        }

        if (!TryReadValidToken(tokenPath, homeDir, out string? token, out string? tokenError))
        {
            return new HttpPostResult(null, null, tokenError);
        }

        return await SendRequestAsync(endpoint, utf8Json, token!, timeout, cancellationToken)
            .ConfigureAwait(false);
    }

    /// <inheritdoc/>
    public void Dispose()
    {
        client.Dispose();
    }

    /// <summary>
    /// Creates the default <see cref="SocketsHttpHandler"/> with redirects disabled and proxy bypassed for loopback-only targets.
    /// </summary>
    /// <param name="allowNonLoopback">Whether non-loopback targets (and proxy usage) are permitted.</param>
    /// <returns>A configured <see cref="SocketsHttpHandler"/>.</returns>
    internal static SocketsHttpHandler CreateDefaultHandler(bool allowNonLoopback)
    {
        return new SocketsHttpHandler
        {
            AllowAutoRedirect = false,
            UseProxy = allowNonLoopback,
        };
    }

    [SuppressMessage(
        "Reliability",
        "CA2000:Dispose objects before losing scope",
        Justification = "Ownership of SocketsHttpHandler transfers to HttpClient via disposeHandler: true.")]
    private static HttpClient CreateDefaultClient(bool allowNonLoopback)
    {
        return new HttpClient(
            CreateDefaultHandler(allowNonLoopback),
            disposeHandler: true)
        {
            Timeout = Timeout.InfiniteTimeSpan,
        };
    }

    private static string? ValidateEndpoint(Uri endpoint, bool allowNonLoopback)
    {
        bool isHttp = string.Equals(endpoint.Scheme, Uri.UriSchemeHttp, StringComparison.OrdinalIgnoreCase)
            || string.Equals(endpoint.Scheme, Uri.UriSchemeHttps, StringComparison.OrdinalIgnoreCase);
        if (!isHttp)
        {
            return $"unsupported endpoint scheme: {endpoint.Scheme}";
        }

        if (allowNonLoopback)
        {
            return null;
        }

        string host = endpoint.DnsSafeHost;
        bool isLoopback = string.Equals(host, "127.0.0.1", StringComparison.Ordinal)
            || string.Equals(host, "localhost", StringComparison.OrdinalIgnoreCase)
            || string.Equals(host, "::1", StringComparison.Ordinal);

        return isLoopback ? null : $"non-loopback endpoint refused: {host}";
    }

    private static bool TryReadValidToken(string path, string? homeDir, out string? token, out string? error)
    {
        string raw;
        try
        {
            AdapterConfigLoader.ThrowIfLinkedPath(path, "Token", homeDir);
            string fullPath = Path.GetFullPath(path);

            using FileStream stream = File.OpenRead(fullPath);
            byte[] buffer = new byte[MaxTokenFileBytes + 1];
            int totalRead = 0;
            while (totalRead < buffer.Length)
            {
                int read = stream.Read(buffer, totalRead, buffer.Length - totalRead);
                if (read == 0)
                {
                    break;
                }

                totalRead += read;
            }

            if (totalRead > MaxTokenFileBytes)
            {
                token = null;
                error = $"token file exceeds the {MaxTokenFileBytes}-byte limit";
                return false;
            }

            raw = Encoding.UTF8.GetString(buffer, 0, totalRead).Trim();
        }
        catch (InvalidDataException ex)
        {
            token = null;
            error = ex.Message;
            return false;
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            token = null;
            error = $"failed to read token: {ex.Message}";
            return false;
        }

        if (!IsValidLowercaseHexToken(raw))
        {
            token = null;
            error = "token file must contain a 64-character lowercase hex token";
            return false;
        }

        token = raw;
        error = null;
        return true;
    }

    private static bool IsValidLowercaseHexToken(string value)
    {
        if (value.Length != TokenHexLength)
        {
            return false;
        }

        foreach (char ch in value)
        {
            bool isHexDigit = (ch >= '0' && ch <= '9') || (ch >= 'a' && ch <= 'f');
            if (!isHexDigit)
            {
                return false;
            }
        }

        return true;
    }

    private static async Task<string?> ReadBodyExcerptAsync(
        HttpContent content,
        CancellationToken cancellationToken)
    {
        using Stream stream = await content.ReadAsStreamAsync(cancellationToken).ConfigureAwait(false);
        using StreamReader reader = new(stream, Encoding.UTF8, detectEncodingFromByteOrderMarks: true);
        char[] buffer = new char[MaxBodyExcerptLength];
        int totalRead = 0;
        while (totalRead < buffer.Length)
        {
            int read = await reader
                .ReadAsync(buffer.AsMemory(totalRead, buffer.Length - totalRead), cancellationToken)
                .ConfigureAwait(false);
            if (read == 0)
            {
                break;
            }

            totalRead += read;
        }

        return totalRead == 0 ? null : new string(buffer, 0, totalRead);
    }

    private async Task<HttpPostResult> SendRequestAsync(
        Uri endpoint,
        byte[] utf8Json,
        string token,
        TimeSpan timeout,
        CancellationToken cancellationToken)
    {
        using HttpRequestMessage request = new(HttpMethod.Post, endpoint);
        request.Headers.Authorization = new AuthenticationHeaderValue("Token", token);

        // Use buffered ByteArrayContent with explicit Content-Length so requests are never chunked.
        ByteArrayContent content = new(utf8Json);
        content.Headers.ContentType = new MediaTypeHeaderValue("application/json");
        content.Headers.ContentLength = utf8Json.Length;
        request.Content = content;

        using CancellationTokenSource linkedCts = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        linkedCts.CancelAfter(timeout);

        try
        {
            using HttpResponseMessage response = await client
                .SendAsync(request, HttpCompletionOption.ResponseHeadersRead, linkedCts.Token)
                .ConfigureAwait(false);

            int statusCode = (int)response.StatusCode;
            string? excerpt = await ReadBodyExcerptAsync(response.Content, linkedCts.Token)
                .ConfigureAwait(false);

            if (statusCode is >= 300 and < 400)
            {
                return new HttpPostResult(statusCode, excerpt, "redirect refused");
            }

            if (response.IsSuccessStatusCode)
            {
                return new HttpPostResult(statusCode, excerpt, null);
            }

            return new HttpPostResult(
                statusCode,
                excerpt,
                string.Create(CultureInfo.InvariantCulture, $"HTTP {statusCode}"));
        }
        catch (OperationCanceledException) when (!cancellationToken.IsCancellationRequested)
        {
            return new HttpPostResult(
                null,
                null,
                string.Create(CultureInfo.InvariantCulture, $"request timed out after {timeout.TotalSeconds:F1}s"));
        }
        catch (HttpRequestException ex)
        {
            return new HttpPostResult(null, null, ex.Message);
        }
    }
}
