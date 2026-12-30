using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Security;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Media;
using Microsoft.Web.WebView2.Core;
using TrayKit.Core;

namespace TrayKit.Shell;

/// <summary>
/// WPF flyout window hosting WebView2 for tool HTML pages, routing all links through
/// <see cref="PageLinkDecision"/>.
/// </summary>
internal sealed partial class FlyoutWindow : Window
{
    private const int MaxTitleLength = 120;
    private const int MaxNoticeLength = 300;
    private const string MissingRuntimeMessage =
        "Microsoft Edge WebView2 Runtime is not installed. Install it to view status pages.";

    private const string InitErrorMessage =
        "WebView2 could not initialize its profile folder. Check folder permissions and try again.";

    private readonly string userDataFolder;
    private readonly IReadOnlyList<string> allowedPageRoots;
    private Task<bool>? initTask;
    private bool webViewReady;
    private Uri? currentUri;
    private string readAccessRoot = string.Empty;

    /// <summary>
    /// Initializes a new instance of the <see cref="FlyoutWindow"/> class.
    /// </summary>
    /// <param name="userDataFolder">Writable per-job WebView2 user data directory under %LOCALAPPDATA%\TrayKit\WebView2.</param>
    /// <param name="allowedPageRoots">Configured page root directories permitted for cross-folder HTML reloads.</param>
    /// <param name="windowIcon">Optional window icon rendered from the tool's SVG icon.</param>
    public FlyoutWindow(
        string userDataFolder,
        IReadOnlyList<string> allowedPageRoots,
        ImageSource? windowIcon = null)
    {
        ArgumentNullException.ThrowIfNull(userDataFolder);
        ArgumentNullException.ThrowIfNull(allowedPageRoots);
        this.userDataFolder = userDataFolder;
        this.allowedPageRoots = allowedPageRoots;
        InitializeComponent();
        if (windowIcon is not null)
        {
            Icon = windowIcon;
        }
    }

    /// <summary>
    /// Shows the window and loads <paramref name="page"/> into WebView2.
    /// </summary>
    /// <param name="page">The page entry selected from the tray menu.</param>
    public async void ShowPage(TrayPage page)
    {
        ArgumentNullException.ThrowIfNull(page);

        try
        {
            Title = DisplayTextSanitizer.Sanitize(page.Name, MaxTitleLength);
            Show();
            Activate();

            if (!PageLinkDecision.IsLocalHtmlFile(page.Path) || !NativeFileOpener.IsRegularLocalFile(page.Path))
            {
                ShowNotice("Page file not found or not a local HTML file: " + page.Path);
                return;
            }

            if (!await EnsureWebViewReadyAsync().ConfigureAwait(true) || !IsLoaded)
            {
                return;
            }

            string fullPath = Path.GetFullPath(page.Path);
            Uri targetUri = new Uri(fullPath);
            readAccessRoot = Path.GetDirectoryName(fullPath) ?? string.Empty;
            currentUri = targetUri;

            NoticeBanner.Visibility = Visibility.Collapsed;
            WebView.Visibility = Visibility.Visible;
            WebView.CoreWebView2.Navigate(targetUri.AbsoluteUri);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException or SecurityException or COMException or InvalidOperationException)
        {
            ShowNotice("Page could not be opened.");
        }
    }

    /// <inheritdoc />
    protected override void OnClosed(EventArgs e)
    {
        if (WebView.CoreWebView2 is not null)
        {
            WebView.CoreWebView2.NavigationStarting -= OnNavigationStarting;
            WebView.CoreWebView2.FrameNavigationStarting -= OnFrameNavigationStarting;
            WebView.CoreWebView2.NewWindowRequested -= OnNewWindowRequested;
            WebView.CoreWebView2.DownloadStarting -= OnDownloadStarting;
        }

        WebView.Dispose();
        base.OnClosed(e);
    }

    private static void OpenExternal(Uri targetUri)
    {
        try
        {
            ProcessStartInfo startInfo = new ProcessStartInfo(targetUri.AbsoluteUri)
            {
                UseShellExecute = true,
            };
            using Process? started = Process.Start(startInfo);
        }
        catch (Win32Exception)
        {
            // No default OS handler is registered for this URI.
        }
        catch (InvalidOperationException)
        {
            // Target URI could not be launched by ShellExecute.
        }
    }

    private Task<bool> EnsureWebViewReadyAsync()
    {
        if (webViewReady)
        {
            return Task.FromResult(true);
        }

        initTask ??= InitializeWebViewCoreAsync();
        return initTask;
    }

