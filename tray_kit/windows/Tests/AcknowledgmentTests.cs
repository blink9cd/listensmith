using System;
using System.Collections.Generic;
using Xunit;

namespace TrayKit.Core.Tests;

public sealed class AcknowledgmentTests
{
    [Theory]
    [InlineData("Backup failed 36 hours ago", "Backup failed")]
    [InlineData("Sync stalled 12 minutes ago", "Sync stalled")]
    [InlineData("Worker down for 3 days", "Worker down")]
    [InlineData("Job pending 2 h 15 min", "Job pending")]
    [InlineData("Backup stale as of 3:30 PM", "Backup stale")]
    [InlineData("Backup stale, as of 2026-12-19T08:30:00Z", "Backup stale")]
    [InlineData("As of 3:30 PM: Backup stale", "Backup stale")]
    [InlineData("as of 3:30 PM, Backup stale", "Backup stale")]
    [InlineData("Backup failed (36 hours ago)", "Backup failed")]
    [InlineData("Backup failed: 12 minutes ago", "Backup failed")]
    [InlineData("Backup failed - 2 hours ago", "Backup failed")]
    [InlineData("Backup failed, 5 minutes ago", "Backup failed")]
    [InlineData("Last seen just now", "Last seen")]
    [InlineData("Snapshot 3-day-old", "Snapshot")]
    [InlineData("Failed a few minutes ago", "Failed")]
    public void CauseSteady_Normalize_strips_moving_elapsed_and_as_of_phrases(string input, string expected)
    {
        Assert.Equal(expected, CauseSteady.Normalize(input));
    }

    [Theory]
    [InlineData("Run #42 exited with code 2")]
    [InlineData("2026-12-19 14:30 backup failed")]
    [InlineData("Bucket 3d unreachable")]
    [InlineData("2,921 of 3,000 items processed")]
    [InlineData("As of build 12: checksum mismatch")]
    public void CauseSteady_Normalize_preserves_dates_times_ids_counts_and_exit_codes(string input)
    {
        Assert.Equal(input, CauseSteady.Normalize(input));
    }

    [Theory]
    [InlineData("  36 hours ago  ", "36 hours ago")]
    [InlineData("  as of 3:30 PM  ", "as of 3:30 PM")]
    [InlineData("   ", "")]
    public void CauseSteady_Normalize_returns_trimmed_original_when_stripping_empties_text(string input, string expected)
    {
        Assert.Equal(expected, CauseSteady.Normalize(input));
    }

    [Fact]
    public void CauseSteady_Normalize_throws_on_null()
    {
        Assert.Throws<ArgumentNullException>(() => CauseSteady.Normalize(null!));
    }

    [Fact]
    public void AcknowledgmentStore_ParseJson_and_ToJson_round_trip_deterministically()
    {
        AcknowledgmentStore store = AcknowledgmentStore.Empty
            .Acknowledge(new TrayRow(Light.Attention, "Zeta job stalled 5 minutes ago", true))
            .Acknowledge(new TrayRow(Light.Failed, "Alpha job crashed 2 hours ago", true))
            .Acknowledge(new TrayRow(Light.Unknown, "Gamma state unknown", true))
            .Acknowledge(new TrayRow(Light.Finding, "Beta finding detected", true));

        string json = store.ToJson();
        AcknowledgmentStore parsed = AcknowledgmentStore.ParseJson(json);

        Assert.True(store.ContentEquals(parsed));
        Assert.Equal(json, parsed.ToJson());

        // Entries are serialized sorted by key.
        int alphaIndex = json.IndexOf("Alpha job crashed", StringComparison.Ordinal);
        int betaIndex = json.IndexOf("Beta finding detected", StringComparison.Ordinal);
        int gammaIndex = json.IndexOf("Gamma state unknown", StringComparison.Ordinal);
        int zetaIndex = json.IndexOf("Zeta job stalled", StringComparison.Ordinal);
        Assert.True(alphaIndex < betaIndex && betaIndex < gammaIndex && gammaIndex < zetaIndex);
    }

    [Fact]
    public void AcknowledgmentStore_ParseJson_returns_empty_for_empty_entries()
    {
        AcknowledgmentStore parsed = AcknowledgmentStore.ParseJson("{\"format\":1,\"entries\":[]}");
        Assert.Empty(parsed.Entries);
        Assert.True(parsed.ContentEquals(AcknowledgmentStore.Empty));
    }

