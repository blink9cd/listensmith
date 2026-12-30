namespace TrayKit.Core;

/// <summary>
/// Persistence format for a user-managed secret declared in <c>page-app.json</c>.
/// </summary>
public enum PageAppSecretFormat
{
    /// <summary>Raw single-line secret file (<c>value\n</c>).</summary>
    Raw,

    /// <summary>Environment-variable assignment file (<c>KEY=value\n</c>).</summary>
    Env,

    /// <summary>String key inside a TOML <c>[section]</c> table.</summary>
    TomlKey,
}
