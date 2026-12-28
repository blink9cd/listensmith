using System;
using System.IO;

namespace TrayKit.Core.Tests;

internal static class SampleLocator
{
    internal static string SamplePath(string fileName)
    {
        DirectoryInfo? current = new DirectoryInfo(AppContext.BaseDirectory);
        while (current is not null)
        {
            string candidate = Path.Combine(current.FullName, "samples", fileName);
            if (File.Exists(candidate))
            {
                return candidate;
            }

            current = current.Parent;
        }

        throw new FileNotFoundException($"Could not locate samples/{fileName} above {AppContext.BaseDirectory}.");
    }
}
