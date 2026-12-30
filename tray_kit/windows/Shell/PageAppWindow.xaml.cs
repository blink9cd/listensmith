using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.IO;
using System.Runtime.InteropServices;
using System.Security;
using System.Text.Json;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Media;
using Microsoft.Web.WebView2.Core;
using TrayKit.Core;

namespace TrayKit.Shell;

/// <summary>
/// WPF window hosting a WebView2 interactive page app with a virtual host mapping,
/// native action handler, and single-flight backend runner.
/// </summary>
internal sealed partial class PageAppWindow : Window
{
    private const string VirtualOriginPrefix = "https://page-app.local/";
    private const string EntryPageUri = "https://page-app.local/index.html";
    private const string SettingsFragment = "#settings";
    private const int MaxTitleLength = 120;
    private const int MaxNoticeLength = 300;
    private const string MissingRuntimeMessage =
        "Microsoft Edge WebView2 Runtime is not installed. Install it to open this app.";

    private const string InitErrorMessage =
        "WebView2 could not initialize its profile folder. Check folder permissions and try again.";

    private readonly PageAppSettings settings;
    private readonly string webRoot;
    private readonly string userDataFolder;
    private readonly ImageSource? windowIcon;
    private readonly bool isSettingsPeer;
    private readonly List<string> pendingEvents = new List<string>();
    private readonly PageAppBackendRunner backendRunner;
    private readonly PageAppNativeHandler nativeHandler;

    private string entryUri;
    private PageAppWindow? peerWindow;
    private bool allowClose;
    private bool closed;
    private bool webViewReady;
    private bool navigationCompleted;
    private Task<bool>? initTask;

    /// <summary>
    /// Initializes a new instance of the <see cref="PageAppWindow"/> class.
    /// </summary>
    /// <param name="settings">Validated <c>page-app.json</c> settings.</param>
    /// <param name="webRoot">Absolute local directory containing the app's web assets.</param>
    /// <param name="allowClose"><see langword="true"/> to allow closing the window (standalone mode); <see langword="false"/> to hide on user close (tray mode).</param>
    /// <param name="windowIcon">Optional window icon.</param>
    /// <param name="startFragment">Optional URL fragment appended to the entry page URI (for example <c>#settings</c>).</param>
    /// <param name="peerWindow">Optional parent peer window when this instance is a settings peer.</param>
    public PageAppWindow(
        PageAppSettings settings,
        string webRoot,
        bool allowClose,
        ImageSource? windowIcon = null,
        string startFragment = "",
        PageAppWindow? peerWindow = null)
    {
        ArgumentNullException.ThrowIfNull(settings);
        ArgumentNullException.ThrowIfNull(webRoot);

        this.settings = settings;
        this.webRoot = webRoot;
        this.allowClose = allowClose;
        this.windowIcon = windowIcon;
        this.peerWindow = peerWindow;
        isSettingsPeer = peerWindow is not null;
        entryUri = EntryPageUri + (startFragment ?? string.Empty);
        userDataFolder = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "TrayKit",
            "WebView2",
            "page-app-" + settings.Name);
        backendRunner = new PageAppBackendRunner(settings);
        nativeHandler = new PageAppNativeHandler(this, settings, backendRunner, OpenSettingsWindow, SyncPeerWindow);

