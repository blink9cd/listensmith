using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Threading;
using H.NotifyIcon;
using H.NotifyIcon.Core;
using TrayKit.Core;

namespace TrayKit.Shell;

/// <summary>
/// Coordinates the Windows system tray icon, context menu, file watcher, staleness timer,
/// acknowledgments, declarative actions, login toggle, and WebView2 flyout.
/// </summary>
internal sealed class TrayIcon : IDisposable
{
    private const string FallbackAppName = "TrayKit";
    private const int MaxMenuTextLength = 200;
    private const int MaxTooltipLength = 128;
    private const long MaxCheckFileBytes = 64 * 1024;
    private static readonly TimeSpan RefreshInterval = TimeSpan.FromMinutes(1);

    private readonly string? settingsPath;
    private readonly Action shutdown;
    private readonly TaskbarIcon taskbarIcon;
    private readonly ContextMenu menu = new ContextMenu();
    private readonly DispatcherTimer timer = new DispatcherTimer { Interval = RefreshInterval };
    private readonly TrayFileWatcher fileWatcher;
    private readonly TrayActionController actionController = new TrayActionController();
    private readonly TrayMenuBuilder.Callbacks menuCallbacks;
    private readonly Dictionary<string, PageAppWindow> pageAppWindows = new Dictionary<string, PageAppWindow>(StringComparer.OrdinalIgnoreCase);
    private readonly TrayIconCache trayIconCache = new TrayIconCache();
    private readonly string userDataBaseFolder;

    private string userDataFolder;
    private IReadOnlyList<string> allowedPageRoots = [];
    private TraySettings? settings;
    private AcknowledgmentStore acknowledgments = AcknowledgmentStore.Empty;
    private TraySummary? lastRawSummary;
    private bool lastReadable;
    private ImageSource? windowIcon;
    private FlyoutWindow? flyoutWindow;
    private AboutWindow? aboutWindow;
    private bool loginEnabled = true;
    private bool loginToggleBusy;
    private bool disposed;

    /// <summary>
    /// Initializes a new instance of the <see cref="TrayIcon"/> class and loads settings from
    /// <paramref name="settingsPath"/>.
    /// </summary>
    /// <param name="settingsPath">The <c>--settings</c> path, or <see langword="null"/> when none was given.</param>
    /// <param name="shutdown">Callback invoked when the user quits or disables start at login.</param>
    public TrayIcon(string? settingsPath, Action shutdown)
    {
        ArgumentNullException.ThrowIfNull(shutdown);

        this.settingsPath = settingsPath;
        this.shutdown = shutdown;
        userDataBaseFolder = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            FallbackAppName,
            "WebView2");
        userDataFolder = userDataBaseFolder;

        fileWatcher = new TrayFileWatcher(RefreshTray);
        menuCallbacks = new TrayMenuBuilder.Callbacks(
            row => UpdateAcknowledgments(acknowledgments.Acknowledge(row)),
            () => UpdateAcknowledgments(lastRawSummary is null ? acknowledgments : acknowledgments.AcknowledgeAll(lastRawSummary.Rows)),
            key => UpdateAcknowledgments(acknowledgments.Undo(key)),
            () => UpdateAcknowledgments(acknowledgments.UndoAll()),
            OpenPage,
            OnRunAction,
            OnOpenAction,
            OnOpenPageApp,
            OnLoginToggleClicked,
            ShowAbout,
            Quit);

        taskbarIcon = new TaskbarIcon
        {
            ContextMenu = menu,
            MenuActivation = PopupActivationMode.LeftOrRightClick,
            NoLeftClickDelay = true,
        };
        taskbarIcon.TrayLeftMouseUp += OnTrayLeftMouseUp;
        timer.Tick += OnTimerTick;
        LoadSettings();

