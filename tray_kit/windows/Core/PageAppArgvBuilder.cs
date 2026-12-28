using System;
using System.Collections.Generic;

namespace TrayKit.Core;

/// <summary>
/// Builds concrete backend command argument vectors from a <see cref="PageAppActionSpec"/> template.
/// </summary>
public static class PageAppArgvBuilder
{
    private const string PythonPlaceholder = "{python}";
    private const string RequestPlaceholder = "{request}";

    /// <summary>
    /// Expands <see cref="PageAppActionSpec.Command"/> by replacing exact <c>{python}</c> and
    /// <c>{request}</c> elements with <paramref name="python"/> and <paramref name="requestFile"/>.
    /// </summary>
    /// <param name="spec">The action specification whose command template to expand.</param>
    /// <param name="python">The absolute path to the Python executable.</param>
    /// <param name="requestFile">The path to the temporary JSON request file.</param>
    /// <returns>The expanded argument list with all other elements left untouched.</returns>
    public static IReadOnlyList<string> Build(PageAppActionSpec spec, string python, string requestFile)
    {
        ArgumentNullException.ThrowIfNull(spec);
        ArgumentNullException.ThrowIfNull(python);
        ArgumentNullException.ThrowIfNull(requestFile);

        string[] argv = new string[spec.Command.Count];
        for (int i = 0; i < spec.Command.Count; i++)
        {
            string token = spec.Command[i];
            if (string.Equals(token, PythonPlaceholder, StringComparison.Ordinal))
            {
                argv[i] = python;
            }
            else if (string.Equals(token, RequestPlaceholder, StringComparison.Ordinal))
            {
                argv[i] = requestFile;
            }
            else
            {
                argv[i] = token;
            }
        }

        return argv;
    }
}
