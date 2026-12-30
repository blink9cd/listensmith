using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using Xunit;

namespace WindowsAdapter.Core.Tests;

public sealed class QueueDrainerTests : IDisposable
{
    private static readonly Uri StoreEndpoint = new("http://127.0.0.1:47831/1/submit-listens");

    private readonly string tempDir;

    public QueueDrainerTests()
    {
        tempDir = Path.Combine(Path.GetTempPath(), $"listensmith-queue-tests-{Guid.NewGuid():N}");
        Directory.CreateDirectory(tempDir);
    }

    public void Dispose()
    {
        if (Directory.Exists(tempDir))
        {
            Directory.Delete(tempDir, recursive: true);
        }
    }

    [Fact]
    public void QueueStore_ValidatesArguments()
    {
        Assert.ThrowsAny<ArgumentException>(() => new QueueStore(" "));

        QueueStore store = new(tempDir);
        Assert.Throws<ArgumentOutOfRangeException>(() => store.EnqueueAtomic(-1, "play1", 0, [1]));
        Assert.Throws<ArgumentOutOfRangeException>(() => store.EnqueueAtomic(100, "play1", -1, [1]));
        Assert.ThrowsAny<ArgumentException>(() => store.EnqueueAtomic(100, " ", 0, [1]));
        Assert.Throws<ArgumentException>(() => store.EnqueueAtomic(100, "bad/id", 0, [1]));
        Assert.Throws<ArgumentException>(() => store.EnqueueAtomic(100, @"bad\id", 0, [1]));
        Assert.Throws<ArgumentException>(() => store.EnqueueAtomic(100, "..", 0, [1]));
        Assert.Throws<ArgumentNullException>(() => store.EnqueueAtomic(100, "play1", 0, null!));
        Assert.ThrowsAny<ArgumentException>(() => store.DeleteQueued(" "));
        Assert.Throws<ArgumentException>(() => store.DeleteQueued(Path.Combine(tempDir, "outside.json")));
        Assert.ThrowsAny<ArgumentException>(() => store.MoveToRefused(" ", 400, "bad", DateTimeOffset.UtcNow));
        Assert.Throws<ArgumentNullException>(() => store.MoveToRefused("file.json", 400, null!, DateTimeOffset.UtcNow));
        Assert.Throws<ArgumentException>(() => store.MoveToRefused(Path.Combine(tempDir, "outside.json"), 400, "bad", DateTimeOffset.UtcNow));
        Assert.Throws<ArgumentException>(() => store.MoveToRefused(Path.Combine(tempDir, "queue", "..", "escape.json"), 400, "bad", DateTimeOffset.UtcNow));
    }

    [Fact]
    public void QueueStore_EmptyDirectoriesReturnZeroAndEmptyList()
    {
        QueueStore store = new(tempDir);

        Assert.Empty(store.ListPendingFiles());
        Assert.Equal(0, store.PendingCount());
        Assert.Equal(0, store.RefusedCount());
    }

    [Fact]
    public void QueueStore_EnqueueFormatsFilenameSortsChronologicallyAndIgnoresTmpFiles()
    {
        QueueStore store = new(tempDir);

        string second = store.EnqueueAtomic(1700000002, "playb", 12, Encoding.UTF8.GetBytes("{\"n\":2}"));
        string first = store.EnqueueAtomic(42, "playa", 0, Encoding.UTF8.GetBytes("{\"n\":1}"));
        string third = store.EnqueueAtomic(1700000002, "playb", 13, Encoding.UTF8.GetBytes("{\"n\":3}"));

        File.WriteAllText(Path.Combine(tempDir, "queue", ".partial.tmp"), "in-progress");

        Assert.Equal("0000000042-playa-000.json", Path.GetFileName(first));
        Assert.Equal("1700000002-playb-012.json", Path.GetFileName(second));
        Assert.Equal("1700000002-playb-013.json", Path.GetFileName(third));

        IReadOnlyList<string> pending = store.ListPendingFiles();
        Assert.Equal([first, second, third], pending);
        Assert.Equal(3, store.PendingCount());

        store.DeleteQueued(first);
        Assert.Equal(2, store.PendingCount());
    }

