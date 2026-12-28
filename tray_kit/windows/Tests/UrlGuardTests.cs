using System;
using System.IO;
using System.Text;
using Xunit;

namespace TrayKit.Core.Tests;

public sealed class UrlGuardTests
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

    [Theory]
    [InlineData("http://127.0.0.1:47832/")]
    [InlineData("http://127.0.0.1")]
    [InlineData("http://localhost:47832/live")]
    [InlineData("http://LOCALHOST:47832/live")]
    [InlineData("https://example.com/path?q=1")]
    [InlineData("https://example.com/@handle")]
    [InlineData("HTTPS://example.com/")]
    public void IsAllowedExternalUrl_accepts_loopback_http_and_https(string candidate)
    {
        Assert.True(UrlGuard.IsAllowedExternalUrl(candidate));
    }

    [Theory]
    [InlineData(null)]
    [InlineData("")]
    [InlineData("   ")]
    [InlineData(" http://127.0.0.1")]
    [InlineData("http://127.0.0.1 ")]
    [InlineData("http://127.0.0.1.evil.example/")]
    [InlineData("http://user@127.0.0.1:47832/")]
    [InlineData("https://user:pass@example.com/")]
    [InlineData("http://@127.0.0.1/")]
    [InlineData("https://@example.com/")]
    [InlineData("http://example.com/")]
    [InlineData("http://[::1]:47832/")]
    [InlineData("file:///C:/Windows/win.ini")]
    [InlineData("javascript:alert(1)")]
    [InlineData("data:text/html,hi")]
    [InlineData("ftp://example.com/file")]
    [InlineData("not a url")]
    [InlineData("http://127.0.0.1/\r\n")]
    [InlineData("http://127.0.0.1/\u202e")]
    public void IsAllowedExternalUrl_rejects_disallowed_or_deceptive_urls(string? candidate)
    {
        Assert.False(UrlGuard.IsAllowedExternalUrl(candidate));
    }

    [Fact]
    public void IsAllowedExternalUrl_rejects_url_exceeding_max_length()
    {
        string exactMax = "https://example.com/" + new string('a', 2048 - "https://example.com/".Length);
        string tooLong = exactMax + "b";

        Assert.Equal(2048, exactMax.Length);
        Assert.True(UrlGuard.IsAllowedExternalUrl(exactMax));
        Assert.False(UrlGuard.IsAllowedExternalUrl(tooLong));
    }

    [Fact]
    public void SettingsReader_loads_open_url_action_and_left_click_action()
    {
        string extra = """
            "left_click_action": "Open Live Page",
            "actions": [
              {
                "name": "Open Live Page",
                "kind": "open_url",
                "url": "http://127.0.0.1:47832"
              },
              {
                "name": "Open Docs",
                "kind": "open_url",
                "url": "https://example.com/docs"
              }
            ]
            """;
        Result<TraySettings> result = ReadSettings(WithExtra(extra));

        Assert.True(result.IsSuccess);
        TraySettings settings = Assert.IsType<TraySettings>(result.Value);
        Assert.Equal("Open Live Page", settings.LeftClickAction);
        Assert.Equal(2, settings.Actions.Count);
        Assert.Equal(TrayActionKind.OpenUrl, settings.Actions[0].Kind);
        Assert.Equal("http://127.0.0.1:47832", settings.Actions[0].Target);
        Assert.Equal(TrayActionKind.OpenUrl, settings.Actions[1].Kind);
        Assert.Equal("https://example.com/docs", settings.Actions[1].Target);
    }

    [Theory]
    [InlineData("[{\"name\": \"Open\", \"kind\": \"open_url\"}]")]
    [InlineData("[{\"name\": \"Open\", \"kind\": \"open_url\", \"url\": 123}]")]
    [InlineData("[{\"name\": \"Open\", \"kind\": \"open_url\", \"url\": \"http://example.com\"}]")]
    [InlineData("[{\"name\": \"Open\", \"kind\": \"open_url\", \"url\": \"http://127.0.0.1.evil.example/\"}]")]
    [InlineData("[{\"name\": \"Open\", \"kind\": \"open_url\", \"url\": \"http://user@127.0.0.1:47832/\"}]")]
    [InlineData("[{\"name\": \"Open\", \"kind\": \"open_url\", \"url\": \"file:///C:/Windows/win.ini\"}]")]
    [InlineData("[{\"name\": \"Open\", \"kind\": \"open_url\", \"url\": \"javascript:alert(1)\"}]")]
    public void SettingsReader_rejects_invalid_open_url_actions(string actionsLiteral)
    {
        Result<TraySettings> result = ReadSettings(WithExtra($"\"actions\": {actionsLiteral}"));

        Assert.False(result.IsSuccess);
        Assert.Equal("Settings actions must be an array of valid action objects.", result.Error);
    }

    [Theory]
    [InlineData("\"left_click_action\": \"Missing Action\"")]
    [InlineData("\"left_click_action\": 123")]
    [InlineData("\"left_click_action\": null")]
    [InlineData("\"left_click_action\": \"\"")]
    [InlineData("\"left_click_action\": \"   \"")]
    [InlineData("\"left_click_action\": \"Bad\\u0007Name\"")]
    public void SettingsReader_rejects_invalid_or_missing_left_click_action(string leftClickProperty)
    {
        string extra = $$"""
            {{leftClickProperty}},
            "actions": [
              {
                "name": "Open Live Page",
                "kind": "open_url",
                "url": "http://127.0.0.1:47832"
              }
            ]
            """;
        Result<TraySettings> result = ReadSettings(WithExtra(extra));

        Assert.False(result.IsSuccess);
        Assert.Equal("Settings left_click_action must match the name of an entry in actions.", result.Error);
    }

    [Fact]
    public void SettingsReader_rejects_left_click_action_when_actions_omitted()
    {
        Result<TraySettings> result = ReadSettings(WithExtra("\"left_click_action\": \"Open Live Page\""));

        Assert.False(result.IsSuccess);
    }

    [Fact]
    public void SettingsReader_defaults_left_click_action_to_null()
    {
        Result<TraySettings> result = ReadSettings(BaseSettingsJson);

        Assert.True(result.IsSuccess);
        Assert.Null(result.Value!.LeftClickAction);
    }

    private static string WithExtra(string extraProperties)
    {
        return BaseSettingsJson.Replace(
            "\"login_job\": \"local.example.tray\"",
            $"\"login_job\": \"local.example.tray\",\n  {extraProperties}",
            StringComparison.Ordinal);
    }

    private static Result<TraySettings> ReadSettings(string json)
    {
        byte[] bytes = Encoding.UTF8.GetBytes(json);
        using MemoryStream stream = new MemoryStream(bytes);
        return SettingsReader.Read(stream, bytes.Length);
    }
}
