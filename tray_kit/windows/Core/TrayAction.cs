using System.Collections.Generic;

namespace TrayKit.Core;

/// <summary>
/// One declarative action configured in <c>settings.json</c>.
/// </summary>
/// <param name="Name">The display name shown in the tray menu.</param>
/// <param name="Kind">Whether the action runs a command, opens a file, opens a page app, or opens a URL.</param>
/// <param name="Target">The absolute local path of the script/command (for <see cref="TrayActionKind.Command"/>), file (for <see cref="TrayActionKind.Open"/>), <c>page-app.json</c> settings file (for <see cref="TrayActionKind.PageApp"/>), or allowlisted URL (for <see cref="TrayActionKind.OpenUrl"/>).</param>
/// <param name="Args">Command-line arguments passed after <paramref name="Target"/> for command actions; empty for non-command actions.</param>
/// <param name="TimeoutSeconds">Positive execution timeout in seconds for command actions; <c>0</c> for non-command actions.</param>
/// <param name="BusyLabel">Status label shown while a command action is running; empty for non-command actions.</param>
/// <param name="WebRoot">The absolute local directory containing web assets for <see cref="TrayActionKind.PageApp"/> actions; <see langword="null"/> for other action kinds.</param>
/// <param name="Group">The menu group where the action is displayed; defaults to <see cref="TrayActionGroup.Primary"/>.</param>
/// <param name="Fragment">Optional URL fragment (for example, <c>#settings</c>) opened by <see cref="TrayActionKind.PageApp"/> actions; <see langword="null"/> when omitted or for other action kinds.</param>
/// <param name="CheckFile">Optional absolute local path to a JSON state file polled for checked state on <see cref="TrayActionKind.Command"/> actions; <see langword="null"/> when omitted or for other action kinds.</param>
/// <param name="CheckKey">Optional key read from <paramref name="CheckFile"/> for checked state on <see cref="TrayActionKind.Command"/> actions; <see langword="null"/> when omitted or for other action kinds.</param>
public sealed record TrayAction(
    string Name,
    TrayActionKind Kind,
    string Target,
    IReadOnlyList<string> Args,
    int TimeoutSeconds,
    string BusyLabel,
    string? WebRoot = null,
    TrayActionGroup Group = TrayActionGroup.Primary,
    string? Fragment = null,
    string? CheckFile = null,
    string? CheckKey = null);