    [Fact]
    public void QueueStore_MoveToRefusedWritesWhyJsonBeforeMovingAndCountsOnlyPayloads()
    {
        QueueStore store = new(tempDir);
        string queued = store.EnqueueAtomic(1700000100, "playx", 1, Encoding.UTF8.GetBytes("{\"bad\":true}"));
        DateTimeOffset refusedAt = new(2026, 6, 15, 12, 30, 0, TimeSpan.Zero);

        store.MoveToRefused(queued, 400, "missing artist", refusedAt);

        Assert.False(File.Exists(queued));
        Assert.Equal(0, store.PendingCount());
        Assert.Equal(1, store.RefusedCount());

        string refusedDir = Path.Combine(tempDir, "refused");
        string refusedPayload = Path.Combine(refusedDir, "1700000100-playx-001.json");
        string whyPath = Path.Combine(refusedDir, "1700000100-playx-001.json.why.json");
        Assert.True(File.Exists(refusedPayload));
        Assert.True(File.Exists(whyPath));

        File.WriteAllText(Path.Combine(refusedDir, ".stray.tmp"), "ignore");
        Assert.Equal(1, store.RefusedCount());

        using JsonDocument doc = JsonDocument.Parse(File.ReadAllText(whyPath));
        Assert.Equal(400, doc.RootElement.GetProperty("status_code").GetInt32());
        Assert.Equal("missing artist", doc.RootElement.GetProperty("reason").GetString());
        Assert.Equal("2026-06-15T12:30:00.0000000+00:00", doc.RootElement.GetProperty("refused_at").GetString());
    }

    [Fact]
    public void QueueStore_MoveToRefusedWritesWhyBeforeMoveEvenWhenSourceMissing()
    {
        QueueStore store = new(tempDir);
        string missingSource = Path.Combine(tempDir, "queue", "1700000100-missing-000.json");
        DateTimeOffset refusedAt = new(2026, 6, 15, 12, 30, 0, TimeSpan.Zero);

        Assert.Throws<FileNotFoundException>(() => store.MoveToRefused(missingSource, 413, "too large", refusedAt));

        string whyPath = Path.Combine(tempDir, "refused", "1700000100-missing-000.json.why.json");
        Assert.True(File.Exists(whyPath));
    }

    [Fact]
    public void QueueStore_EnqueueAtomicCleansUpTempFileWhenTargetIsDirectory()
    {
        QueueStore store = new(tempDir);
        string queueDir = Path.Combine(tempDir, "queue");
        string collidingDir = Path.Combine(queueDir, "0000000100-dirclash-000.json");
        Directory.CreateDirectory(collidingDir);

        Assert.ThrowsAny<Exception>(() => store.EnqueueAtomic(100, "dirclash", 0, [1, 2, 3]));
        Assert.Empty(Directory.GetFiles(queueDir, "*.tmp"));
    }

    [Fact]
    public void QueueDrainer_ConstructorValidatesArguments()
    {
        QueueStore store = new(tempDir);
        FakeHubPoster poster = new();
        Func<DateTimeOffset> clock = () => DateTimeOffset.UnixEpoch;

        Assert.Throws<ArgumentNullException>(() => new QueueDrainer(null!, poster, StoreEndpoint, clock));
        Assert.Throws<ArgumentNullException>(() => new QueueDrainer(store, null!, StoreEndpoint, clock));
        Assert.Throws<ArgumentNullException>(() => new QueueDrainer(store, poster, null!, clock));
        Assert.Throws<ArgumentNullException>(() => new QueueDrainer(store, poster, StoreEndpoint, null!));
    }