    private async Task<bool> InitializeWebViewCoreAsync()
    {
        try
        {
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
            WebView.CoreWebView2.NavigationStarting += OnNavigationStarting;
            WebView.CoreWebView2.FrameNavigationStarting += OnFrameNavigationStarting;
            WebView.CoreWebView2.NewWindowRequested += OnNewWindowRequested;
            WebView.CoreWebView2.DownloadStarting += OnDownloadStarting;
            webViewReady = true;
            return true;
        }
        catch (WebView2RuntimeNotFoundException)
        {
            ShowNotice(MissingRuntimeMessage);
            initTask = null;
            return false;
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or COMException or InvalidOperationException)
        {
            ShowNotice(InitErrorMessage);
            initTask = null;
            return false;
        }
    }

    private void OnNavigationStarting(object? sender, CoreWebView2NavigationStartingEventArgs e)
    {
        if (currentUri is null || !Uri.TryCreate(e.Uri, UriKind.Absolute, out Uri? targetUri))
        {
            e.Cancel = true;
            return;
        }

        LinkAction action = PageLinkDecision.Decide(targetUri, currentUri, readAccessRoot);
        switch (action)
        {
            case LinkAction.InPlace:
                currentUri = targetUri;
                break;
            case LinkAction.ReloadWithAccess:
                e.Cancel = true;
                if (PageLinkDecision.IsUnderAnyRoot(targetUri, allowedPageRoots)
                    && NativeFileOpener.IsRegularLocalFile(targetUri.LocalPath))
                {
                    readAccessRoot = Path.GetDirectoryName(targetUri.LocalPath) ?? string.Empty;
                    currentUri = targetUri;
                    WebView.CoreWebView2.Navigate(targetUri.AbsoluteUri);
                }

                break;
            case LinkAction.OpenExternal:
                e.Cancel = true;
                if (e.IsUserInitiated && UrlGuard.IsAllowedExternalUrl(targetUri.AbsoluteUri))
                {
                    OpenExternal(targetUri);
                }

                break;
            case LinkAction.Cancel:
            default:
                e.Cancel = true;
                break;
        }
    }

    private void OnFrameNavigationStarting(object? sender, CoreWebView2NavigationStartingEventArgs e)
    {
        if (currentUri is null || !Uri.TryCreate(e.Uri, UriKind.Absolute, out Uri? targetUri))
        {
            e.Cancel = true;
            return;
        }

        if (PageLinkDecision.Decide(targetUri, currentUri, readAccessRoot) != LinkAction.InPlace)
        {
            e.Cancel = true;
        }
    }

    private void OnDownloadStarting(object? sender, CoreWebView2DownloadStartingEventArgs e)
    {
        e.Cancel = true;
    }

    private void OnNewWindowRequested(object? sender, CoreWebView2NewWindowRequestedEventArgs e)
    {
        e.Handled = true;
        if (!e.IsUserInitiated
            || currentUri is null
            || !Uri.TryCreate(e.Uri, UriKind.Absolute, out Uri? targetUri))
        {
            return;
        }

        LinkAction action = PageLinkDecision.Decide(targetUri, currentUri, readAccessRoot);
        switch (action)
        {
            case LinkAction.OpenExternal:
                if (UrlGuard.IsAllowedExternalUrl(targetUri.AbsoluteUri))
                {
                    OpenExternal(targetUri);
                }

                break;
            case LinkAction.InPlace:
                if (NativeFileOpener.IsRegularLocalFile(targetUri.LocalPath))
                {
                    currentUri = targetUri;
                    WebView.CoreWebView2.Navigate(targetUri.AbsoluteUri);
                }

                break;
            case LinkAction.ReloadWithAccess:
                if (PageLinkDecision.IsUnderAnyRoot(targetUri, allowedPageRoots)
                    && NativeFileOpener.IsRegularLocalFile(targetUri.LocalPath))
                {
                    readAccessRoot = Path.GetDirectoryName(targetUri.LocalPath) ?? string.Empty;
                    currentUri = targetUri;
                    WebView.CoreWebView2.Navigate(targetUri.AbsoluteUri);
                }

                break;
            case LinkAction.Cancel:
            default:
                break;
        }
    }

    private void ShowNotice(string message)
    {
        WebView.Visibility = Visibility.Collapsed;
        NoticeText.Text = DisplayTextSanitizer.Sanitize(message, MaxNoticeLength);
        NoticeBanner.Visibility = Visibility.Visible;
    }
}
