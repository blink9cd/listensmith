using System.Collections.Generic;

namespace TrayKit.Core;

/// <summary>
/// Parsed <c>settings.json</c> (format 1) describing one tool served by the shared tray.
/// </summary>
/// <param name="DisplayName">The name the tray shows for the tool.</param>
/// <param name="Version">The tool's version shown in the tray menu.</param>
/// <param name="Python">The absolute interpreter path that runs <paramref name="Command"/>.</param>
/// <param name="Command">The tool's tray script path run by <paramref name="Python"/>.</param>
/// <param name="TrayFile">The absolute path of the tool's tray state file.</param>
/// <param name="AttentionKey">The JSON key in the tray file holding the attention items array.</param>
/// <param name="StaleAfterMinutes">Maximum age in minutes before the tray file counts as stale.</param>
/// <param name="Pages">Pages offered in the tray menu.</param>
/// <param name="LoginJob">The login job name (<c>agent_scheduler.JobSpec.name</c>).</param>
/// <param name="IconSmall">Optional absolute local path to the small tray icon file.</param>
/// <param name="IconLarge">Optional absolute local path to the large tray icon file.</param>
/// <param name="Actions">Optional declarative actions offered in the tray menu.</param>
/// <param name="LeftClickAction">Optional action name from <paramref name="Actions"/> invoked when left-clicking the tray icon.</param>
public sealed record TraySettings(
    string DisplayName,
    string Version,
    string Python,
    string Command,
    string TrayFile,
    string AttentionKey,
    int StaleAfterMinutes,
    IReadOnlyList<TrayPage> Pages,
    string LoginJob,
    string? IconSmall = null,
    string? IconLarge = null,
    IReadOnlyList<TrayAction>? Actions = null,
    string? LeftClickAction = null)
{
    /// <summary>
    /// Gets the declarative actions configured in <c>settings.json</c>, or an empty list when omitted.
    /// </summary>
    public IReadOnlyList<TrayAction> Actions { get; init; } = Actions ?? [];
}
