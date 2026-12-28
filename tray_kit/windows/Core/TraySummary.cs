using System.Collections.Generic;

namespace TrayKit.Core;

/// <summary>
/// Evaluated state of a tool's tray file at a point in time.
/// </summary>
/// <param name="Count">Number of counted attention rows.</param>
/// <param name="Worst">Worst light among counted rows, or <see cref="Light.Good"/> when <paramref name="Count"/> is zero.</param>
/// <param name="Rows">Rows to display in the tray menu.</param>
/// <param name="Stale">Whether the tray file was stale and a stale attention row was appended.</param>
public sealed record TraySummary(int Count, Light Worst, IReadOnlyList<TrayRow> Rows, bool Stale);