    [Theory]
    [InlineData("")]
    [InlineData("not json")]
    [InlineData("[]")]
    [InlineData("{}")]
    [InlineData("{\"format\":2,\"entries\":[]}")]
    [InlineData("{\"format\":\"1\",\"entries\":[]}")]
    [InlineData("{\"format\":1}")]
    [InlineData("{\"format\":1,\"entries\":{}}")]
    [InlineData("{\"format\":1,\"entries\":[\"bad\"]}")]
    [InlineData("{\"format\":1,\"entries\":[{\"light\":\"failed\"}]}")]
    [InlineData("{\"format\":1,\"entries\":[{\"key\":\"\",\"light\":\"failed\"}]}")]
    [InlineData("{\"format\":1,\"entries\":[{\"key\":\"a\"}]}")]
    [InlineData("{\"format\":1,\"entries\":[{\"key\":\"a\",\"light\":\"good\"}]}")]
    [InlineData("{\"format\":1,\"entries\":[{\"key\":\"a\",\"light\":\"off\"}]}")]
    [InlineData("{\"format\":1,\"entries\":[{\"key\":\"a\",\"light\":\"bogus\"}]}")]
    public void AcknowledgmentStore_ParseJson_fails_open_to_empty_on_malformed_input(string json)
    {
        AcknowledgmentStore parsed = AcknowledgmentStore.ParseJson(json);
        Assert.Empty(parsed.Entries);
    }

    [Fact]
    public void AcknowledgmentStore_ParseJson_throws_on_null()
    {
        Assert.Throws<ArgumentNullException>(() => AcknowledgmentStore.ParseJson(null!));
    }

    [Fact]
    public void AcknowledgmentStore_Suppresses_handles_non_problem_missing_same_better_worse_and_unknown()
    {
        AcknowledgmentStore store = AcknowledgmentStore.Empty
            .Acknowledge(new TrayRow(Light.Attention, "Disk warning 10 minutes ago", true))
            .Acknowledge(new TrayRow(Light.Finding, "New finding 5 minutes ago", true));

        // Non-counted, null light, Good, Off are never suppressed.
        Assert.False(store.Suppresses(new TrayRow(null, "Disk warning", false)));
        Assert.False(store.Suppresses(new TrayRow(Light.Attention, "Disk warning", false)));
        Assert.False(store.Suppresses(new TrayRow(null, "Disk warning", true)));
        Assert.False(store.Suppresses(new TrayRow(Light.Good, "Disk warning", true)));
        Assert.False(store.Suppresses(new TrayRow(Light.Off, "Disk warning", true)));

        // Unacknowledged row is not suppressed.
        Assert.False(store.Suppresses(new TrayRow(Light.Attention, "Other warning", true)));

        // Same light with different elapsed age is suppressed.
        Assert.True(store.Suppresses(new TrayRow(Light.Attention, "Disk warning 45 minutes ago", true)));

        // Less severe light (Finding < Attention) stays suppressed.
        Assert.True(store.Suppresses(new TrayRow(Light.Finding, "Disk warning", true)));

        // Strictly worse light (Failed worse than Attention) un-suppresses.
        Assert.False(store.Suppresses(new TrayRow(Light.Failed, "Disk warning", true)));

        // Unknown stays suppressed even when acknowledged at Finding (rank 3 > rank 2).
        Assert.True(store.Suppresses(new TrayRow(Light.Unknown, "New finding", true)));
    }

    [Fact]
    public void AcknowledgmentStore_Acknowledge_ignores_non_problem_and_empty_rows()
    {
        AcknowledgmentStore initial = AcknowledgmentStore.Empty;

        Assert.Same(initial, initial.Acknowledge(new TrayRow(null, "Info row", false)));
        Assert.Same(initial, initial.Acknowledge(new TrayRow(Light.Attention, "Uncounted", false)));
        Assert.Same(initial, initial.Acknowledge(new TrayRow(null, "Null light", true)));
        Assert.Same(initial, initial.Acknowledge(new TrayRow(Light.Good, "All good", true)));
        Assert.Same(initial, initial.Acknowledge(new TrayRow(Light.Off, "Turned off", true)));
        Assert.Same(initial, initial.Acknowledge(new TrayRow(Light.Failed, "   ", true)));
    }

