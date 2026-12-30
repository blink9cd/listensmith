using System;
using System.ComponentModel;
using System.Globalization;
using System.IO;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Media;
using TrayKit.Core;

namespace TrayKit.Shell;

/// <summary>
/// WPF application entry point for the shared Windows tray shell.
/// </summary>
internal sealed partial class App : Application, IDisposable
{
    private const int ExitOpened = 0;
    private const int ExitNotOpened = 1;
    private const int ExitUsageOrError = 2;
    private const int MakeIcoArgCount = 4;
    private const string MakeIcoFlag = "--make-ico";
    private const int PageAppMinArgCount = 3;
    private const string PageAppFlag = "--page-app";
    private const string IconFlag = "--icon";
    private const string FocusJobFlag = "--focus-job";
    private const int MaxDisplayNameLength = 200;

    // Stands in for the display name when there are no settings to trust for it.
    private const string UnknownTrayName = "The tray";

    // The command bounds its own steps: up to eight schtasks calls and waits of 30 seconds each. This
    // is longer than all of them together, so it ends only a command that hangs, never a slow start.
    private static readonly TimeSpan OpenTimeout = TimeSpan.FromMinutes(5);

    private TrayIcon? trayIcon;
    private PageAppWindow? standalonePageAppWindow;
    private PageAppInstanceServer? pageAppInstanceServer;

    /// <inheritdoc />
    public void Dispose()
    {
        pageAppInstanceServer?.Dispose();
        pageAppInstanceServer = null;
        standalonePageAppWindow?.ForceClose();
        standalonePageAppWindow = null;
        trayIcon?.Dispose();
        trayIcon = null;
    }

    /// <inheritdoc />
    protected override void OnStartup(StartupEventArgs e)
    {
        ArgumentNullException.ThrowIfNull(e);
        base.OnStartup(e);

        if (e.Args.Length >= 1 && string.Equals(e.Args[0], MakeIcoFlag, StringComparison.Ordinal))
        {
            RunMakeIco(e.Args);
            return;
        }

        if (e.Args.Length >= 1 && string.Equals(e.Args[0], PageAppFlag, StringComparison.Ordinal))
        {
            RunPageApp(e.Args);
            return;
        }

        if (OpenRequest.SettingsToOpen(e.Args) is string openPath)
        {
            OpenThenExit(openPath);
            return;
        }

        // The scheduled start repeats every few minutes, so a tray its user quit must leave again
        // before it draws an icon. Exit code 0 keeps the scheduled task's last result healthy.
        string? settingsPath = TrayIcon.FindSettingsPath(e.Args);
        if (ClosedFile.KeepsClosed(settingsPath))
        {
            Shutdown(0);
            return;
        }

        trayIcon = new TrayIcon(settingsPath, Shutdown);
    }

    /// <inheritdoc />
    protected override void OnExit(ExitEventArgs e)
    {
        Dispose();
        base.OnExit(e);
    }

    private static TraySettings? ReadSettingsToOpen(string settingsPath) =>
        OpenRequest.NamesOneFile(settingsPath) ? SettingsFile.Read(settingsPath).Value : null;

    private static async Task<bool> TryStartTaskAsync(TraySettings settings)
    {
        try
        {
            return await CommandRunner.RunAsync(
                settings.Python,
                [settings.Command, "--mode", "enable"],
                OpenTimeout).ConfigureAwait(true);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or InvalidOperationException or Win32Exception or AggregateException)
        {
            // Stopping a timed-out command's process tree reports its failures as an AggregateException.
            return false;
        }
    }

    private static bool TryParsePageAppArgs(
        string[] args,
        out string settingsPath,
        out string webRoot,
        out string? iconPath,
        out string? focusJobId)
    {
        settingsPath = string.Empty;
        webRoot = string.Empty;
        iconPath = null;
        focusJobId = null;

        if (args.Length < PageAppMinArgCount)
        {
            return false;
        }

        settingsPath = args[1];
        webRoot = args[2];

        for (int i = PageAppMinArgCount; i < args.Length; i += 2)
        {
            if (i + 1 >= args.Length)
            {
                return false;
            }

            string flag = args[i];
            string value = args[i + 1];
            if (string.Equals(flag, IconFlag, StringComparison.Ordinal) && iconPath is null)
            {
                iconPath = value;
            }
            else if (string.Equals(flag, FocusJobFlag, StringComparison.Ordinal)
                && focusJobId is null
                && !string.IsNullOrWhiteSpace(value))
            {
                focusJobId = value;
            }
            else
            {
                return false;
            }
        }

        return true;
    }

