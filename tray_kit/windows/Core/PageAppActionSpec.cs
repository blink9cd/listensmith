using System.Collections.Generic;

namespace TrayKit.Core;

/// <summary>
/// Specification for one backend action declared in <c>page-app.json</c>.
/// </summary>
/// <param name="Command">Command template tokens containing exactly one <c>{python}</c> and one <c>{request}</c> placeholder.</param>
/// <param name="TimeoutSeconds">Maximum execution time in seconds (<c>1..3600</c>).</param>
/// <param name="Cancelable">Whether the user may cancel an in-flight invocation of this action.</param>
public sealed record PageAppActionSpec(
    IReadOnlyList<string> Command,
    int TimeoutSeconds,
    bool Cancelable);
