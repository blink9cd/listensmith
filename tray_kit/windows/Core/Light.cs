namespace TrayKit.Core;

/// <summary>
/// How one health row reads: the light a tray draws beside an item or status summary.
/// </summary>
public enum Light
{
    /// <summary>Healthy: green.</summary>
    Good,

    /// <summary>Alert: orange.</summary>
    Attention,

    /// <summary>Ran and failed: red.</summary>
    Failed,

    /// <summary>Cannot be judged: gray.</summary>
    Unknown,

    /// <summary>Something was found: blue.</summary>
    Finding,

    /// <summary>Switched off: hollow gray ring.</summary>
    Off,
}