    private void RunMakeIco(string[] args)
    {
        if (args.Length != MakeIcoArgCount)
        {
            Console.Error.WriteLine("ERROR: Usage: --make-ico <small.svg> <large.svg> <out.ico>");
            Shutdown(ExitUsageOrError);
            return;
        }

        Result<bool> result = IconBundleBuilder.WriteIco(args[1], args[2], args[3]);
        if (result.IsSuccess)
        {
            Shutdown(ExitOpened);
            return;
        }

        Console.Error.WriteLine("ERROR: " + (result.Error ?? "Failed to build ICO."));
        Shutdown(ExitUsageOrError);
    }

    private void RunPageApp(string[] args)
    {
        if (!TryParsePageAppArgs(args, out string settingsPath, out string webRoot, out string? iconPath, out string? focusJobId))
        {
            Console.Error.WriteLine("ERROR: Usage: --page-app <page-app.json> <web_root> [--icon <svg_path>] [--focus-job <job_id>]");
            Shutdown(ExitUsageOrError);
            return;
        }

        if (focusJobId is not null)
        {
            try
            {
                _ = PageAppSingleInstance.SerializeFocus(focusJobId);
            }
            catch (ArgumentException ex)
            {
                Console.Error.WriteLine("ERROR: " + ex.Message);
                Shutdown(ExitUsageOrError);
                return;
            }
        }

        Result<PageAppSettings> result = PageAppWindow.ReadSettingsFile(settingsPath);
        if (!result.IsSuccess || result.Value is null)
        {
            Console.Error.WriteLine("ERROR: " + (result.Error ?? "Failed to read page-app.json."));
            Shutdown(ExitUsageOrError);
            return;
        }

        if (string.IsNullOrWhiteSpace(webRoot) || !Directory.Exists(webRoot))
        {
            Console.Error.WriteLine("ERROR: Web root directory does not exist.");
            Shutdown(ExitUsageOrError);
            return;
        }

        pageAppInstanceServer = PageAppInstanceServer.TryAcquireOrNotify(settingsPath, focusJobId);
        if (pageAppInstanceServer is null)
        {
            Shutdown(ExitOpened);
            return;
        }

        ImageSource? windowIcon = iconPath is not null
            && SvgIconRenderer.RenderWindowIcon(iconPath) is { IsSuccess: true, Value: ImageSource img }
            ? img
            : null;

        PageAppWindow window = new PageAppWindow(result.Value, webRoot, allowClose: true, windowIcon: windowIcon);
        window.Closed += (_, _) =>
        {
            pageAppInstanceServer?.Dispose();
            pageAppInstanceServer = null;
            standalonePageAppWindow = null;
            Shutdown(ExitOpened);
        };
        standalonePageAppWindow = window;

        pageAppInstanceServer.StartListening(jobId =>
        {
            _ = Dispatcher.BeginInvoke(() =>
            {
                if (standalonePageAppWindow is null)
                {
                    return;
                }

                standalonePageAppWindow.ShowOrFocus();
                if (!string.IsNullOrEmpty(jobId))
                {
                    _ = standalonePageAppWindow.SendEventAsync(PageAppBridgeEvents.SerializeFocusJobEvent(jobId));
                }
            });
        });

        window.ShowOrFocus();
        if (!string.IsNullOrEmpty(focusJobId))
        {
            _ = window.SendEventAsync(PageAppBridgeEvents.SerializeFocusJobEvent(focusJobId));
        }
    }

    // Task Scheduler starts the tray, so this process never draws an icon and there is only ever one
    // copy. It has no window either, so only the finally keeps an unforeseen failure from leaving it
    // running unseen.
    private async void OpenThenExit(string settingsPath)
    {
        int exitCode = ExitNotOpened;
        try
        {
            TraySettings? settings = ReadSettingsToOpen(settingsPath);
            if (settings is not null && await TryStartTaskAsync(settings).ConfigureAwait(true))
            {
                exitCode = ExitOpened;
                return;
            }

            string safeName = settings is null
                ? UnknownTrayName
                : DisplayTextSanitizer.Sanitize(settings.DisplayName, MaxDisplayNameLength);
            MessageBox.Show(
                string.Format(CultureInfo.InvariantCulture, "{0} could not be opened.", safeName),
                safeName,
                MessageBoxButton.OK,
                MessageBoxImage.Error);
        }
        finally
        {
            Shutdown(exitCode);
        }
    }
}
