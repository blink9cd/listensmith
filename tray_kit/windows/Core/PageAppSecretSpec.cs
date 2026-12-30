namespace TrayKit.Core;

/// <summary>
/// Configuration for a user-managed secret file declared in <c>page-app.json</c>.
/// </summary>
/// <param name="Id">Unique lowercase slug (<c>^[a-z][a-z0-9_-]{0,31}$</c>).</param>
/// <param name="Label">Human-readable label (<c>1..80</c> safe characters).</param>
/// <param name="Help">Optional help text (<c>0..400</c> characters, allowing <c>\n</c>).</param>
/// <param name="Target">Home-relative path starting with <c>~/</c> using clean <c>/</c>-separated segments.</param>
/// <param name="EnvKey">Optional environment variable name (<c>^[A-Z][A-Z0-9_]{0,63}$</c>) for <see cref="PageAppSecretFormat.Env"/> files.</param>
/// <param name="Mode">POSIX file permission mode (<c>384</c> for <c>0o600</c> or <c>256</c> for <c>0o400</c>).</param>
/// <param name="Format">Storage format for the secret file.</param>
/// <param name="Section">TOML section identifier when <paramref name="Format"/> is <see cref="PageAppSecretFormat.TomlKey"/>.</param>
/// <param name="Key">TOML key identifier when <paramref name="Format"/> is <see cref="PageAppSecretFormat.TomlKey"/>.</param>
public sealed record PageAppSecretSpec(
    string Id,
    string Label,
    string Help,
    string Target,
    string? EnvKey,
    int Mode,
    PageAppSecretFormat Format = PageAppSecretFormat.Raw,
    string? Section = null,
    string? Key = null);
