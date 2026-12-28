using System.Collections.Generic;

namespace TrayKit.Core;

/// <summary>
/// Parsed and validated <c>page-app.json</c> configuration for an interactive page application.
/// </summary>
/// <param name="Name">Lowercase application slug (<c>^[a-z][a-z0-9-]{1,40}$</c>).</param>
/// <param name="DisplayName">Human-readable window title (<c>1..64</c> safe characters).</param>
/// <param name="Python">Absolute local path to the Python executable.</param>
/// <param name="Actions">Non-empty map of action names to their backend specifications.</param>
/// <param name="OpenFileExtensions">Optional list of allowed lowercase file extensions for opening files.</param>
/// <param name="SettingsMenu">Whether to expose a settings menu in the application window.</param>
/// <param name="DoctorAction">Optional action key in <paramref name="Actions"/> used for diagnostics.</param>
/// <param name="Secrets">Optional list of user-managed secret specifications (normalized to empty when <see langword="null"/>).</param>
public sealed record PageAppSettings(
    string Name,
    string DisplayName,
    string Python,
    IReadOnlyDictionary<string, PageAppActionSpec> Actions,
    IReadOnlyList<string> OpenFileExtensions,
    bool SettingsMenu = false,
    string? DoctorAction = null,
    IReadOnlyList<PageAppSecretSpec>? Secrets = null)
{
    /// <summary>
    /// Gets the configured secret specifications, never <see langword="null"/>.
    /// </summary>
    public IReadOnlyList<PageAppSecretSpec> Secrets { get; init; } = Secrets ?? [];
}
