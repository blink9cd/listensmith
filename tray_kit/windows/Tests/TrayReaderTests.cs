using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using Xunit;

namespace TrayKit.Core.Tests;

public sealed class TrayReaderTests
{
    private static readonly DateTimeOffset SampleBuilt = new DateTimeOffset(2026, 12, 19, 8, 30, 0, TimeSpan.Zero);

    private static readonly TraySettings SampleSettings = LoadSampleSettings();

    [Fact]
    public void Read_sample_tray_fresh_matches_contract()
    {
        TraySummary summary = ReadSampleFile("tray.json", SampleBuilt.AddMinutes(30));

        Assert.Equal(7, summary.Count);
        Assert.Equal(Light.Failed, summary.Worst);
        Assert.False(summary.Stale);
        Assert.Equal(8, summary.Rows.Count);
        Assert.Equal(Light.Failed, summary.Rows[0].Light);
        Assert.True(summary.Rows[0].Counted);
        Assert.Equal(Light.Failed, summary.Rows[1].Light);
        Assert.Equal(Light.Attention, summary.Rows[2].Light);
        Assert.Equal(Light.Attention, summary.Rows[3].Light);
        Assert.Equal(Light.Unknown, summary.Rows[4].Light);
        Assert.Equal(Light.Finding, summary.Rows[5].Light);
        Assert.Null(summary.Rows[6].Light);
        Assert.False(summary.Rows[6].Counted);
        Assert.Equal(Light.Unknown, summary.Rows[7].Light);
        Assert.True(summary.Rows[7].Counted);
    }

    [Fact]
    public void Read_sample_tray_stale_adds_one_attention_row()
    {
        TraySummary summary = ReadSampleFile("tray.json", SampleBuilt.AddMinutes(91));

        Assert.Equal(8, summary.Count);
        Assert.Equal(Light.Failed, summary.Worst);
        Assert.True(summary.Stale);
        Assert.Equal(9, summary.Rows.Count);
        Assert.Equal(Light.Attention, summary.Rows[8].Light);
        Assert.True(summary.Rows[8].Counted);
    }

    [Fact]
    public void Read_exact_stale_boundary_and_future_built_are_fresh()
    {
        TraySummary atBoundary = ReadSampleFile("tray.json", SampleBuilt.AddMinutes(90));
        Assert.False(atBoundary.Stale);
        Assert.Equal(7, atBoundary.Count);

        TraySummary future = ReadSampleFile("tray.json", SampleBuilt.AddMinutes(-10));
        Assert.False(future.Stale);
        Assert.Equal(7, future.Count);
    }

    [Theory]
    [InlineData("tray_format2.json")]
    [InlineData("tray_format_string.json")]
    [InlineData("tray_built_no_offset.json")]
    [InlineData("tray_missing_attention_key.json")]
    [InlineData("tray_non_array_attention.json")]
    public void Read_negative_whole_file_samples_return_one_unknown_row_even_when_old(string fileName)
    {
        TraySummary summary = ReadSampleFile(fileName, SampleBuilt.AddHours(24));

        Assert.Equal(1, summary.Count);
        Assert.Equal(Light.Unknown, summary.Worst);
        Assert.False(summary.Stale);
        Assert.Single(summary.Rows);
        Assert.Equal(Light.Unknown, summary.Rows[0].Light);
        Assert.True(summary.Rows[0].Counted);
    }

    [Fact]
    public void Read_sample_bad_items_replaces_each_broken_item_with_unknown()
    {
        TraySummary summary = ReadSampleFile("tray_bad_items.json", SampleBuilt.AddMinutes(5));

        Assert.Equal(5, summary.Count);
        Assert.Equal(Light.Unknown, summary.Worst);
        Assert.False(summary.Stale);
        Assert.Equal(6, summary.Rows.Count);
        Assert.Equal(Light.Unknown, summary.Rows[0].Light);
        Assert.Equal(Light.Unknown, summary.Rows[1].Light);
        Assert.Equal(Light.Unknown, summary.Rows[2].Light);
        Assert.Equal(Light.Unknown, summary.Rows[3].Light);
        Assert.Null(summary.Rows[4].Light);
        Assert.False(summary.Rows[4].Counted);
        Assert.Equal(Light.Finding, summary.Rows[5].Light);
    }