    [Fact]
    public void AcknowledgmentStore_AcknowledgeAll_Undo_and_UndoAll_behave_immutably()
    {
        TrayRow[] rows =
        [
            new TrayRow(Light.Failed, "Job A failed 1 hour ago", true),
            new TrayRow(Light.Attention, "Job B stalled 2 hours ago", true),
            new TrayRow(null, "Informational note", false),
        ];

        AcknowledgmentStore store = AcknowledgmentStore.Empty.AcknowledgeAll(rows);
        Assert.Equal(2, store.Entries.Count);

        // Undo absent key returns same instance.
        Assert.Same(store, store.Undo("Not present"));

        // Undo one key removes only that key.
        AcknowledgmentStore afterOne = store.Undo("Job A failed");
        Assert.Single(afterOne.Entries);
        Assert.True(afterOne.Entries.ContainsKey("Job B stalled"));

        // Undo last key returns Empty.
        AcknowledgmentStore afterTwo = afterOne.Undo("Job B stalled");
        Assert.Empty(afterTwo.Entries);

        // UndoAll returns Empty.
        Assert.Empty(store.UndoAll().Entries);
        Assert.Same(AcknowledgmentStore.Empty, AcknowledgmentStore.Empty.UndoAll());

        // AcknowledgeAll with no countable problem rows returns same instance.
        AcknowledgmentStore unchanged = AcknowledgmentStore.Empty.AcknowledgeAll([new TrayRow(null, "Info", false)]);
        Assert.Same(AcknowledgmentStore.Empty, unchanged);
    }

    [Fact]
    public void AcknowledgmentStore_Reconcile_preserves_on_unreadable_and_drops_recovered_or_worsened()
    {
        AcknowledgmentStore store = AcknowledgmentStore.Empty
            .Acknowledge(new TrayRow(Light.Attention, "Issue A 10 minutes ago", true))
            .Acknowledge(new TrayRow(Light.Attention, "Issue B 10 minutes ago", true))
            .Acknowledge(new TrayRow(Light.Attention, "Issue C 10 minutes ago", true));

        // Unreadable keeps all entries unchanged.
        Assert.Same(store, store.Reconcile([], readable: false));

        // Issue A still Attention (kept), Issue B worsened to Failed (dropped), Issue C recovered/absent (dropped).
        TrayRow[] current =
        [
            new TrayRow(Light.Attention, "Issue A 30 minutes ago", true),
            new TrayRow(Light.Failed, "Issue B 30 minutes ago", true),
        ];
        AcknowledgmentStore reconciled = store.Reconcile(current, readable: true);
        Assert.Single(reconciled.Entries);
        Assert.Equal(Light.Attention, reconciled.Entries["Issue A"]);

        // Reconciling again with no changes returns same instance.
        Assert.Same(reconciled, reconciled.Reconcile([new TrayRow(Light.Attention, "Issue A 40 minutes ago", true)], readable: true));

        // All recovered returns Empty.
        Assert.Empty(reconciled.Reconcile([], readable: true).Entries);
    }

    [Fact]
    public void AcknowledgmentStore_ContentEquals_compares_counts_keys_and_lights()
    {
        AcknowledgmentStore a = AcknowledgmentStore.Empty
            .Acknowledge(new TrayRow(Light.Attention, "Issue A", true));
        AcknowledgmentStore same = AcknowledgmentStore.Empty
            .Acknowledge(new TrayRow(Light.Attention, "Issue A", true));
        AcknowledgmentStore diffLight = AcknowledgmentStore.Empty
            .Acknowledge(new TrayRow(Light.Failed, "Issue A", true));
        AcknowledgmentStore diffKey = AcknowledgmentStore.Empty
            .Acknowledge(new TrayRow(Light.Attention, "Issue B", true));

        Assert.True(a.ContentEquals(same));
        Assert.False(a.ContentEquals(AcknowledgmentStore.Empty));
        Assert.False(a.ContentEquals(diffLight));
        Assert.False(a.ContentEquals(diffKey));
    }

    [Fact]
    public void AcknowledgmentStore_null_guards_throw()
    {
        AcknowledgmentStore store = AcknowledgmentStore.Empty;
        Assert.Throws<ArgumentNullException>(() => store.Suppresses(null!));
        Assert.Throws<ArgumentNullException>(() => store.Acknowledge(null!));
        Assert.Throws<ArgumentNullException>(() => store.AcknowledgeAll(null!));
        Assert.Throws<ArgumentNullException>(() => store.Undo(null!));
        Assert.Throws<ArgumentNullException>(() => store.Reconcile(null!, true));
        Assert.Throws<ArgumentNullException>(() => store.ContentEquals(null!));
    }

