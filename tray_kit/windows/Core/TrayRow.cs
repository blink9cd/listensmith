namespace TrayKit.Core;

/// <summary>
/// One row displayed in the tray menu.
/// </summary>
/// <param name="Light">The row's light, or <see langword="null"/> for informational rows with no light.</param>
/// <param name="Text">The row's display text.</param>
/// <param name="Counted">Whether this row counts toward the tray's attention count and worst light.</param>
/// <param name="Count">How many items this row represents when counted; defaults to 1.</param>
public sealed record TrayRow(Light? Light, string Text, bool Counted, int Count = 1);