        InitializeComponent();
        Title = DisplayTextSanitizer.Sanitize(settings.DisplayName, MaxTitleLength);
        if (windowIcon is not null)
        {
            Icon = windowIcon;
        }
    }

    /// <summary>
    /// Opens and validates a <c>page-app.json</c> file on disk, refusing symlinks and non-regular files.
    /// </summary>
    /// <param name="settingsPath">Path to <c>page-app.json</c>.</param>
    /// <returns>A <see cref="Result{T}"/> containing the parsed settings or a failure reason.</returns>
    public static Result<PageAppSettings> ReadSettingsFile(string? settingsPath)
    {
        using NativeFileOpener.OpenedFile opened = NativeFileOpener.OpenForRead(settingsPath);
        if (!opened.Facts.Exists
            || !opened.Facts.IsRegularFile
            || opened.Facts.IsReparsePoint
            || opened.Stream is null)
        {
            return new Result<PageAppSettings>(null, "Page app settings file could not be read.");
        }

        try
        {
            return PageAppSettingsReader.Read(opened.Stream, opened.Stream.Length);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException or SecurityException)
        {
            return new Result<PageAppSettings>(null, "Page app settings file could not be read.");
        }
    }

    /// <summary>
    /// Shows, restores, and focuses the window, initializing WebView2 on first presentation and
    /// optionally navigating to <paramref name="fragment"/>.
    /// </summary>
    /// <param name="fragment">Optional URL fragment (for example <c>#settings</c> or <c>#doctor</c>) to navigate to.</param>
    public async void ShowOrFocus(string? fragment = null)
    {
        if (closed)
        {
            return;
        }

        try
        {
            Show();
            if (WindowState == WindowState.Minimized)
            {
                WindowState = WindowState.Normal;
            }

            Activate();

            if (!string.IsNullOrEmpty(fragment))
            {
                string normalized = fragment.StartsWith('#') ? fragment : "#" + fragment;
                entryUri = EntryPageUri + normalized;
                if (webViewReady && WebView.CoreWebView2 is not null)
                {
                    WebView.CoreWebView2.Navigate(entryUri);
                }
            }

            if (!webViewReady)
            {
                await EnsureWebViewReadyAsync().ConfigureAwait(true);
            }
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException or SecurityException or COMException or InvalidOperationException)
        {
            ShowNotice("Page app could not be opened.");
        }
    }

    /// <summary>
    /// Closes the window unconditionally, bypassing tray hide-on-close behavior.
    /// </summary>
    public void ForceClose()
    {
        allowClose = true;
        if (!closed)
        {
            Close();
        }
    }

    /// <summary>
    /// Opens or focuses the settings peer window and delivers a settings menu event once ready.
    /// </summary>
    /// <param name="target">Optional settings section target, or <see langword="null"/>.</param>
    public void OpenSettingsWindow(string? target)
    {
        if (closed)
        {
            return;
        }

        PageAppWindow targetWindow;
        if (isSettingsPeer)
        {
            targetWindow = this;
        }
        else
        {
            if (peerWindow is null || peerWindow.closed)
            {
                peerWindow = new PageAppWindow(
                    settings,
                    webRoot,
                    allowClose: false,
                    windowIcon: windowIcon,
                    startFragment: SettingsFragment,
                    peerWindow: this);
            }

            targetWindow = peerWindow;
        }

        targetWindow.ShowOrFocus();
        _ = targetWindow.SendEventAsync(PageAppBridgeEvents.SerializeMenuSettingsEvent(target));
    }

    /// <summary>
    /// Forwards a <c>window-sync</c> event with <paramref name="stateRawJson"/> to the peer window.
    /// </summary>
    /// <param name="stateRawJson">Validated raw JSON object string representing the shared state.</param>
    public void SyncPeerWindow(string stateRawJson)
    {
        ArgumentNullException.ThrowIfNull(stateRawJson);
        if (closed || peerWindow is null || peerWindow.closed)
        {
            return;
        }

        _ = peerWindow.SendEventAsync(PageAppBridgeEvents.SerializeWindowSyncEvent(stateRawJson));
    }

    /// <summary>
    /// Delivers a host event JSON payload to the web view, queuing it until WebView2 navigation completes.
    /// </summary>
    /// <param name="eventJson">Serialized JSON event payload.</param>
    /// <returns>A task representing the asynchronous delivery.</returns>
    public async Task SendEventAsync(string eventJson)
    {
        ArgumentNullException.ThrowIfNull(eventJson);
        if (closed)
        {
            return;
        }

        if (!webViewReady || !navigationCompleted)
        {
            if (pendingEvents.Count >= 64)
            {
                pendingEvents.RemoveAt(0);
            }

            pendingEvents.Add(eventJson);
            return;
        }

        await SendReplyAsync(eventJson).ConfigureAwait(true);
    }

    /// <inheritdoc />
    protected override void OnClosing(CancelEventArgs e)
    {
        ArgumentNullException.ThrowIfNull(e);
        if (!allowClose)
        {
            e.Cancel = true;
            Hide();
            return;
        }

        base.OnClosing(e);
    }

    /// <inheritdoc />
    protected override void OnClosed(EventArgs e)
    {
        closed = true;
        pendingEvents.Clear();
        backendRunner.CloseAndCancelActive();

        if (!isSettingsPeer && peerWindow is not null && !peerWindow.closed)
        {
            peerWindow.ForceClose();
            peerWindow = null;
        }

        if (WebView.CoreWebView2 is not null)
        {
            WebView.CoreWebView2.WebMessageReceived -= OnWebMessageReceived;
            WebView.CoreWebView2.NavigationStarting -= OnNavigationStarting;
            WebView.CoreWebView2.NavigationCompleted -= OnNavigationCompleted;
            WebView.CoreWebView2.FrameNavigationStarting -= OnFrameNavigationStarting;
            WebView.CoreWebView2.NewWindowRequested -= OnNewWindowRequested;
            WebView.CoreWebView2.DownloadStarting -= OnDownloadStarting;
        }

        WebView.Dispose();
        base.OnClosed(e);
    }

    private static bool IsAllowedVirtualUri(string? uri) =>
        !string.IsNullOrEmpty(uri)
        && uri.StartsWith(VirtualOriginPrefix, StringComparison.OrdinalIgnoreCase);

    private static void OnNavigationStarting(object? sender, CoreWebView2NavigationStartingEventArgs e) =>
        e.Cancel = !IsAllowedVirtualUri(e.Uri);

    private static void OnFrameNavigationStarting(object? sender, CoreWebView2NavigationStartingEventArgs e) =>
        e.Cancel = !IsAllowedVirtualUri(e.Uri);

    private static void OnNewWindowRequested(object? sender, CoreWebView2NewWindowRequestedEventArgs e) =>
        e.Handled = true;

    private static void OnDownloadStarting(object? sender, CoreWebView2DownloadStartingEventArgs e) =>
        e.Cancel = true;

    private Task<bool> EnsureWebViewReadyAsync() =>
        webViewReady ? Task.FromResult(true) : (initTask ??= InitializeWebViewCoreAsync());

    private async Task<bool> InitializeWebViewCoreAsync()
    {
        try
        {
            string fullWebRoot = Path.GetFullPath(webRoot);
            if (!Directory.Exists(fullWebRoot)
                || NativeFileOpener.HasReparsePointInPath(fullWebRoot)
                || PageAppAssetResponder.HasReparsePointUnder(fullWebRoot)
                || !File.Exists(Path.Combine(fullWebRoot, "index.html")))
            {
                ShowNotice("Web assets directory is missing or invalid.");
                initTask = null;
                return false;
            }

            if (NativeFileOpener.HasReparsePointInPath(userDataFolder))
            {
                ShowNotice(InitErrorMessage);
                initTask = null;
                return false;
            }

            Directory.CreateDirectory(userDataFolder);
            CoreWebView2Environment environment =
                await CoreWebView2Environment.CreateAsync(userDataFolder: userDataFolder).ConfigureAwait(true);
            await WebView.EnsureCoreWebView2Async(environment).ConfigureAwait(true);

            if (closed)
            {
                return false;
            }

            CoreWebView2 core = WebView.CoreWebView2;
            core.AddWebResourceRequestedFilter(VirtualOriginPrefix + "*", CoreWebView2WebResourceContext.All);
            core.WebResourceRequested += (s, args) =>
                PageAppAssetResponder.HandleWebResourceRequested(core, fullWebRoot, VirtualOriginPrefix, args);
            await core.AddScriptToExecuteOnDocumentCreatedAsync(PageAppBridgeEvents.BridgeShimScript).ConfigureAwait(true);

            core.WebMessageReceived += OnWebMessageReceived;
            core.NavigationStarting += OnNavigationStarting;
            core.NavigationCompleted += OnNavigationCompleted;
            core.FrameNavigationStarting += OnFrameNavigationStarting;
            core.NewWindowRequested += OnNewWindowRequested;
            core.DownloadStarting += OnDownloadStarting;

            webViewReady = true;
            NoticeBanner.Visibility = Visibility.Collapsed;
            WebView.Visibility = Visibility.Visible;
            core.Navigate(entryUri);
            return true;
        }
        catch (WebView2RuntimeNotFoundException)
        {
            ShowNotice(MissingRuntimeMessage);
            initTask = null;
            return false;
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException or SecurityException or COMException or InvalidOperationException)
        {
            ShowNotice(InitErrorMessage);
            initTask = null;
            return false;
        }
    }

    private async void OnNavigationCompleted(object? sender, CoreWebView2NavigationCompletedEventArgs e)
    {
        if (closed || !e.IsSuccess)
        {
            return;
        }

        navigationCompleted = true;
        if (pendingEvents.Count == 0)
        {
            return;
        }

        string[] queued = pendingEvents.ToArray();
        pendingEvents.Clear();
        foreach (string eventJson in queued)
        {
            await SendReplyAsync(eventJson).ConfigureAwait(true);
        }
    }

    private async void OnWebMessageReceived(object? sender, CoreWebView2WebMessageReceivedEventArgs e)
    {
        if (closed || !IsAllowedVirtualUri(e.Source))
        {
            return;
        }

        string? messageId = null;
        try
        {
            if (PageAppBridgeEvents.IsDropFilesMessage(e.WebMessageAsJson))
            {
                await SendReplyAsync(PageAppBridgeEvents.BuildDropEvent(e.AdditionalObjects)).ConfigureAwait(true);
                return;
            }

            string rawJson;
            try
            {
                rawJson = e.TryGetWebMessageAsString();
            }
            catch (ArgumentException)
            {
                await SendReplyAsync(PageAppReplyShaper.Error(null, "bad-message", "Bridge message must be a JSON string."))
                    .ConfigureAwait(true);
                return;
            }

            Result<PageAppMessage> parsed = PageAppMessage.Parse(rawJson);
            if (!parsed.IsSuccess || parsed.Value is null)
            {
                await SendReplyAsync(PageAppReplyShaper.Error(null, "bad-message", parsed.Error ?? "Invalid bridge message."))
                    .ConfigureAwait(true);
                return;
            }

            PageAppMessage message = parsed.Value;
            messageId = message.Id;
            if (PageAppMessage.IsNativeAction(message.Action))
            {
                string nativeReply = await nativeHandler.HandleAsync(message).ConfigureAwait(true);
                await SendReplyAsync(nativeReply).ConfigureAwait(true);
                return;
            }

            if (!settings.Actions.TryGetValue(message.Action, out PageAppActionSpec? spec))
            {
                await SendReplyAsync(PageAppReplyShaper.Error(message.Id, "unknown-action", "Unknown action."))
                    .ConfigureAwait(true);
                return;
            }

            if (backendRunner.IsBusy)
            {
                await SendReplyAsync(PageAppReplyShaper.Error(message.Id, "busy", "Another action is already running."))
                    .ConfigureAwait(true);
                return;
            }

            string backendReply = await backendRunner.RunAsync(message.Id, spec, message.RequestJson).ConfigureAwait(true);
            await SendReplyAsync(backendReply).ConfigureAwait(true);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException or SecurityException or COMException or InvalidOperationException or Win32Exception or ObjectDisposedException or JsonException)
        {
            if (!closed)
            {
                await SendReplyAsync(PageAppReplyShaper.Error(messageId, "native", "An unexpected host error occurred."))
                    .ConfigureAwait(true);
            }
        }
    }

    private async Task SendReplyAsync(string replyJson)
    {
        if (closed || WebView.CoreWebView2 is null || !IsLoaded)
        {
            return;
        }

        try
        {
            string serialized = JsonSerializer.Serialize(replyJson);
            string script = "window.pageApp && window.pageApp.receive(" + serialized + ");";
            await WebView.CoreWebView2.ExecuteScriptAsync(script).ConfigureAwait(true);
        }
        catch (Exception ex) when (ex is COMException or InvalidOperationException or ObjectDisposedException)
        {
            // Window or WebView2 closed while delivering the reply.
        }
    }

    private void ShowNotice(string message)
    {
        WebView.Visibility = Visibility.Collapsed;
        NoticeText.Text = DisplayTextSanitizer.Sanitize(message, MaxNoticeLength);
        NoticeBanner.Visibility = Visibility.Visible;
    }
}