        // ForceCreate materializes the tray icon without an open WPF window; disabling efficiency
        // mode prevents Windows from throttling the dispatcher timer and watcher callbacks.
        taskbarIcon.ForceCreate(enablesEfficiencyMode: false);
    }

    /// <inheritdoc />
    public void Dispose()
    {
        if (disposed)
        {
            return;
        }

        disposed = true;
        timer.Stop();
        timer.Tick -= OnTimerTick;
        fileWatcher.Dispose();
        flyoutWindow?.Close();
        aboutWindow?.Close();
        aboutWindow = null;
        foreach (PageAppWindow window in pageAppWindows.Values.ToArray())
        {
            window.ForceClose();
        }

        pageAppWindows.Clear();
        taskbarIcon.TrayLeftMouseUp -= OnTrayLeftMouseUp;
        taskbarIcon.Dispose();
        trayIconCache.Reset(null);
    }

    /// <summary>
    /// Finds the value of <c>--settings</c>.
    /// </summary>
    /// <param name="args">Command-line arguments passed to the process.</param>
    /// <returns>The path, or <see langword="null"/> when none was given.</returns>
    internal static string? FindSettingsPath(string[] args)
    {
        for (int i = 0; i < args.Length - 1; i++)
        {
            if (string.Equals(args[i], OpenRequest.SettingsFlag, StringComparison.Ordinal))
            {
                return args[i + 1];
            }
        }

        return null;
    }

    private static List<string> BuildAllowedPageRoots(TraySettings activeSettings) =>
        activeSettings.Pages
            .Select(page => Path.GetDirectoryName(page.Path))
            .Where(directory => !string.IsNullOrEmpty(directory))
            .Select(directory => directory!)
            .ToList();

    private static bool? ReadActionCheckState(TrayAction action)
    {
        if (string.IsNullOrWhiteSpace(action.CheckFile) || string.IsNullOrWhiteSpace(action.CheckKey))
        {
            return null;
        }

        using NativeFileOpener.OpenedFile opened = NativeFileOpener.OpenForRead(action.CheckFile);
        if (!opened.Facts.Exists
            || !opened.Facts.IsRegularFile
            || opened.Facts.IsReparsePoint
            || opened.Facts.Length > MaxCheckFileBytes
            || opened.Stream is null)
        {
            return true;
        }

        try
        {
            using JsonDocument doc = JsonDocument.Parse(opened.Stream);
            if (doc.RootElement.ValueKind == JsonValueKind.Object
                && doc.RootElement.TryGetProperty(action.CheckKey, out JsonElement value))
            {
                if (value.ValueKind == JsonValueKind.True)
                {
                    return true;
                }

                if (value.ValueKind == JsonValueKind.False)
                {
                    return false;
                }
            }
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException or SecurityException or JsonException)
        {
            return true;
        }

        return true;
    }

    private void LoadSettings()
    {
        trayIconCache.Reset(null);
        windowIcon = null;
        actionController.ClearErrors();
        acknowledgments = AcknowledgmentFile.Read(settingsPath);

        Result<TraySettings> result = SettingsFile.Read(settingsPath);
        if (!result.IsSuccess || result.Value is null)
        {
            settings = null;
            taskbarIcon.MenuActivation = PopupActivationMode.LeftOrRightClick;
            allowedPageRoots = [];
            lastRawSummary = new TraySummary(1, Light.Unknown, [new TrayRow(Light.Unknown, SettingsFile.InvalidText, true)], false);
            lastReadable = false;
            Render(FallbackAppName, lastRawSummary, readable: false, actionsEnabled: false);
            return;
        }

        settings = result.Value;
        taskbarIcon.MenuActivation = string.IsNullOrEmpty(settings.LeftClickAction)
            ? PopupActivationMode.LeftOrRightClick
            : PopupActivationMode.RightClick;
        trayIconCache.Reset(settings.IconSmall is null ? null : SvgIconRenderer.RenderAllTrayIconBytes(settings.IconSmall));
        string? iconPath = settings.IconLarge ?? settings.IconSmall;
        windowIcon = iconPath is not null && SvgIconRenderer.RenderWindowIcon(iconPath) is { IsSuccess: true, Value: ImageSource img } ? img : null;
        userDataFolder = Path.Combine(userDataBaseFolder, settings.LoginJob);
        allowedPageRoots = BuildAllowedPageRoots(settings);
        fileWatcher.ResetAndWatch(settings.TrayFile);
        timer.Start();
        RefreshTray();
    }

    private void ApplyTrayIcon(Light light)
    {
        if (!trayIconCache.TrySelect(light, out byte[]? icoBytes))
        {
            return;
        }

        if (icoBytes is not null)
        {
            taskbarIcon.Icon = SvgIconRenderer.DecodeIcon(icoBytes);
        }
        else
        {
            taskbarIcon.IconSource = Application.Current.TryFindResource("LightIcon." + light.ToString()) as ImageSource;
        }
    }

    private void OnTimerTick(object? sender, EventArgs e)
    {
        if (settings is not null && !fileWatcher.IsWatching)
        {
            fileWatcher.StartWatching(settings.TrayFile);
        }

        RefreshTray();
    }

    private void RefreshTray()
    {
        if (disposed || settings is null)
        {
            return;
        }

        (TraySummary rawSummary, bool readable) = TrayFileWatcher.ReadTraySummary(settings);
        AcknowledgmentStore reconciled = acknowledgments.Reconcile(rawSummary.Rows, readable);
        if (!reconciled.ContentEquals(acknowledgments))
        {
            acknowledgments = reconciled;
            AcknowledgmentFile.Write(settingsPath, acknowledgments);
        }

        lastRawSummary = rawSummary;
        lastReadable = readable;
        Render(settings.DisplayName, rawSummary, readable, actionsEnabled: true);
    }

    private void RenderCurrent()
    {
        if (!disposed && settings is not null && lastRawSummary is not null)
        {
            Render(settings.DisplayName, lastRawSummary, lastReadable, actionsEnabled: true);
        }
    }

    private void Render(string displayName, TraySummary rawSummary, bool readable, bool actionsEnabled)
    {
        bool canAcknowledge = readable && !rawSummary.Stale;
        ProblemSplit split = ProblemSplit.Evaluate(rawSummary, acknowledgments, canAcknowledge);
        string safeName = DisplayTextSanitizer.Sanitize(displayName, MaxMenuTextLength);
        string speech = DisplayTextSanitizer.Sanitize(BarSpeech.Describe(safeName, split.EffectiveSummary), MaxTooltipLength);
        ApplyTrayIcon(split.EffectiveSummary.Worst);
        taskbarIcon.ToolTipText = speech;

        TrayMenuBuilder.State state = new TrayMenuBuilder.State(
            displayName,
            split,
            canAcknowledge,
            actionsEnabled,
            settings?.Pages ?? [],
            settings?.Actions ?? [],
            actionController,
            ReadActionCheckState,
            loginEnabled,
            loginToggleBusy);
        TrayMenuBuilder.Populate(menu, state, menuCallbacks);
    }

    private void UpdateAcknowledgments(AcknowledgmentStore next)
    {
        if (disposed || next.ContentEquals(acknowledgments))
        {
            return;
        }

        acknowledgments = next;
        AcknowledgmentFile.Write(settingsPath, acknowledgments);
        RenderCurrent();
    }

    private void OnRunAction(int index, TrayAction action)
    {
        if (!disposed && settings is not null)
        {
            _ = actionController.RunCommandAsync(index, settings.Python, action, RenderCurrent, RefreshTray);
        }
    }

    private void OnOpenAction(int index, TrayAction action)
    {
        if (disposed || settings is null)
        {
            return;
        }

        if (action.Kind == TrayActionKind.OpenUrl)
        {
            actionController.OpenUrl(index, action, RenderCurrent);
        }
        else
        {
            actionController.OpenFile(index, action, RenderCurrent);
        }
    }

    private void OnTrayLeftMouseUp(object sender, RoutedEventArgs e)
    {
        if (disposed || settings is null || string.IsNullOrEmpty(settings.LeftClickAction))
        {
            return;
        }

        for (int i = 0; i < settings.Actions.Count; i++)
        {
            TrayAction action = settings.Actions[i];
            if (!string.Equals(action.Name, settings.LeftClickAction, StringComparison.Ordinal))
            {
                continue;
            }

            switch (action.Kind)
            {
                case TrayActionKind.PageApp:
                    OnOpenPageApp(action);
                    break;
                case TrayActionKind.OpenUrl:
                    actionController.OpenUrl(i, action, RenderCurrent);
                    break;
                case TrayActionKind.Open:
                    actionController.OpenFile(i, action, RenderCurrent);
                    break;
                case TrayActionKind.Command:
                    OnRunAction(i, action);
                    break;
            }

            return;
        }
    }

    private void OnOpenPageApp(TrayAction action)
    {
        if (disposed || settings is null || string.IsNullOrWhiteSpace(action.WebRoot))
        {
            return;
        }

        Result<PageAppSettings> result = PageAppWindow.ReadSettingsFile(action.Target);
        if (!result.IsSuccess || result.Value is null)
        {
            string safeTitle = DisplayTextSanitizer.Sanitize(action.Name, MaxMenuTextLength);
            string safeError = DisplayTextSanitizer.Sanitize(
                result.Error ?? "Page app could not be opened.",
                MaxMenuTextLength);
            MessageBox.Show(safeError, safeTitle, MessageBoxButton.OK, MessageBoxImage.Error);
            return;
        }

        PageAppSettings pageAppSettings = result.Value;
        string windowKey = action.Target;
        if (!pageAppWindows.TryGetValue(windowKey, out PageAppWindow? window))
        {
            PageAppWindow created = new PageAppWindow(
                pageAppSettings,
                action.WebRoot,
                allowClose: false,
                windowIcon: windowIcon,
                startFragment: action.Fragment ?? string.Empty);
            created.Closed += (_, _) =>
            {
                if (pageAppWindows.TryGetValue(windowKey, out PageAppWindow? existing)
                    && ReferenceEquals(existing, created))
                {
                    pageAppWindows.Remove(windowKey);
                }
            };
            pageAppWindows[windowKey] = created;
            window = created;
        }

        window.ShowOrFocus(action.Fragment);
    }

    private void ShowAbout()
    {
        if (disposed)
        {
            return;
        }

        if (aboutWindow is null)
        {
            string displayName = settings?.DisplayName ?? FallbackAppName;
            string version = settings?.Version ?? string.Empty;
            AboutWindow created = new AboutWindow(displayName, version, windowIcon);
            created.Closed += (_, _) => aboutWindow = ReferenceEquals(aboutWindow, created) ? null : aboutWindow;
            aboutWindow = created;
            created.Show();
            return;
        }

        if (aboutWindow.WindowState == WindowState.Minimized)
        {
            aboutWindow.WindowState = WindowState.Normal;
        }

        aboutWindow.Activate();
    }

    private void Quit()
    {
        ClosedFile.Write(settingsPath);
        shutdown();
    }

    private void OpenPage(TrayPage page)
    {
        if (flyoutWindow is null)
        {
            FlyoutWindow window = new FlyoutWindow(userDataFolder, allowedPageRoots, windowIcon);
            window.Closed += (_, _) => flyoutWindow = ReferenceEquals(flyoutWindow, window) ? null : flyoutWindow;
            flyoutWindow = window;
        }

        flyoutWindow.ShowPage(page);
    }

    private async void OnLoginToggleClicked(MenuItem loginItem)
    {
        if (disposed || settings is null || loginToggleBusy)
        {
            return;
        }

        bool turnOn = loginItem.IsChecked;
        loginToggleBusy = true;
        loginItem.IsEnabled = false;
        bool succeeded = await TrayActionController.RunLoginToggleAsync(settings.Python, settings.Command, turnOn).ConfigureAwait(true);
        loginToggleBusy = false;
        if (disposed)
        {
            return;
        }

        if (succeeded)
        {
            loginEnabled = turnOn;
            if (!turnOn)
            {
                shutdown();
                return;
            }
        }

        RefreshTray();
    }
}
