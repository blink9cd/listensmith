namespace TrayKit.Core;

/// <summary>
/// The kind of declarative action offered in the tray menu.
/// </summary>
public enum TrayActionKind
{
    /// <summary>Runs a local script or command via the tool's configured Python interpreter.</summary>
    Command,

    /// <summary>Opens a local file with the shell's default handler.</summary>
    Open,

    /// <summary>Opens a local interactive page application window.</summary>
    PageApp,

    /// <summary>Opens an allowlisted external URL in the default browser.</summary>
    OpenUrl,
}
