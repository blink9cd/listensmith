using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using Xunit;

namespace WindowsAdapter.Core.Tests;

public sealed class NowPlayingSinkTests
{
    private static readonly Uri RelayEndpoint = new("http://127.0.0.1:47832/1/submit-listens");

    [Fact]
    public void ConstructorAndSubmit_ValidateArguments()
    {
        ControlledHubPoster poster = new((_, _, _, _) => Task.FromResult(new HttpPostResult(200, null, null)));

        Assert.Throws<ArgumentNullException>(() => new NowPlayingSink(null!, RelayEndpoint, _ => { }));
        Assert.Throws<ArgumentNullException>(() => new NowPlayingSink(poster, null!, _ => { }));
        Assert.Throws<ArgumentNullException>(() => new NowPlayingSink(poster, RelayEndpoint, null!));

        NowPlayingSink sink = new(poster, RelayEndpoint, _ => { });
        Assert.Throws<ArgumentNullException>(() => sink.Submit(null!, false));
    }

    [Fact]
    public async Task FlushAsync_ReturnsImmediatelyWhenIdle()
    {
        ControlledHubPoster poster = new((_, _, _, _) => Task.FromResult(new HttpPostResult(200, null, null)));
        NowPlayingSink sink = new(poster, RelayEndpoint, _ => { });

        await sink.FlushAsync(CancellationToken.None);
    }

    [Fact]
    public async Task Submit_EnforcesSingleFlightCoalescingAndTwoSecondTimeout()
    {
        TaskCompletionSource firstStarted = new(TaskCreationOptions.RunContinuationsAsynchronously);
        TaskCompletionSource releaseFirst = new(TaskCreationOptions.RunContinuationsAsynchronously);
        int inFlight = 0;
        int maxInFlight = 0;
        List<string> sentPayloads = [];
        List<TimeSpan> timeouts = [];
        ConcurrentQueue<HttpPostResult> results = new();

        ControlledHubPoster poster = new(async (endpoint, body, timeout, _) =>
        {
            Assert.Equal(RelayEndpoint, endpoint);
            int current = Interlocked.Increment(ref inFlight);
            maxInFlight = Math.Max(maxInFlight, current);
            timeouts.Add(timeout);
            string payload = Encoding.UTF8.GetString(body);
            sentPayloads.Add(payload);

            if (payload == "first")
            {
                firstStarted.TrySetResult();
                await releaseFirst.Task.ConfigureAwait(false);
            }

            Interlocked.Decrement(ref inFlight);
            return new HttpPostResult(200, payload, null);
        });

        NowPlayingSink sink = new(poster, RelayEndpoint, results.Enqueue);

        sink.Submit(Encoding.UTF8.GetBytes("first"), isStopped: false);
        await firstStarted.Task.ConfigureAwait(true);

        // While "first" is in flight, "second" is overwritten by "third".
        sink.Submit(Encoding.UTF8.GetBytes("second"), isStopped: false);
        sink.Submit(Encoding.UTF8.GetBytes("third"), isStopped: false);

        releaseFirst.SetResult();
        await sink.FlushAsync(CancellationToken.None);

        Assert.Equal(1, maxInFlight);
        Assert.Equal(["first", "third"], sentPayloads);
        Assert.All(timeouts, t => Assert.Equal(TimeSpan.FromSeconds(2.0), t));
        Assert.Equal(2, results.Count);
    }

    [Fact]
    public async Task Submit_NeverOverwritesPendingStoppedWithNonStoppedButAllowsNewerStopped()
    {
        TaskCompletionSource firstStarted = new(TaskCreationOptions.RunContinuationsAsynchronously);
        TaskCompletionSource releaseFirst = new(TaskCreationOptions.RunContinuationsAsynchronously);
        List<string> sentPayloads = [];

        ControlledHubPoster poster = new(async (_, body, _, _) =>
        {
            string payload = Encoding.UTF8.GetString(body);
            sentPayloads.Add(payload);

            if (payload == "playing-1")
            {
                firstStarted.TrySetResult();
                await releaseFirst.Task.ConfigureAwait(false);
            }

            return new HttpPostResult(503, null, "relay down");
        });

        List<HttpPostResult> observed = [];
        NowPlayingSink sink = new(poster, RelayEndpoint, observed.Add);

        sink.Submit(Encoding.UTF8.GetBytes("playing-1"), isStopped: false);
        await firstStarted.Task.ConfigureAwait(true);

        sink.Submit(Encoding.UTF8.GetBytes("stopped-1"), isStopped: true);
        sink.Submit(Encoding.UTF8.GetBytes("playing-ignored"), isStopped: false);
        sink.Submit(Encoding.UTF8.GetBytes("stopped-2"), isStopped: true);

        releaseFirst.SetResult();
        await sink.FlushAsync(CancellationToken.None);

        Assert.Equal(["playing-1", "stopped-2"], sentPayloads);
        Assert.Equal(2, observed.Count);
        Assert.All(observed, r => Assert.Equal(503, r.StatusCode));
    }