    [Fact]
    public async Task DrainOnceAsync_SendsInOrderDeletesOn200AndUsesTenSecondTimeout()
    {
        QueueStore store = new(tempDir);
        store.EnqueueAtomic(1700000001, "p1", 0, Encoding.UTF8.GetBytes("{\"id\":1}"));
        store.EnqueueAtomic(1700000002, "p2", 0, Encoding.UTF8.GetBytes("{\"id\":2}"));

        DateTimeOffset now = DateTimeOffset.FromUnixTimeSeconds(1700000500);
        FakeHubPoster poster = new();
        poster.EnqueueResponse(new HttpPostResult(200, "ok", null));
        poster.EnqueueResponse(new HttpPostResult(200, "ok", null));

        QueueDrainer drainer = new(store, poster, StoreEndpoint, () => now);
        DrainResult result = await drainer.DrainOnceAsync(CancellationToken.None);

        Assert.Equal(2, result.SentCount);
        Assert.Equal(0, result.RefusedCount);
        Assert.False(result.BackoffTriggered);
        Assert.Equal(1700000500, result.LastOkAtUnix);
        Assert.Null(result.LastError);
        Assert.Null(drainer.NextAllowedAttemptAt);
        Assert.Equal(0, store.PendingCount());
        Assert.Equal(2, poster.CapturedCalls.Count);
        Assert.All(poster.CapturedCalls, call =>
        {
            Assert.Equal(StoreEndpoint, call.Endpoint);
            Assert.Equal(TimeSpan.FromSeconds(10.0), call.Timeout);
        });
        Assert.Equal("{\"id\":1}", Encoding.UTF8.GetString(poster.CapturedCalls[0].Body));
        Assert.Equal("{\"id\":2}", Encoding.UTF8.GetString(poster.CapturedCalls[1].Body));
    }

    [Fact]
    public async Task DrainOnceAsync_Moves400And413ToRefusedAndContinuesBatch()
    {
        QueueStore store = new(tempDir);
        store.EnqueueAtomic(1700000001, "bad1", 0, Encoding.UTF8.GetBytes("{\"id\":1}"));
        store.EnqueueAtomic(1700000002, "bad2", 0, Encoding.UTF8.GetBytes("{\"id\":2}"));
        store.EnqueueAtomic(1700000003, "bad3", 0, Encoding.UTF8.GetBytes("{\"id\":3}"));
        store.EnqueueAtomic(1700000004, "good", 0, Encoding.UTF8.GetBytes("{\"id\":4}"));

        DateTimeOffset now = DateTimeOffset.FromUnixTimeSeconds(1700000600);
        FakeHubPoster poster = new();
        poster.EnqueueResponse(new HttpPostResult(400, "invalid schema", "HTTP 400"));
        poster.EnqueueResponse(new HttpPostResult(413, null, "payload too large"));
        poster.EnqueueResponse(new HttpPostResult(400, "  ", null));
        poster.EnqueueResponse(new HttpPostResult(200, "ok", null));

        QueueDrainer drainer = new(store, poster, StoreEndpoint, () => now);
        DrainResult result = await drainer.DrainOnceAsync(CancellationToken.None);

        Assert.Equal(1, result.SentCount);
        Assert.Equal(3, result.RefusedCount);
        Assert.False(result.BackoffTriggered);
        Assert.Equal(1700000600, result.LastOkAtUnix);
        Assert.Null(result.LastError);
        Assert.Equal(0, store.PendingCount());
        Assert.Equal(3, store.RefusedCount());

        using JsonDocument why1 = JsonDocument.Parse(
            await File.ReadAllTextAsync(Path.Combine(tempDir, "refused", "1700000001-bad1-000.json.why.json"), CancellationToken.None));
        Assert.Equal("invalid schema", why1.RootElement.GetProperty("reason").GetString());

        using JsonDocument why2 = JsonDocument.Parse(
            await File.ReadAllTextAsync(Path.Combine(tempDir, "refused", "1700000002-bad2-000.json.why.json"), CancellationToken.None));
        Assert.Equal("payload too large", why2.RootElement.GetProperty("reason").GetString());

        using JsonDocument why3 = JsonDocument.Parse(
            await File.ReadAllTextAsync(Path.Combine(tempDir, "refused", "1700000003-bad3-000.json.why.json"), CancellationToken.None));
        Assert.Equal("HTTP 400", why3.RootElement.GetProperty("reason").GetString());
    }