    [Fact]
    public void Read_empty_items_or_info_only_is_good_with_zero_count()
    {
        string emptyJson = """{"format": 1, "built": "2026-12-19T08:30:00Z", "items": []}""";
        TraySummary empty = ReadJson(emptyJson, SampleBuilt);
        Assert.Equal(0, empty.Count);
        Assert.Equal(Light.Good, empty.Worst);
        Assert.Empty(empty.Rows);

        string infoOnlyJson = """{"format": 1, "built": "2026-12-19T08:30:00Z", "items": [{"severity": "info", "text": "ok"}]}""";
        TraySummary infoOnly = ReadJson(infoOnlyJson, SampleBuilt);
        Assert.Equal(0, infoOnly.Count);
        Assert.Equal(Light.Good, infoOnly.Worst);
        Assert.Single(infoOnly.Rows);
        Assert.Null(infoOnly.Rows[0].Light);
        Assert.False(infoOnly.Rows[0].Counted);
    }

    [Fact]
    public void Read_caps_at_100_items_and_allows_101st_stale_row()
    {
        StringBuilder sb = new StringBuilder();
        sb.Append("""{"format": 1, "built": "2026-12-19T08:30:00Z", "items": [""");
        for (int i = 0; i < 105; i++)
        {
            if (i > 0)
            {
                sb.Append(',');
            }

            sb.Append("{\"severity\": \"finding\", \"text\": \"item").Append(i).Append("\"}");
        }

        sb.Append("]}");
        string json = sb.ToString();

        TraySummary fresh = ReadJson(json, SampleBuilt);
        Assert.Equal(100, fresh.Count);
        Assert.Equal(100, fresh.Rows.Count);
        Assert.Equal(Light.Finding, fresh.Worst);
        Assert.False(fresh.Stale);

        TraySummary stale = ReadJson(json, SampleBuilt.AddMinutes(91));
        Assert.Equal(101, stale.Count);
        Assert.Equal(101, stale.Rows.Count);
        Assert.Equal(Light.Attention, stale.Worst);
        Assert.True(stale.Stale);
    }

    [Fact]
    public void Read_accepts_bom_and_rfc3339_variants()
    {
        string[] validTimestamps =
        [
            "2026-12-19T08:30:00Z",
            "2026-12-19T08:30:00.5Z",
            "2026-12-19T08:30:00.1234567+00:00",
            "2026-12-19T03:00:00-05:30",
        ];

        foreach (string ts in validTimestamps)
        {
            string json = $$$"""{"format": 1, "built": "{{{ts}}}", "items": []}""";
            byte[] payload = Encoding.UTF8.GetBytes(json);
            byte[] withBom = new byte[3 + payload.Length];
            withBom[0] = 0xEF;
            withBom[1] = 0xBB;
            withBom[2] = 0xBF;
            Buffer.BlockCopy(payload, 0, withBom, 3, payload.Length);

            using MemoryStream stream = new MemoryStream(withBom);
            FileFacts facts = new FileFacts(true, true, false, withBom.Length);
            TraySummary summary = TrayReader.Read(facts, stream, SampleBuilt, SampleSettings);

            Assert.Equal(0, summary.Count);
            Assert.Equal(Light.Good, summary.Worst);
        }
    }

    [Theory]
    [InlineData("2026-12-19 08:30:00Z")]
    [InlineData("2026-12-19t08:30:00Z")]
    [InlineData("2026-12-19T08:30:00z")]
    [InlineData("2026-12-19T08:30:00+0000")]
    [InlineData("20261219T083000Z")]
    [InlineData("2026-12-19T08:30:00.")]
    [InlineData("2026-02-30T08:30:00Z")]
    [InlineData("2026-12-19T08:30:00+25:00")]
    [InlineData("2026-12-19T08:30:00+00:0x")]
    [InlineData("2026-12-19T08:30:00*00:00")]
    [InlineData("short")]
    public void Read_rejects_non_rfc3339_built_timestamps(string built)
    {
        string json = $$$"""{"format": 1, "built": "{{{built}}}", "items": []}""";
        TraySummary summary = ReadJson(json, SampleBuilt);

        Assert.Equal(1, summary.Count);
        Assert.Equal(Light.Unknown, summary.Worst);
        Assert.False(summary.Stale);
    }

