using System;
using System.Collections.Generic;
using System.Linq;
using Xunit;

namespace TrayKit.Core.Tests;

public sealed class PageAppDropAndInstanceTests
{
    [Fact]
    public void PageAppDropPaths_accepts_valid_drive_paths_and_deduplicates_preserving_order()
    {
        string[] raw =
        [
            "C:\\Media\\Album1",
            "D:/Tracks/song.flac",
            "c:\\media\\album1",
            "E:\\",
        ];

        bool ok = PageAppDropPaths.TryValidate(raw, out IReadOnlyList<string> valid, out string? error);

        Assert.True(ok);
        Assert.Null(error);
        Assert.Equal(["C:\\Media\\Album1", "D:/Tracks/song.flac", "E:\\"], valid);
    }

    [Fact]
    public void PageAppDropPaths_accepts_exact_cap_and_rejects_over_cap_or_empty()
    {
        Assert.Throws<ArgumentNullException>(() => PageAppDropPaths.TryValidate(null!, out _, out _));

        Assert.False(PageAppDropPaths.TryValidate([], out IReadOnlyList<string> emptyValid, out string? emptyErr));
        Assert.Empty(emptyValid);
        Assert.False(string.IsNullOrWhiteSpace(emptyErr));

        IEnumerable<string> exactCap = Enumerable.Range(1, PageAppDropPaths.MaxDroppedPaths)
            .Select(i => $"C:\\Drop\\file{i}.mp3");
        Assert.True(PageAppDropPaths.TryValidate(exactCap, out IReadOnlyList<string> capValid, out string? capErr));
        Assert.Null(capErr);
        Assert.Equal(PageAppDropPaths.MaxDroppedPaths, capValid.Count);

        IEnumerable<string> overCap = Enumerable.Range(1, PageAppDropPaths.MaxDroppedPaths + 1)
            .Select(i => $"C:\\Drop\\file{i}.mp3");
        Assert.False(PageAppDropPaths.TryValidate(overCap, out IReadOnlyList<string> overValid, out string? overErr));
        Assert.Empty(overValid);
        Assert.False(string.IsNullOrWhiteSpace(overErr));
    }

    [Theory]
    [InlineData(null)]
    [InlineData("")]
    [InlineData("   ")]
    [InlineData("relative\\file.mp3")]
    [InlineData("C:relative.mp3")]
    [InlineData("C:")]
    [InlineData("1:\\not-a-drive.mp3")]
    [InlineData("/posix/only/path.mp3")]
    [InlineData("\\\\server\\share\\file.mp3")]
    [InlineData("//server/share/file.mp3")]
    [InlineData("\\\\?\\C:\\file.mp3")]
    [InlineData("\\\\.\\C:\\file.mp3")]
    [InlineData("C:\\Media\\..\\Secret\\file.mp3")]
    [InlineData("C:/Media/../Secret/file.mp3")]
    [InlineData("C:\\Media\\bad\u0007name.mp3")]
    [InlineData("C:\\Media\\bad\u202Etxt.mp3")]
    public void PageAppDropPaths_rejects_unsafe_or_non_local_paths(string? badPath)
    {
        bool ok = PageAppDropPaths.TryValidate(["C:\\Media\\ok.mp3", badPath!], out IReadOnlyList<string> valid, out string? error);

        Assert.False(ok);
        Assert.Empty(valid);
        Assert.False(string.IsNullOrWhiteSpace(error));
    }

    [Fact]
    public void PageAppSingleInstance_PipeNameFor_is_deterministic_and_case_and_slash_insensitive()
    {
        string first = PageAppSingleInstance.PipeNameFor("C:\\Example\\App\\page-app.json");
        string second = PageAppSingleInstance.PipeNameFor("  c:/example/app/page-app.json  ");
        string different = PageAppSingleInstance.PipeNameFor("C:\\Example\\Other\\page-app.json");

        Assert.StartsWith("TrayKit.PageApp.", first, StringComparison.Ordinal);
        Assert.Equal("TrayKit.PageApp.".Length + 16, first.Length);
        Assert.Equal(first, second);
        Assert.NotEqual(first, different);

        Assert.Throws<ArgumentNullException>(() => PageAppSingleInstance.PipeNameFor(null!));
        Assert.Throws<ArgumentException>(() => PageAppSingleInstance.PipeNameFor("   "));
    }

    [Fact]
    public void PageAppSingleInstance_round_trips_focus_payloads()
    {
        string emptyJson = PageAppSingleInstance.SerializeFocus(null);
        Assert.Equal("{}", emptyJson);
        Assert.True(PageAppSingleInstance.TryParseFocus(emptyJson, out string? emptyJob));
        Assert.Null(emptyJob);

        string blankJson = PageAppSingleInstance.SerializeFocus(string.Empty);
        Assert.Equal("{}", blankJson);

        string withJob = PageAppSingleInstance.SerializeFocus("job-2026-001");
        Assert.True(PageAppSingleInstance.TryParseFocus(withJob, out string? parsedJob));
        Assert.Equal("job-2026-001", parsedJob);

        Assert.True(PageAppSingleInstance.TryParseFocus("{\"focus_job\": null}", out string? nullJob));
        Assert.Null(nullJob);
    }

    [Fact]
    public void PageAppSingleInstance_rejects_invalid_focus_serialization_and_malformed_json()
    {
        Assert.Throws<ArgumentException>(() => PageAppSingleInstance.SerializeFocus("   "));
        Assert.Throws<ArgumentException>(() => PageAppSingleInstance.SerializeFocus(new string('a', 129)));
        Assert.Throws<ArgumentException>(() => PageAppSingleInstance.SerializeFocus("bad\nid"));

        string oversized = "{\"focus_job\":\"" + new string('a', 5000) + "\"}";
        string overlongId = "{\"focus_job\":\"" + new string('a', 129) + "\"}";

        string?[] badPayloads =
        [
            null,
            string.Empty,
            "not-json",
            "[]",
            "\"string\"",
            "{\"other\": \"x\"}",
            "{\"focus_job\": 123}",
            "{\"focus_job\": \"\"}",
            "{\"focus_job\": \"   \"}",
            "{\"focus_job\": \"bad\\nid\"}",
            overlongId,
            oversized,
        ];

        foreach (string? payload in badPayloads)
        {
            Assert.False(PageAppSingleInstance.TryParseFocus(payload!, out string? jobId));
            Assert.Null(jobId);
        }
    }
}