    [Fact]
    public async Task DrainOnceAsync_StopsImmediatelyEscalatesBackoffAndResetsOn200()
    {
        QueueStore store = new(tempDir);
        store.EnqueueAtomic(1700000001, "p1", 0, Encoding.UTF8.GetBytes("{\"id\":1}"));
        store.EnqueueAtomic(1700000002, "p2", 0, Encoding.UTF8.GetBytes("{\"id\":2}"));

        DateTimeOffset now = DateTimeOffset.FromUnixTimeSeconds(1700001000);
        FakeHubPoster poster = new();
        QueueDrainer drainer = new(store, poster, StoreEndpoint, () => now);

        // Failure 1 (401) -> +5s
        poster.EnqueueResponse(new HttpPostResult(401, "bad token", "HTTP 401"));
        DrainResult r1 = await drainer.DrainOnceAsync(CancellationToken.None);
        Assert.Equal(0, r1.SentCount);
        Assert.True(r1.BackoffTriggered);
        Assert.Equal("HTTP 401", r1.LastError);
        Assert.Equal(now.AddSeconds(5), drainer.NextAllowedAttemptAt);
        Assert.Single(poster.CapturedCalls);
        Assert.Equal(2, store.PendingCount());

        // Before backoff expires -> skipped without calling poster
        now = now.AddSeconds(4);
        DrainResult skipped = await drainer.DrainOnceAsync(CancellationToken.None);
        Assert.Equal(0, skipped.SentCount);
        Assert.False(skipped.BackoffTriggered);
        Assert.Single(poster.CapturedCalls);

        // Failure 2 (503) -> +15s
        now = now.AddSeconds(1);
        poster.EnqueueResponse(new HttpPostResult(503, "store unavailable", null));
        DrainResult r2 = await drainer.DrainOnceAsync(CancellationToken.None);
        Assert.True(r2.BackoffTriggered);
        Assert.Equal("store unavailable", r2.LastError);
        Assert.Equal(now.AddSeconds(15), drainer.NextAllowedAttemptAt);

        // Failure 3 (transport error, null status) -> +60s
        now = now.AddSeconds(15);
        poster.EnqueueResponse(new HttpPostResult(null, null, "connection refused"));
        DrainResult r3 = await drainer.DrainOnceAsync(CancellationToken.None);
        Assert.True(r3.BackoffTriggered);
        Assert.Equal("connection refused", r3.LastError);
        Assert.Equal(now.AddSeconds(60), drainer.NextAllowedAttemptAt);

        // Failure 4 (500 with no error/body) -> +300s
        now = now.AddSeconds(60);
        poster.EnqueueResponse(new HttpPostResult(500, null, null));
        DrainResult r4 = await drainer.DrainOnceAsync(CancellationToken.None);
        Assert.True(r4.BackoffTriggered);
        Assert.Equal("HTTP 500", r4.LastError);
        Assert.Equal(now.AddSeconds(300), drainer.NextAllowedAttemptAt);

        // Failure 5 (empty result) -> stays capped at +300s
        now = now.AddSeconds(300);
        poster.EnqueueResponse(new HttpPostResult(null, null, null));
        DrainResult r5 = await drainer.DrainOnceAsync(CancellationToken.None);
        Assert.True(r5.BackoffTriggered);
        Assert.Equal("unknown error", r5.LastError);
        Assert.Equal(now.AddSeconds(300), drainer.NextAllowedAttemptAt);

        // Success resets backoff back to 5s on next failure
        now = now.AddSeconds(300);
        poster.EnqueueResponse(new HttpPostResult(200, "ok", null));
        poster.EnqueueResponse(new HttpPostResult(503, null, "down"));
        DrainResult r6 = await drainer.DrainOnceAsync(CancellationToken.None);
        Assert.Equal(1, r6.SentCount);
        Assert.True(r6.BackoffTriggered);
        Assert.Equal(now.ToUnixTimeSeconds(), r6.LastOkAtUnix);
        Assert.Equal(now.AddSeconds(5), drainer.NextAllowedAttemptAt);
    }