    [Fact]
    public async Task Submit_RecoversWorkerAfterFaultingPosterOrCallback()
    {
        List<string> sentPayloads = [];
        List<string> observedBodies = [];
        TaskCompletionSource posterFaultEntered = new(TaskCreationOptions.RunContinuationsAsynchronously);
        TaskCompletionSource releasePosterFault = new(TaskCreationOptions.RunContinuationsAsynchronously);
        TaskCompletionSource callbackFaultEntered = new(TaskCreationOptions.RunContinuationsAsynchronously);
        TaskCompletionSource releaseCallbackFault = new(TaskCreationOptions.RunContinuationsAsynchronously);

        ControlledHubPoster poster = new(async (_, body, _, _) =>
        {
            string payload = Encoding.UTF8.GetString(body);
            sentPayloads.Add(payload);
            if (payload == "poster-fault")
            {
                posterFaultEntered.TrySetResult();
                await releasePosterFault.Task.ConfigureAwait(false);
                throw new InvalidOperationException("poster boom");
            }

            return new HttpPostResult(200, payload, null);
        });

        NowPlayingSink sink = new(
            poster,
            RelayEndpoint,
            result =>
            {
                if (result.BodyExcerpt == "callback-fault")
                {
                    callbackFaultEntered.TrySetResult();
                    releaseCallbackFault.Task.GetAwaiter().GetResult();
                    throw new InvalidOperationException("callback boom");
                }

                observedBodies.Add(result.BodyExcerpt ?? string.Empty);
            });

        sink.Submit(Encoding.UTF8.GetBytes("poster-fault"), isStopped: false);
        await posterFaultEntered.Task.ConfigureAwait(true);
        Task posterFlush = sink.FlushAsync(CancellationToken.None);
        releasePosterFault.SetResult();
        await Assert.ThrowsAsync<InvalidOperationException>(() => posterFlush);

        sink.Submit(Encoding.UTF8.GetBytes("after-poster-fault"), isStopped: false);
        await sink.FlushAsync(CancellationToken.None);

        sink.Submit(Encoding.UTF8.GetBytes("callback-fault"), isStopped: false);
        await callbackFaultEntered.Task.ConfigureAwait(true);
        Task callbackFlush = sink.FlushAsync(CancellationToken.None);
        releaseCallbackFault.SetResult();
        await Assert.ThrowsAsync<InvalidOperationException>(() => callbackFlush);

        sink.Submit(Encoding.UTF8.GetBytes("after-callback-fault"), isStopped: false);
        await sink.FlushAsync(CancellationToken.None);

        Assert.Equal(["poster-fault", "after-poster-fault", "callback-fault", "after-callback-fault"], sentPayloads);
        Assert.Equal(["after-poster-fault", "after-callback-fault"], observedBodies);
    }

    [Fact]
    public async Task FlushAsync_CancellationAbortsInFlightSendAndAwaitsWorkerUnwind()
    {
        TaskCompletionSource postStarted = new(TaskCreationOptions.RunContinuationsAsynchronously);
        bool postUnwound = false;
        int callbackCount = 0;

        ControlledHubPoster poster = new(async (_, body, _, ct) =>
        {
            string payload = Encoding.UTF8.GetString(body);
            if (payload == "hanging")
            {
                postStarted.TrySetResult();
                try
                {
                    await Task.Delay(TimeSpan.FromSeconds(10), ct).ConfigureAwait(false);
                }
                finally
                {
                    postUnwound = true;
                }
            }

            return new HttpPostResult(200, payload, null);
        });

        NowPlayingSink sink = new(poster, RelayEndpoint, _ => Interlocked.Increment(ref callbackCount));
        sink.Submit(Encoding.UTF8.GetBytes("hanging"), isStopped: false);
        await postStarted.Task.ConfigureAwait(true);
        sink.Submit(Encoding.UTF8.GetBytes("dropped-pending"), isStopped: false);

        using CancellationTokenSource flushCts = new();
        await flushCts.CancelAsync().ConfigureAwait(true);
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => sink.FlushAsync(flushCts.Token));

        Assert.True(postUnwound);
        Assert.Equal(0, callbackCount);

        // Subsequent submissions still succeed after a canceled flush.
        sink.Submit(Encoding.UTF8.GetBytes("recovered"), isStopped: false);
        await sink.FlushAsync(CancellationToken.None);
        Assert.Equal(1, callbackCount);
    }

    [Fact]
    public async Task FlushAsync_SkipsResultCallbackWhenPosterReturnsNormallyAfterCancellation()
    {
        TaskCompletionSource postStarted = new(TaskCreationOptions.RunContinuationsAsynchronously);
        int callbackCount = 0;

        ControlledHubPoster poster = new(async (_, _, _, ct) =>
        {
            postStarted.TrySetResult();
            TaskCompletionSource canceled = new(TaskCreationOptions.RunContinuationsAsynchronously);
            using CancellationTokenRegistration registration = ct.Register(() => canceled.TrySetResult());
            await canceled.Task.ConfigureAwait(false);
            return new HttpPostResult(200, "late-response", null);
        });

        NowPlayingSink sink = new(poster, RelayEndpoint, _ => Interlocked.Increment(ref callbackCount));
        sink.Submit(Encoding.UTF8.GetBytes("in-flight"), isStopped: false);
        await postStarted.Task.ConfigureAwait(true);

        using CancellationTokenSource flushCts = new();
        await flushCts.CancelAsync().ConfigureAwait(true);
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => sink.FlushAsync(flushCts.Token));

        Assert.Equal(0, callbackCount);
    }

    private sealed class ControlledHubPoster : IHubPoster
    {
        private readonly Func<Uri, byte[], TimeSpan, CancellationToken, Task<HttpPostResult>> handler;

        public ControlledHubPoster(Func<Uri, byte[], TimeSpan, CancellationToken, Task<HttpPostResult>> handler)
        {
            this.handler = handler;
        }

        public Task<HttpPostResult> PostJsonAsync(
            Uri endpoint,
            byte[] utf8Json,
            TimeSpan timeout,
            CancellationToken cancellationToken)
        {
            return handler(endpoint, utf8Json, timeout, cancellationToken);
        }
    }
}
