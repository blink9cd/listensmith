using System;
using System.Collections.Generic;

namespace TrayKit.Core;

/// <summary>
/// Partition of a <see cref="TraySummary"/> into active (unacknowledged) rows and suppressed
/// acknowledged rows, together with the recomputed effective summary.
/// </summary>
/// <param name="EffectiveSummary">The summary after removing acknowledged rows.</param>
/// <param name="ActiveRows">Rows still shown as active (including informational rows).</param>
/// <param name="AcknowledgedRows">Countable problem rows currently suppressed by acknowledgments.</param>
/// <param name="OffersAcknowledgeAll">Whether more than one active countable problem remains to acknowledge all at once.</param>
public sealed record ProblemSplit(
    TraySummary EffectiveSummary,
    IReadOnlyList<TrayRow> ActiveRows,
    IReadOnlyList<TrayRow> AcknowledgedRows,
    bool OffersAcknowledgeAll)
{
    /// <summary>
    /// Evaluates <paramref name="rawSummary"/> against <paramref name="acks"/>.
    /// </summary>
    /// <param name="rawSummary">The raw evaluated tray summary.</param>
    /// <param name="acks">The current acknowledgment store.</param>
    /// <param name="canAcknowledge">
    /// <see langword="true"/> when the tray file is readable and fresh enough to allow acknowledging;
    /// when <see langword="false"/> (or when <paramref name="rawSummary"/> is stale), no rows are suppressed.
    /// </param>
    /// <returns>The partitioned <see cref="ProblemSplit"/>.</returns>
    public static ProblemSplit Evaluate(TraySummary rawSummary, AcknowledgmentStore acks, bool canAcknowledge)
    {
        ArgumentNullException.ThrowIfNull(rawSummary);
        ArgumentNullException.ThrowIfNull(acks);

        if (!canAcknowledge || rawSummary.Stale)
        {
            return new ProblemSplit(rawSummary, rawSummary.Rows, [], false);
        }

        List<TrayRow> activeRows = new List<TrayRow>();
        List<TrayRow> acknowledgedRows = new List<TrayRow>();
        int activeCount = 0;
        int activeProblemRows = 0;
        Light worst = Light.Good;

        foreach (TrayRow row in rawSummary.Rows)
        {
            if (acks.Suppresses(row))
            {
                acknowledgedRows.Add(row);
                continue;
            }

            activeRows.Add(row);
            if (!row.Counted)
            {
                continue;
            }

            Light rowLight = row.Light!.Value;
            if (activeProblemRows == 0 || rowLight.Rank() < worst.Rank())
            {
                worst = rowLight;
            }

            activeProblemRows++;
            activeCount += row.Count;
        }

        TraySummary effective = new TraySummary(activeCount, worst, activeRows, rawSummary.Stale);
        return new ProblemSplit(effective, activeRows, acknowledgedRows, activeProblemRows > 1);
    }
}
