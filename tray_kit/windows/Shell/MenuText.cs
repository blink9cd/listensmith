using System.Globalization;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Data;

namespace TrayKit.Shell;

/// <summary>
/// Builds the tray menu's items whose words come from a tool, wrapped to a readable width.
/// </summary>
internal static class MenuText
{
    // About fifty characters a line, so that a long reason takes a few lines and not the whole screen.
    private const double MaxWidth = 340;

    private static readonly DataTemplate WrappedText = CreateWrappedText();

    /// <summary>
    /// Builds a menu item that shows <paramref name="text"/> as given, over as many lines as it needs.
    /// </summary>
    /// <param name="text">The sanitized text to show.</param>
    /// <returns>An enabled item with no click handler.</returns>
    public static MenuItem CreateItem(string text)
    {
        MenuItem item = new MenuItem { Header = text, HeaderTemplate = WrappedText };
        AutomationProperties.SetName(item, text);
        return item;
    }

    /// <summary>
    /// Builds a disabled menu item that shows <paramref name="text"/> as given.
    /// </summary>
    /// <param name="text">The sanitized text to show.</param>
    /// <returns>A disabled item with no click handler.</returns>
    public static MenuItem CreateDisabledItem(string text)
    {
        MenuItem item = CreateItem(text);
        item.IsEnabled = false;
        return item;
    }

    /// <summary>
    /// Uppercases the first character of <paramref name="text"/> when it is a letter.
    /// </summary>
    /// <param name="text">The status phrase to capitalize.</param>
    /// <returns>The phrase with its leading letter uppercased, or <paramref name="text"/> unchanged.</returns>
    public static string CapitalizeFirstLetter(string text)
    {
        if (text.Length == 0 || !char.IsLetter(text[0]))
        {
            return text;
        }

        return char.ToUpper(text[0], CultureInfo.InvariantCulture) + text[1..];
    }

    // Without a template, a header never wraps, and WPF hides its first underscore as an access key,
    // which misspells a name such as a_b. A TextBlock set as the header itself would do both, but it
    // misses the menu's own gray for a disabled item.
    private static DataTemplate CreateWrappedText()
    {
        FrameworkElementFactory block = new FrameworkElementFactory(typeof(TextBlock));
        block.SetBinding(TextBlock.TextProperty, new Binding());
        block.SetValue(TextBlock.TextWrappingProperty, TextWrapping.Wrap);
        block.SetValue(FrameworkElement.MaxWidthProperty, MaxWidth);
        DataTemplate template = new DataTemplate { VisualTree = block };
        template.Seal();
        return template;
    }
}