    [Fact]
    public async Task DrainOnceAsync_RefusesOversizedFilesAndContinuesBatch()
    {
        QueueStore store = new(tempDir);
        string queueDir = Path.Combine(tempDir, "queue");
        Directory.CreateDirectory(queueDir);

        string oversizedFile = Path.Combine(queueDir, "1700000001-big-000.json");
        await File.WriteAllBytesAsync(oversizedFile, new byte[(64 * 1024) + 1], CancellationToken.None);
        store.EnqueueAtomic(1700000002, "good", 0, Encoding.UTF8.GetBytes("{\"id\":2}"));

        DateTimeOffset now = DateTimeOffset.FromUnixTimeSeconds(1700002000);
        FakeHubPoster poster = new();
        poster.EnqueueResponse(new HttpPostResult(200, "ok", null));

        QueueDrainer drainer = new(store, poster, StoreEndpoint, () => now, homeDir: tempDir);
        DrainResult result = await drainer.DrainOnceAsync(CancellationToken.None);

        Assert.Equal(1, result.SentCount);
        Assert.Equal(1, result.RefusedCount);
        Assert.False(result.BackoffTriggered);
        Assert.Null(result.LastError);
        Assert.Equal(now.ToUnixTimeSeconds(), result.LastOkAtUnix);
        Assert.Equal(0, store.PendingCount());
        Assert.Equal(1, store.RefusedCount());
        Assert.Single(poster.CapturedCalls);

        string whyPath = Path.Combine(tempDir, "refused", "1700000001-big-000.json.why.json");
        using JsonDocument why = JsonDocument.Parse(await File.ReadAllTextAsync(whyPath, CancellationToken.None));
        Assert.Equal(413, why.RootElement.GetProperty("status_code").GetInt32());
        Assert.Contains("limit", why.RootElement.GetProperty("reason").GetString(), StringComparison.OrdinalIgnoreCase);
    }

    [Fact]
    public async Task DrainOnceAsync_QuarantinesSymlinkFilesAndTriggersBackoffForSymlinkQueueDirectory()
    {
        string homeRoot = Path.Combine(tempDir, "home");
        string dataDir = Path.Combine(homeRoot, "data");
        string queueDir = Path.Combine(dataDir, "queue");
        Directory.CreateDirectory(queueDir);

        string target = Path.Combine(tempDir, "outside.json");
        await File.WriteAllTextAsync(target, "{\"id\":1}", CancellationToken.None);
        string symlinkFile = Path.Combine(queueDir, "1700000001-sym-000.json");
        File.CreateSymbolicLink(symlinkFile, target);

        string brokenSymlinkFile = Path.Combine(queueDir, "1700000002-broken-000.json");
        File.CreateSymbolicLink(brokenSymlinkFile, Path.Combine(tempDir, "missing-target.json"));

        QueueStore store = new(dataDir);
        store.EnqueueAtomic(1700000003, "good", 0, Encoding.UTF8.GetBytes("{\"id\":3}"));

        DateTimeOffset now = DateTimeOffset.FromUnixTimeSeconds(1700003000);
        FakeHubPoster poster = new();
        poster.EnqueueResponse(new HttpPostResult(200, "ok", null));
        QueueDrainer drainer = new(store, poster, StoreEndpoint, () => now, homeDir: homeRoot);

        DrainResult fileSymResult = await drainer.DrainOnceAsync(CancellationToken.None);
        Assert.Equal(1, fileSymResult.SentCount);
        Assert.Equal(2, fileSymResult.RefusedCount);
        Assert.False(fileSymResult.BackoffTriggered);
        Assert.Null(fileSymResult.LastError);
        Assert.Equal(0, store.PendingCount());
        Assert.Equal(2, store.RefusedCount());
        Assert.Single(poster.CapturedCalls);
        Assert.Equal("{\"id\":3}", Encoding.UTF8.GetString(poster.CapturedCalls[0].Body));

        string symWhyPath = Path.Combine(dataDir, "refused", "1700000001-sym-000.json.why.json");
        using (JsonDocument why = JsonDocument.Parse(await File.ReadAllTextAsync(symWhyPath, CancellationToken.None)))
        {
            Assert.Equal(400, why.RootElement.GetProperty("status_code").GetInt32());
            Assert.Contains("symbolic link", why.RootElement.GetProperty("reason").GetString(), StringComparison.OrdinalIgnoreCase);
        }

        // Replace queue/ itself with a symlink to a real directory under tempDir; homeDir boundary must catch it.
        Directory.Delete(queueDir, recursive: true);
        string realQueueDir = Path.Combine(tempDir, "real-queue");
        Directory.CreateDirectory(realQueueDir);
        await File.WriteAllTextAsync(
            Path.Combine(realQueueDir, "1700000004-good-000.json"),
            "{\"id\":4}",
            CancellationToken.None);
        Directory.CreateSymbolicLink(queueDir, realQueueDir);

        now = now.AddSeconds(10);
        DrainResult dirSymResult = await drainer.DrainOnceAsync(CancellationToken.None);
        Assert.Equal(0, dirSymResult.SentCount);
        Assert.Equal(0, dirSymResult.RefusedCount);
        Assert.True(dirSymResult.BackoffTriggered);
        Assert.Contains("symbolic link", dirSymResult.LastError, StringComparison.OrdinalIgnoreCase);
        Assert.Single(poster.CapturedCalls);
    }

