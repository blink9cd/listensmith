namespace TrayKit.Core;

/// <summary>
/// One page entry in <c>settings.json</c> that the tray menu offers to open.
/// </summary>
/// <param name="Name">The display label shown in the tray menu.</param>
/// <param name="Path">The file path opened when the user selects this page.</param>
public sealed record TrayPage(string Name, string Path);
