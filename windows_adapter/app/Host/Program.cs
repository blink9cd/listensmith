using System;
using System.Diagnostics.CodeAnalysis;
using System.IO;
using System.Threading.Tasks;
using WindowsAdapter.Core;

namespace WindowsAdapter.Host;

/// <summary>
/// Foreground Windows SMTC adapter host entry point.
/// </summary>
[ExcludeFromCodeCoverage(Justification = "Thin WinRT SMTC host entry point exercised via black-box smoke tests.")]
internal static class Program
{
    private const string DefaultConfigDisplay = "~/.config/listensmith/windows.json";
    private const int ExitOk = 0;
    private const int ExitFailed = 1;
    private const int ExitUsage = 2;

    /// <summary>
    /// Parses CLI options and runs the foreground Windows SMTC capture and delivery loop.
    /// </summary>
    /// <param name="args">Command-line arguments passed to the executable.</param>
    /// <returns>Process exit code (<c>0</c> clean exit, <c>1</c> runtime error, <c>2</c> usage error).</returns>
    public static async Task<int> Main(string[] args)
    {
        if (!TryParseArgs(args, out string? configOption, out bool showHelp, out string? parseError))
        {
            await Console.Error.WriteLineAsync($"ERROR: {parseError}").ConfigureAwait(false);
            await Console.Error.WriteLineAsync(BuildUsageText(GetProgramName())).ConfigureAwait(false);
            return ExitUsage;
        }

        if (showHelp)
        {
            await Console.Out.WriteLineAsync(BuildUsageText(GetProgramName())).ConfigureAwait(false);
            return ExitOk;
        }

        string homeDir = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        string configPath = ResolveConfigPath(configOption, homeDir);

        AdapterConfig initialConfig;
        try
        {
            initialConfig = AdapterConfigLoader.Load(configPath, homeDir);
        }
        catch (Exception ex) when (ex is InvalidDataException or IOException or UnauthorizedAccessException)
        {
            await Console.Error.WriteLineAsync($"ERROR: failed to load configuration: {ex.Message}").ConfigureAwait(false);
            return ExitFailed;
        }

        using HostRuntime runtime = new(initialConfig, configPath, homeDir);
        return await runtime.RunAsync().ConfigureAwait(false);
    }

    private static string GetProgramName()
    {
        string? processPath = Environment.ProcessPath;
        if (!string.IsNullOrWhiteSpace(processPath))
        {
            string exeName = Path.GetFileName(processPath);
            if (!string.IsNullOrWhiteSpace(exeName))
            {
                return exeName;
            }
        }

        string[] cmdArgs = Environment.GetCommandLineArgs();
        string raw = cmdArgs.Length > 0 ? cmdArgs[0] : string.Empty;
        string fileName = Path.GetFileName(raw);
        return string.IsNullOrWhiteSpace(fileName) ? "WindowsAdapter.Host" : fileName;
    }

    private static string BuildUsageText(string programName)
    {
        return string.Join(
            Environment.NewLine,
            [
                $"Usage: {programName} [--config PATH] [--help]",
                string.Empty,
                "Listensmith Windows SMTC adapter foreground host.",
                string.Empty,
                "Options:",
                $"  --config PATH  Path to windows.json config file (default: {DefaultConfigDisplay})",
                "  --help         Show this help message and exit",
                string.Empty,
                "Prerequisites:",
                "  - Windows 10 2004+ (build 19041) or Windows 11 desktop session with SMTC.",
                "  - Shared Listensmith bearer token file (default: ~/.config/listensmith/token).",
                "  - Listensmith store and relay services reachable at configured URLs.",
            ]);
    }

    private static bool TryParseArgs(
        string[] args,
        out string? configPath,
        out bool showHelp,
        out string? error)
    {
        configPath = null;
        showHelp = false;
        error = null;

        for (int i = 0; i < args.Length; i++)
        {
            string arg = args[i];
            if (string.Equals(arg, "--help", StringComparison.Ordinal)
                || string.Equals(arg, "-h", StringComparison.Ordinal))
            {
                showHelp = true;
                return true;
            }

            if (string.Equals(arg, "--config", StringComparison.Ordinal))
            {
                if (i + 1 >= args.Length || string.IsNullOrWhiteSpace(args[i + 1]))
                {
                    error = "--config requires a path value.";
                    return false;
                }

                configPath = args[++i];
                continue;
            }

            error = $"unknown argument '{arg}'.";
            return false;
        }

        return true;
    }

    private static string ResolveConfigPath(string? configOption, string homeDir)
    {
        if (string.IsNullOrWhiteSpace(configOption)
            || string.Equals(configOption, DefaultConfigDisplay, StringComparison.Ordinal))
        {
            return Path.Combine(homeDir, ".config", "listensmith", "windows.json");
        }

        if (configOption.StartsWith("~/", StringComparison.Ordinal)
            || configOption.StartsWith("~\\", StringComparison.Ordinal))
        {
            return Path.Combine(homeDir, configOption[2..]);
        }

        return configOption;
    }
}
