using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text.Json;

namespace WindowsAdapter.Core;

/// <summary>
/// Manages atomic on-disk storage for queued scrobble payloads and refused payloads with diagnostics.
/// </summary>
internal sealed class QueueStore
{
    private const string WhySuffix = ".why.json";

    private readonly string queueDir;
    private readonly string refusedDir;

    /// <summary>
    /// Initializes a new instance of the <see cref="QueueStore"/> class rooted under <paramref name="dataDir"/>.
    /// </summary>
    /// <param name="dataDir">Adapter data directory containing <c>queue/</c> and <c>refused/</c> subdirectories.</param>
    public QueueStore(string dataDir)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(dataDir);

        queueDir = Path.Combine(dataDir, "queue");
        refusedDir = Path.Combine(dataDir, "refused");
    }

    /// <summary>
    /// Gets the queue directory path under which pending JSON payloads reside.
    /// </summary>
    internal string QueueDir => queueDir;

    /// <summary>
    /// Atomically writes a queued payload file named <c>&lt;10-digit-listenedAt&gt;-&lt;playId&gt;-&lt;3-digit-piece&gt;.json</c>.
    /// </summary>
    /// <param name="listenedAtUnix">Unix timestamp in seconds when the listen started or completed.</param>
    /// <param name="playId">Play identifier segment for filename ordering and deduplication.</param>
    /// <param name="piece">Zero-based or sequential piece index for split listens.</param>
    /// <param name="utf8Json">UTF-8 encoded JSON payload bytes.</param>
    /// <returns>The full path to the atomically committed queue file.</returns>
    public string EnqueueAtomic(long listenedAtUnix, string playId, int piece, byte[] utf8Json)
    {
        ArgumentOutOfRangeException.ThrowIfNegative(listenedAtUnix);
        ArgumentException.ThrowIfNullOrWhiteSpace(playId);
        ArgumentOutOfRangeException.ThrowIfNegative(piece);
        ArgumentNullException.ThrowIfNull(utf8Json);

        if (playId.Contains('/', StringComparison.Ordinal)
            || playId.Contains('\\', StringComparison.Ordinal)
            || playId.Contains("..", StringComparison.Ordinal))
        {
            throw new ArgumentException("Play identifier must not contain path separators or traversal segments.", nameof(playId));
        }

        string fileName = string.Create(CultureInfo.InvariantCulture, $"{listenedAtUnix:D10}-{playId}-{piece:D3}.json");
        string targetPath = Path.Combine(queueDir, fileName);
        WriteFileAtomic(queueDir, targetPath, utf8Json);
        return targetPath;
    }

    /// <summary>
    /// Lists pending queue files sorted chronologically in ordinal filename order, ignoring <c>.tmp</c> files.
    /// </summary>
    /// <returns>Sorted full paths to pending JSON queue files.</returns>
    public IReadOnlyList<string> ListPendingFiles()
    {
        if (!Directory.Exists(queueDir))
        {
            return Array.Empty<string>();
        }

        string[] files = Directory.GetFiles(queueDir, "*.json", SearchOption.TopDirectoryOnly);
        Array.Sort(files, static (left, right) =>
            StringComparer.Ordinal.Compare(Path.GetFileName(left), Path.GetFileName(right)));
        return files;
    }

    /// <summary>
    /// Returns the number of pending JSON payloads waiting in the queue directory.
    /// </summary>
    /// <returns>The pending queue file count.</returns>
    public int PendingCount()
    {
        return ListPendingFiles().Count;
    }

    /// <summary>
    /// Returns the number of refused payload files, excluding <c>*.why.json</c> sidecars and <c>*.tmp</c> files.
    /// </summary>
    /// <returns>The refused payload count.</returns>
    public int RefusedCount()
    {
        if (!Directory.Exists(refusedDir))
        {
            return 0;
        }

        int count = 0;
        foreach (string path in Directory.EnumerateFiles(refusedDir, "*.json", SearchOption.TopDirectoryOnly))
        {
            if (!Path.GetFileName(path).EndsWith(WhySuffix, StringComparison.OrdinalIgnoreCase))
            {
                count++;
            }
        }

        return count;
    }

    /// <summary>
    /// Deletes a queued payload file after successful delivery.
    /// </summary>
    /// <param name="filePath">Full path to the queued payload file.</param>
    public void DeleteQueued(string filePath)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(filePath);
        string fullPath = Path.GetFullPath(filePath);
        if (!IsContainedInDirectory(fullPath, queueDir))
        {
            throw new ArgumentException("File path must reside within the queue directory.", nameof(filePath));
        }

        File.Delete(fullPath);
    }

    /// <summary>
    /// Records refusal diagnostics atomically in <c>refused/&lt;file&gt;.why.json</c> before moving
    /// <paramref name="filePath"/> to <c>refused/&lt;file&gt;</c>.
    /// </summary>
    /// <param name="filePath">Full path to the queued payload file.</param>
    /// <param name="statusCode">HTTP status code that caused refusal (for example 400 or 413).</param>
    /// <param name="reason">Human-readable refusal reason from the server response.</param>
    /// <param name="refusedAt">Timestamp when the payload was refused.</param>
    public void MoveToRefused(string filePath, int statusCode, string reason, DateTimeOffset refusedAt)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(filePath);
        ArgumentNullException.ThrowIfNull(reason);

        string fullSourcePath = Path.GetFullPath(filePath);
        if (!IsContainedInDirectory(fullSourcePath, queueDir))
        {
            throw new ArgumentException("File path must reside within the queue directory.", nameof(filePath));
        }

        string fileName = Path.GetFileName(fullSourcePath);
        string whyPath = Path.GetFullPath(Path.Combine(refusedDir, $"{fileName}{WhySuffix}"));
        string refusedPath = Path.GetFullPath(Path.Combine(refusedDir, fileName));
        if (string.IsNullOrEmpty(fileName)
            || !IsContainedInDirectory(refusedPath, refusedDir)
            || !IsContainedInDirectory(whyPath, refusedDir))
        {
            throw new ArgumentException("Refused target path must reside within the refused directory.", nameof(filePath));
        }

        // Write the diagnostic sidecar atomically first so a crash never leaves an unexplained refused payload.
        byte[] whyPayload = SerializeWhyJson(statusCode, reason, refusedAt);
        WriteFileAtomic(refusedDir, whyPath, whyPayload);
        File.Move(fullSourcePath, refusedPath, overwrite: true);
    }

    private static bool IsContainedInDirectory(string fullPath, string directory)
    {
        StringComparison comparison = OperatingSystem.IsWindows()
            ? StringComparison.OrdinalIgnoreCase
            : StringComparison.Ordinal;
        string fullDirectory = Path.TrimEndingDirectorySeparator(Path.GetFullPath(directory));
        return fullPath.StartsWith(fullDirectory + Path.DirectorySeparatorChar, comparison);
    }

    private static void WriteFileAtomic(string directory, string targetPath, byte[] payload)
    {
        Directory.CreateDirectory(directory);
        string tempPath = Path.Combine(directory, $".{Path.GetFileName(targetPath)}.{Guid.NewGuid():N}.tmp");
        try
        {
            using (FileStream stream = new(tempPath, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                stream.Write(payload, 0, payload.Length);
                stream.Flush(flushToDisk: true);
            }

            File.Move(tempPath, targetPath, overwrite: true);
        }
        catch
        {
            PathSafety.TryDeleteFile(tempPath);
            throw;
        }
    }

    private static byte[] SerializeWhyJson(int statusCode, string reason, DateTimeOffset refusedAt)
    {
        using MemoryStream buffer = new();
        using (Utf8JsonWriter writer = new(buffer, new JsonWriterOptions { Indented = true }))
        {
            writer.WriteStartObject();
            writer.WriteNumber("status_code", statusCode);
            writer.WriteString("reason", reason);
            writer.WriteString("refused_at", refusedAt.ToString("O", CultureInfo.InvariantCulture));
            writer.WriteEndObject();
        }

        return buffer.ToArray();
    }
}