    [Fact]
    public void AcknowledgedEntry_record_holds_key_and_light()
    {
        AcknowledgedEntry entry = new AcknowledgedEntry("Issue A", Light.Failed);
        Assert.Equal("Issue A", entry.Key);
        Assert.Equal(Light.Failed, entry.Light);
    }

    [Fact]
    public void ProblemSplit_Evaluate_partitions_rows_and_recomputes_summary_and_offer_flag()
    {
        TrayRow failedRow = new TrayRow(Light.Failed, "Backup failed 10 minutes ago", true);
        TrayRow attentionRow = new TrayRow(Light.Attention, "Disk almost full", true);
        TrayRow findingRow = new TrayRow(Light.Finding, "New finding", true);
        TrayRow infoRow = new TrayRow(null, "Last check ok", false);
        TraySummary raw = new TraySummary(3, Light.Failed, [failedRow, attentionRow, findingRow, infoRow], false);

        AcknowledgmentStore acks = AcknowledgmentStore.Empty.Acknowledge(failedRow);

        ProblemSplit split = ProblemSplit.Evaluate(raw, acks, canAcknowledge: true);

        Assert.Equal(2, split.EffectiveSummary.Count);
        Assert.Equal(Light.Attention, split.EffectiveSummary.Worst);
        Assert.False(split.EffectiveSummary.Stale);
        Assert.Equal([attentionRow, findingRow, infoRow], split.ActiveRows);
        Assert.Equal([failedRow], split.AcknowledgedRows);
        Assert.True(split.OffersAcknowledgeAll);

        // When all problems are acknowledged, EffectiveSummary is Good with count 0.
        AcknowledgmentStore allAcks = acks.AcknowledgeAll([attentionRow, findingRow]);
        ProblemSplit allQuiet = ProblemSplit.Evaluate(raw, allAcks, canAcknowledge: true);
        Assert.Equal(0, allQuiet.EffectiveSummary.Count);
        Assert.Equal(Light.Good, allQuiet.EffectiveSummary.Worst);
        Assert.Equal([infoRow], allQuiet.ActiveRows);
        Assert.Equal(3, allQuiet.AcknowledgedRows.Count);
        Assert.False(allQuiet.OffersAcknowledgeAll);

        // When exactly 1 problem remains, OffersAcknowledgeAll is false.
        AcknowledgmentStore twoAcks = acks.Acknowledge(attentionRow);
        ProblemSplit oneLeft = ProblemSplit.Evaluate(raw, twoAcks, canAcknowledge: true);
        Assert.Equal(1, oneLeft.EffectiveSummary.Count);
        Assert.Equal(Light.Finding, oneLeft.EffectiveSummary.Worst);
        Assert.False(oneLeft.OffersAcknowledgeAll);
    }

    [Fact]
    public void ProblemSplit_Evaluate_does_not_suppress_when_cannot_acknowledge_or_stale()
    {
        TrayRow failedRow = new TrayRow(Light.Failed, "Backup failed", true);
        AcknowledgmentStore acks = AcknowledgmentStore.Empty.Acknowledge(failedRow);

        TraySummary raw = new TraySummary(1, Light.Failed, [failedRow], false);
        ProblemSplit unreadableSplit = ProblemSplit.Evaluate(raw, acks, canAcknowledge: false);
        Assert.Equal(raw, unreadableSplit.EffectiveSummary);
        Assert.Equal(raw.Rows, unreadableSplit.ActiveRows);
        Assert.Empty(unreadableSplit.AcknowledgedRows);
        Assert.False(unreadableSplit.OffersAcknowledgeAll);

        TraySummary staleRaw = new TraySummary(1, Light.Failed, [failedRow], true);
        ProblemSplit staleSplit = ProblemSplit.Evaluate(staleRaw, acks, canAcknowledge: true);
        Assert.Equal(staleRaw, staleSplit.EffectiveSummary);
        Assert.Equal(staleRaw.Rows, staleSplit.ActiveRows);
        Assert.Empty(staleSplit.AcknowledgedRows);
        Assert.False(staleSplit.OffersAcknowledgeAll);
    }

    [Fact]
    public void ProblemSplit_Evaluate_throws_on_null()
    {
        TraySummary raw = new TraySummary(0, Light.Good, [], false);
        Assert.Throws<ArgumentNullException>(() => ProblemSplit.Evaluate(null!, AcknowledgmentStore.Empty, true));
        Assert.Throws<ArgumentNullException>(() => ProblemSplit.Evaluate(raw, null!, true));
    }
}
