using System;
using System.Globalization;
using System.Windows;
using System.Windows.Media;
using TrayKit.Core;

namespace TrayKit.Shell;

/// <summary>
/// Small modal-style dialog displaying the tray tool's icon, display name, and version.
/// </summary>
internal sealed partial class AboutWindow : Window
{
    private const int MaxDisplayNameLength = 120;
    private const int MaxVersionLength = 80;

    /// <summary>
    /// Initializes a new instance of the <see cref="AboutWindow"/> class.
    /// </summary>
    /// <param name="displayName">The tool's display name.</param>
    /// <param name="version">The tool's version string, or empty when omitted.</param>
    /// <param name="windowIcon">Optional application icon shown in the window and dialog body.</param>
    public AboutWindow(string displayName, string version, ImageSource? windowIcon)
    {
        ArgumentNullException.ThrowIfNull(displayName);
        ArgumentNullException.ThrowIfNull(version);

        InitializeComponent();

        string safeName = DisplayTextSanitizer.Sanitize(displayName, MaxDisplayNameLength);
        string safeVersion = DisplayTextSanitizer.Sanitize(version, MaxVersionLength);

        Title = string.Format(CultureInfo.InvariantCulture, "About {0}", safeName);
        AppNameText.Text = safeName;

        if (!string.IsNullOrWhiteSpace(safeVersion))
        {
            VersionText.Text = string.Format(CultureInfo.InvariantCulture, "Version {0}", safeVersion);
            VersionText.Visibility = Visibility.Visible;
        }

        if (windowIcon is not null)
        {
            Icon = windowIcon;
            AppIcon.Source = windowIcon;
            AppIcon.Visibility = Visibility.Visible;
        }
    }

    private void OnOkClicked(object sender, RoutedEventArgs e)
    {
        Close();
    }
}
