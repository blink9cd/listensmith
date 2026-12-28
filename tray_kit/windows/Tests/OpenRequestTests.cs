using Xunit;

namespace TrayKit.Core.Tests;

public sealed class OpenRequestTests
{
    private const string SettingsPath = @"C:\Example Data\Tool\settings.json";

    [Fact]
    public void Open_gives_the_path_it_names()
    {
        Assert.Equal(SettingsPath, OpenRequest.SettingsToOpen(["--open", SettingsPath]));
    }

    [Theory]
    [InlineData]
    [InlineData("--open")]
    [InlineData("--open", "")]
    [InlineData("--OPEN", SettingsPath)]
    [InlineData(SettingsPath)]
    [InlineData("--settings", SettingsPath)]
    [InlineData("--unknown")]
    public void Anything_else_is_not_a_request_to_open(params string[] args)
    {
        Assert.Null(OpenRequest.SettingsToOpen(args));
    }

    [Theory]
    [InlineData(SettingsPath, true)]
    [InlineData("C:/Example Data/Tool/settings.json", true)]
    [InlineData(@"\\server\share\settings.json", false)]
    [InlineData("//server/share/settings.json", false)]
    [InlineData(@"\/server/share/settings.json", false)]
    [InlineData(@"\\?\C:\Tool\settings.json", false)]
    [InlineData("//?/C:/Tool/settings.json", false)]
    [InlineData(@"\??\C:\Tool\settings.json", false)]
    [InlineData(@"1:\Tool\settings.json", false)]
    [InlineData("C:", false)]
    [InlineData("settings.json", false)]
    [InlineData(@"C:settings.json", false)]
    [InlineData(@"\Tool\settings.json", false)]
    [InlineData("", false)]
    public void Only_a_full_path_on_a_drive_names_one_file(string path, bool expected)
    {
        Assert.Equal(expected, OpenRequest.NamesOneFile(path));
    }

    [Theory]
    [InlineData("--settings", SettingsPath, "--open", "other.json")]
    [InlineData("--open", "other.json", "--settings", SettingsPath)]
    [InlineData("--open", "other.json", "--settings")]
    [InlineData("--open", "--settings", SettingsPath)]
    public void Settings_wins_over_open(params string[] args)
    {
        Assert.Null(OpenRequest.SettingsToOpen(args));
    }
}
