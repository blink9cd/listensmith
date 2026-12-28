namespace TrayKit.Core;

/// <summary>
/// How an in-app web view should handle a link navigation target.
/// </summary>
public enum LinkAction
{
    /// <summary>Allow the web view to navigate natively in place.</summary>
    InPlace,

    /// <summary>Cancel the cross-root navigation and reload with read access to the target's folder.</summary>
    ReloadWithAccess,

    /// <summary>Open the target externally in the operating system's default handler.</summary>
    OpenExternal,

    /// <summary>Reject unknown or unsafe schemes.</summary>
    Cancel,
}