    [Fact]
    public async Task DrainOnceAsync_BacksOffOnTransientSharingViolationWithoutQuarantining()
    {
        QueueStore store = new(tempDir);
        string queuedPath = store.EnqueueAtomic(1700000001, "locked", 0, Encoding.UTF8.GetBytes("{\"id\":1}"));

        DateTimeOffset now = DateTimeOffset.FromUnixTimeSeconds(1700004000);
        FakeHubPoster poster = new();
        QueueDrainer drainer = new(store, poster, StoreEndpoint, () => now, homeDir: tempDir);

        using (FileStream exclusiveLock = new(queuedPath, FileMode.Open, FileAccess.ReadWrite, FileShare.None))
        {
            DrainResult lockedResult = await drainer.DrainOnceAsync(CancellationToken.None);
            Assert.Equal(0, lockedResult.SentCount);
            Assert.Equal(0, lockedResult.RefusedCount);
            Assert.True(lockedResult.BackoffTriggered);
            Assert.NotNull(lockedResult.LastError);
            Assert.Equal(1, store.PendingCount());
            Assert.Equal(0, store.RefusedCount());
            Assert.Empty(poster.CapturedCalls);
        }

        // Once the transient file lock clears and backoff elapses, the queued file delivers normally.
        now = now.AddSeconds(10);
        poster.EnqueueResponse(new HttpPostResult(200, "ok", null));
        DrainResult unlockedResult = await drainer.DrainOnceAsync(CancellationToken.None);
        Assert.Equal(1, unlockedResult.SentCount);
        Assert.Equal(0, unlockedResult.RefusedCount);
        Assert.False(unlockedResult.BackoffTriggered);
        Assert.Equal(0, store.PendingCount());
        Assert.Equal(0, store.RefusedCount());
        Assert.Single(poster.CapturedCalls);
    }

    private sealed record CapturedCall(Uri Endpoint, byte[] Body, TimeSpan Timeout);

    private sealed class FakeHubPoster : IHubPoster
    {
        private readonly Queue<HttpPostResult> responses = new();

        public List<CapturedCall> CapturedCalls { get; } = [];

        public void EnqueueResponse(HttpPostResult result)
        {
            responses.Enqueue(result);
        }

        public Task<HttpPostResult> PostJsonAsync(
            Uri endpoint,
            byte[] utf8Json,
            TimeSpan timeout,
            CancellationToken cancellationToken)
        {
            CapturedCalls.Add(new CapturedCall(endpoint, utf8Json, timeout));
            return Task.FromResult(responses.Dequeue());
        }
    }
}
