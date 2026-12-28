namespace TrayKit.Core;

/// <summary>
/// Action to take after comparing a watched file's current fingerprint against the last observed state.
/// </summary>
public enum PageReloadAction
{
    /// <summary>No change occurred.</summary>
    None,

    /// <summary>The file appeared or changed and should be reloaded.</summary>
    Reload,

    /// <summary>The previously existing file is no longer present.</summary>
    BecameMissing,
}
