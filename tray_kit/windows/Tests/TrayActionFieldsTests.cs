using System;
using System.IO;
using System.Text;
using Xunit;

namespace TrayKit.Core.Tests;

public sealed class TrayActionFieldsTests
{
    private const string BaseSettingsJson = """
        {
          "format": 1,
          "display_name": "Example Tool",
          "version": "1.2.3",
          "python": "C:\\Example\\venv\\Scripts\\pythonw.exe",
          "command": "C:\\Example\\tool\\example_tray.py",
          "tray_file": "C:\\Example\\state\\tray.json",
          "attention_key": "items",
          "stale_after_minutes": 90,
          "pages": [],
          "login_job": "local.example.tray"
        }
        """;

    [Fact]
    public void Read_defaults_group_fragment_and_check_fields_when_omitted()
    {
        string actionsJson = """
            [
              {
                "name": "Run check",
                "kind": "command",
                "command": "C:\\Example\\tool\\run_check.py"
              },
              {
                "name": "Open log",
                "kind": "open",
                "path": "C:\\Example\\state\\tool.log"
              },
              {
                "name": "Open dashboard",
                "kind": "page_app",
                "settings_path": "C:\\Example\\app\\page-app.json",
                "web_root": "C:\\Example\\app\\web"
              }
            ]
            """;

        Result<TraySettings> result = ReadWithActions(actionsJson);

        Assert.True(result.IsSuccess);
        TraySettings settings = Assert.IsType<TraySettings>(result.Value);
        Assert.Equal(3, settings.Actions.Count);

        foreach (TrayAction action in settings.Actions)
        {
            Assert.Equal(TrayActionGroup.Primary, action.Group);
            Assert.Null(action.Fragment);
            Assert.Null(action.CheckFile);
            Assert.Null(action.CheckKey);
        }
    }

    [Fact]
    public void Read_parses_group_fragment_and_check_state_fields()
    {
        string maxFragment = "#" + new string('a', 63);
        string actionsJson = $$"""
            [
              {
                "name": "Toggle notifications",
                "kind": "command",
                "command": "C:\\Example\\tool\\toggle.py",
                "group": "settings",
                "check_file": "C:\\Example\\state\\prefs.json",
                "check_key": "notifications_enabled"
              },
              {
                "name": "Open log",
                "kind": "open",
                "path": "C:\\Example\\state\\tool.log",
                "group": "primary"
              },
              {
                "name": "Open settings",
                "kind": "page_app",
                "settings_path": "C:\\Example\\app\\page-app.json",
                "web_root": "C:\\Example\\app\\web",
                "group": "settings",
                "fragment": "#settings-v2_main"
              },
              {
                "name": "Open max fragment",
                "kind": "page_app",
                "settings_path": "C:\\Example\\app\\page-app.json",
                "web_root": "C:\\Example\\app\\web",
                "fragment": "{{maxFragment}}"
              }
            ]
            """;

        Result<TraySettings> result = ReadWithActions(actionsJson);

        Assert.True(result.IsSuccess);
        TraySettings settings = Assert.IsType<TraySettings>(result.Value);
        Assert.Equal(4, settings.Actions.Count);

        TrayAction commandAction = settings.Actions[0];
        Assert.Equal(TrayActionGroup.Settings, commandAction.Group);
        Assert.Null(commandAction.Fragment);
        Assert.Equal("C:\\Example\\state\\prefs.json", commandAction.CheckFile);
        Assert.Equal("notifications_enabled", commandAction.CheckKey);

        TrayAction openAction = settings.Actions[1];
        Assert.Equal(TrayActionGroup.Primary, openAction.Group);
        Assert.Null(openAction.Fragment);
        Assert.Null(openAction.CheckFile);
        Assert.Null(openAction.CheckKey);

        TrayAction settingsPage = settings.Actions[2];
        Assert.Equal(TrayActionGroup.Settings, settingsPage.Group);
        Assert.Equal("#settings-v2_main", settingsPage.Fragment);
        Assert.Null(settingsPage.CheckFile);
        Assert.Null(settingsPage.CheckKey);

        TrayAction maxPage = settings.Actions[3];
        Assert.Equal(TrayActionGroup.Primary, maxPage.Group);
        Assert.Equal(maxFragment, maxPage.Fragment);
    }

