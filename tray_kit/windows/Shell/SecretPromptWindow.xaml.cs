using System;
using System.Windows;
using TrayKit.Core;

namespace TrayKit.Shell;

/// <summary>
/// Modal dialog that prompts the user for a secret value without logging or echoing its contents.
/// </summary>
internal sealed partial class SecretPromptWindow : Window
{
    private const int MaxTitleLength = 120;
    private const int MaxLabelLength = 120;

    /// <summary>
    /// Initializes a new instance of the <see cref="SecretPromptWindow"/> class.
    /// </summary>
    /// <param name="spec">Validated secret specification describing the prompt label and optional help text.</param>
    public SecretPromptWindow(PageAppSecretSpec spec)
    {
        ArgumentNullException.ThrowIfNull(spec);

        InitializeComponent();
        string safeLabel = DisplayTextSanitizer.Sanitize(spec.Label, MaxLabelLength);
        Title = DisplayTextSanitizer.Sanitize(spec.Label, MaxTitleLength);
        LabelText.Text = safeLabel;

        if (!string.IsNullOrWhiteSpace(spec.Help))
        {
            HelpText.Text = spec.Help;
            HelpText.Visibility = Visibility.Visible;
        }

        Loaded += OnLoaded;
    }

    /// <summary>
    /// Gets the non-empty secret value entered by the user when Save was clicked, or <see langword="null"/> otherwise.
    /// </summary>
    public string? EnteredSecret { get; private set; }

    /// <inheritdoc />
    protected override void OnClosed(EventArgs e)
    {
        if (DialogResult != true)
        {
            EnteredSecret = null;
        }

        SecretBox.Clear();
        base.OnClosed(e);
    }

    private void OnLoaded(object sender, RoutedEventArgs e)
    {
        SecretBox.Focus();
    }

    private void OnSaveClick(object sender, RoutedEventArgs e)
    {
        string value = SecretBox.Password;
        if (string.IsNullOrEmpty(value))
        {
            SecretBox.Focus();
            return;
        }

        EnteredSecret = value;
        SecretBox.Clear();
        DialogResult = true;
    }

    private void OnCancelClick(object sender, RoutedEventArgs e)
    {
        EnteredSecret = null;
        SecretBox.Clear();
        DialogResult = false;
    }
}