    [Theory]
    [InlineData("""{"built": "2026-12-19T08:30:00Z", "items": []}""")]
    [InlineData("""{"format": 0, "built": "2026-12-19T08:30:00Z", "items": []}""")]
    [InlineData("""{"format": -1, "built": "2026-12-19T08:30:00Z", "items": []}""")]
    [InlineData("""{"format": 1.0, "built": "2026-12-19T08:30:00Z", "items": []}""")]
    [InlineData("""{"format": true, "built": "2026-12-19T08:30:00Z", "items": []}""")]
    [InlineData("""{"format": 1, "items": []}""")]
    [InlineData("""{"format": 1, "built": 123, "items": []}""")]
    [InlineData("not json")]
    [InlineData("[]")]
    public void Read_rejects_whole_file_json_defects(string json)
    {
        TraySummary summary = ReadJson(json, SampleBuilt);

        Assert.Equal(1, summary.Count);
        Assert.Equal(Light.Unknown, summary.Worst);
        Assert.Single(summary.Rows);
    }

    [Fact]
    public void Read_rejects_item_with_missing_severity_or_non_string_text()
    {
        string json = """
            {
              "format": 1,
              "built": "2026-12-19T08:30:00Z",
              "items": [
                {"text": "missing severity"},
                {"severity": "warn", "text": 42}
              ]
            }
            """;

        TraySummary summary = ReadJson(json, SampleBuilt);

        Assert.Equal(2, summary.Count);
        Assert.Equal(Light.Unknown, summary.Worst);
        Assert.Equal(Light.Unknown, summary.Rows[0].Light);
        Assert.Equal(Light.Unknown, summary.Rows[1].Light);
    }

    [Fact]
    public void Read_rejects_file_facts_violations_and_oversized_streams()
    {
        using MemoryStream empty = new MemoryStream();

        AssertUnknownSingle(TrayReader.Read(new FileFacts(false, true, false, 0), empty, SampleBuilt, SampleSettings));
        AssertUnknownSingle(TrayReader.Read(new FileFacts(true, false, false, 0), empty, SampleBuilt, SampleSettings));
        AssertUnknownSingle(TrayReader.Read(new FileFacts(true, true, true, 0), empty, SampleBuilt, SampleSettings));
        AssertUnknownSingle(TrayReader.Read(new FileFacts(true, true, false, -1), empty, SampleBuilt, SampleSettings));
        AssertUnknownSingle(TrayReader.Read(new FileFacts(true, true, false, (1024 * 1024) + 1), empty, SampleBuilt, SampleSettings));

        byte[] oversized = new byte[(1024 * 1024) + 1];
        Array.Fill(oversized, (byte)' ');
        using MemoryStream oversizedStream = new MemoryStream(oversized);
        AssertUnknownSingle(TrayReader.Read(new FileFacts(true, true, false, 10), oversizedStream, SampleBuilt, SampleSettings));
    }

    [Fact]
    public void Read_accepts_exact_one_mib_file()
    {
        string prefix = """{"format": 1, "built": "2026-12-19T08:30:00Z", "items": []}""";
        byte[] exact = new byte[1024 * 1024];
        Array.Fill(exact, (byte)' ');
        byte[] prefixBytes = Encoding.UTF8.GetBytes(prefix);
        Buffer.BlockCopy(prefixBytes, 0, exact, 0, prefixBytes.Length);

        using MemoryStream stream = new MemoryStream(exact);
        TraySummary summary = TrayReader.Read(new FileFacts(true, true, false, exact.Length), stream, SampleBuilt, SampleSettings);

        Assert.Equal(0, summary.Count);
        Assert.Equal(Light.Good, summary.Worst);
    }

    [Fact]
    public void Read_rejects_invalid_utf8_and_io_exception()
    {
        byte[] badUtf8 = [0xC3, 0x28];
        using MemoryStream badStream = new MemoryStream(badUtf8);
        AssertUnknownSingle(TrayReader.Read(new FileFacts(true, true, false, badUtf8.Length), badStream, SampleBuilt, SampleSettings));

        using Stream failing = new BrokenStream();
        AssertUnknownSingle(TrayReader.Read(new FileFacts(true, true, false, 10), failing, SampleBuilt, SampleSettings));
    }