    [Theory]
    [InlineData("123")]
    [InlineData("null")]
    [InlineData("\"\"")]
    [InlineData("\"secondary\"")]
    [InlineData("\"Settings\"")]
    public void Read_rejects_invalid_action_group(string groupLiteral)
    {
        string actionsJson = $$"""
            [
              {
                "name": "Open log",
                "kind": "open",
                "path": "C:\\Example\\state\\tool.log",
                "group": {{groupLiteral}}
              }
            ]
            """;

        Result<TraySettings> result = ReadWithActions(actionsJson);

        Assert.False(result.IsSuccess);
        Assert.Equal("Settings actions must be an array of valid action objects.", result.Error);
    }

    [Theory]
    [InlineData("123")]
    [InlineData("null")]
    [InlineData("\"\"")]
    [InlineData("\"#\"")]
    [InlineData("\"settings\"")]
    [InlineData("\"#bad/path\"")]
    [InlineData("\"#bad space\"")]
    [InlineData("\"#bad?q=1\"")]
    public void Read_rejects_invalid_page_app_fragment(string fragmentLiteral)
    {
        string actionsJson = $$"""
            [
              {
                "name": "Open dashboard",
                "kind": "page_app",
                "settings_path": "C:\\Example\\app\\page-app.json",
                "web_root": "C:\\Example\\app\\web",
                "fragment": {{fragmentLiteral}}
              }
            ]
            """;

        Result<TraySettings> result = ReadWithActions(actionsJson);

        Assert.False(result.IsSuccess);
        Assert.Equal("Settings actions must be an array of valid action objects.", result.Error);
    }

    [Fact]
    public void Read_rejects_page_app_fragment_exceeding_64_chars()
    {
        string tooLong = "#" + new string('a', 64);
        string actionsJson = $$"""
            [
              {
                "name": "Open dashboard",
                "kind": "page_app",
                "settings_path": "C:\\Example\\app\\page-app.json",
                "web_root": "C:\\Example\\app\\web",
                "fragment": "{{tooLong}}"
              }
            ]
            """;

        Result<TraySettings> result = ReadWithActions(actionsJson);

        Assert.False(result.IsSuccess);
        Assert.Equal("Settings actions must be an array of valid action objects.", result.Error);
    }

    [Theory]
    [InlineData("\"check_file\": \"C:\\\\Example\\\\state\\\\prefs.json\"")]
    [InlineData("\"check_key\": \"enabled\"")]
    public void Read_rejects_half_set_command_check_fields(string checkProperty)
    {
        string actionsJson = $$"""
            [
              {
                "name": "Toggle",
                "kind": "command",
                "command": "C:\\Example\\tool\\toggle.py",
                {{checkProperty}}
              }
            ]
            """;

        Result<TraySettings> result = ReadWithActions(actionsJson);

        Assert.False(result.IsSuccess);
        Assert.Equal("Settings actions must be an array of valid action objects.", result.Error);
    }

    [Theory]
    [InlineData("123", "\"enabled\"")]
    [InlineData("\"C:\\\\Example\\\\state\\\\prefs.json\"", "456")]
    [InlineData("null", "\"enabled\"")]
    [InlineData("\"relative\\\\prefs.json\"", "\"enabled\"")]
    [InlineData("\"\\\\\\\\server\\\\share\\\\prefs.json\"", "\"enabled\"")]
    [InlineData("\"C:\\\\Example\\\\..\\\\prefs.json\"", "\"enabled\"")]
    [InlineData("\"C:\\\\Example\\\\state\\\\prefs.json\"", "\"\"")]
    [InlineData("\"C:\\\\Example\\\\state\\\\prefs.json\"", "\"   \"")]
    [InlineData("\"C:\\\\Example\\\\state\\\\prefs.json\"", "\"bad\\u0007key\"")]
    public void Read_rejects_invalid_command_check_fields(string checkFileLiteral, string checkKeyLiteral)
    {
        string actionsJson = $$"""
            [
              {
                "name": "Toggle",
                "kind": "command",
                "command": "C:\\Example\\tool\\toggle.py",
                "check_file": {{checkFileLiteral}},
                "check_key": {{checkKeyLiteral}}
              }
            ]
            """;

        Result<TraySettings> result = ReadWithActions(actionsJson);

        Assert.False(result.IsSuccess);
        Assert.Equal("Settings actions must be an array of valid action objects.", result.Error);
    }

    private static Result<TraySettings> ReadWithActions(string actionsJson)
    {
        string json = BaseSettingsJson.Replace(
            "\"login_job\": \"local.example.tray\"",
            $"\"login_job\": \"local.example.tray\",\n  \"actions\": {actionsJson}",
            StringComparison.Ordinal);
        byte[] bytes = Encoding.UTF8.GetBytes(json);
        using MemoryStream stream = new MemoryStream(bytes);
        return SettingsReader.Read(stream, bytes.Length);
    }
}