    [Fact]
    public void Read_sums_positive_item_counts_and_formats_speech()
    {
        string json = """
            {
              "format": 1,
              "built": "2026-12-19T08:30:00Z",
              "items": [
                {"severity": "finding", "text": "16 waiting signatures", "count": 16}
              ]
            }
            """;

        TraySummary summary = ReadJson(json, SampleBuilt);

        Assert.Equal(16, summary.Count);
        Assert.Equal(Light.Finding, summary.Worst);
        Assert.Single(summary.Rows);
        Assert.Equal(16, summary.Rows[0].Count);
        Assert.Equal("Crashwarden: 16 to triage", BarSpeech.Describe("Crashwarden", summary));
    }

    [Fact]
    public void Read_missing_count_defaults_to_one()
    {
        string json = """
            {
              "format": 1,
              "built": "2026-12-19T08:30:00Z",
              "items": [
                {"severity": "finding", "text": "1 waiting signature"}
              ]
            }
            """;

        TraySummary summary = ReadJson(json, SampleBuilt);

        Assert.Equal(1, summary.Count);
        Assert.Single(summary.Rows);
        Assert.Equal(1, summary.Rows[0].Count);
    }

    [Theory]
    [InlineData("0")]
    [InlineData("-1")]
    [InlineData("\"abc\"")]
    [InlineData("1.5")]
    [InlineData("true")]
    [InlineData("999999999999")]
    public void Read_invalid_count_falls_back_to_one(string rawCount)
    {
        string json = $$$"""
            {
              "format": 1,
              "built": "2026-12-19T08:30:00Z",
              "items": [
                {"severity": "attention", "text": "check me", "count": {{{rawCount}}}}
              ]
            }
            """;

        TraySummary summary = ReadJson(json, SampleBuilt);

        Assert.Equal(1, summary.Count);
        Assert.Equal(Light.Attention, summary.Worst);
        Assert.Single(summary.Rows);
        Assert.Equal(1, summary.Rows[0].Count);
    }

    [Fact]
    public void Read_saturates_summed_counts_at_int_max_value()
    {
        string json = """
            {
              "format": 1,
              "built": "2026-12-19T08:30:00Z",
              "items": [
                {"severity": "finding", "text": "first", "count": 2147483647},
                {"severity": "finding", "text": "second", "count": 5}
              ]
            }
            """;

        TraySummary summary = ReadJson(json, SampleBuilt);

        Assert.Equal(int.MaxValue, summary.Count);
        Assert.Equal(Light.Finding, summary.Worst);
    }

    private static void AssertUnknownSingle(TraySummary summary)
    {
        Assert.Equal(1, summary.Count);
        Assert.Equal(Light.Unknown, summary.Worst);
        Assert.False(summary.Stale);
        Assert.Single(summary.Rows);
        Assert.Equal(Light.Unknown, summary.Rows[0].Light);
    }

    private static TraySummary ReadSampleFile(string fileName, DateTimeOffset now)
    {
        string path = SampleLocator.SamplePath(fileName);
        using FileStream stream = File.OpenRead(path);
        FileFacts facts = new FileFacts(true, true, false, stream.Length);
        return TrayReader.Read(facts, stream, now, SampleSettings);
    }

    private static TraySummary ReadJson(string json, DateTimeOffset now)
    {
        byte[] bytes = Encoding.UTF8.GetBytes(json);
        using MemoryStream stream = new MemoryStream(bytes);
        FileFacts facts = new FileFacts(true, true, false, bytes.Length);
        return TrayReader.Read(facts, stream, now, SampleSettings);
    }

    private static TraySettings LoadSampleSettings()
    {
        string path = SampleLocator.SamplePath("settings.json");
        using FileStream stream = File.OpenRead(path);
        return SettingsReader.Read(stream, stream.Length).Value!;
    }

    private sealed class BrokenStream : Stream
    {
        public override bool CanRead => true;

        public override bool CanSeek => false;

        public override bool CanWrite => false;

        public override long Length => throw new NotSupportedException();

        public override long Position
        {
            get => throw new NotSupportedException();
            set => throw new NotSupportedException();
        }

        public override void Flush() => throw new NotSupportedException();

        public override int Read(byte[] buffer, int offset, int count) => throw new IOException("read failure");

        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();

        public override void SetLength(long value) => throw new NotSupportedException();

        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
    }
}
