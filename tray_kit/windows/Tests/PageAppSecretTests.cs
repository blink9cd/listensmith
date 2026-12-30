using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using Xunit;

namespace TrayKit.Core.Tests;

public sealed class PageAppSecretTests
{
    private const string BasePageAppJson = """
        {
          "name": "example-app",
          "display_name": "Example App",
          "python": "C:\\Example\\venv\\Scripts\\python.exe",
          "actions": {
            "run-scan": {
              "command": ["{python}", "C:\\Example\\backend.py", "{request}"],
              "timeout_seconds": 120,
              "cancelable": true
            },
            "doctor": {
              "command": ["{python}", "C:\\Example\\doctor.py", "{request}"],
              "timeout_seconds": 30,
              "cancelable": false
            }
          }
        }
        """;

    [Fact]
    public void PageAppSettings_defaults_new_properties_and_normalizes_null_secrets()
    {
        Dictionary<string, PageAppActionSpec> actions = new Dictionary<string, PageAppActionSpec>
        {
            ["doctor"] = new PageAppActionSpec(["{python}", "{request}"], 30, false),
        };

        PageAppSettings omitted = new PageAppSettings(
            "example-app",
            "Example App",
            "C:\\Example\\python.exe",
            actions,
            []);

        Assert.False(omitted.SettingsMenu);
        Assert.Null(omitted.DoctorAction);
        Assert.NotNull(omitted.Secrets);
        Assert.Empty(omitted.Secrets);

        List<PageAppSecretSpec> specs =
        [
            new PageAppSecretSpec("api", "API Key", string.Empty, "~/.app/api.env", "API_KEY", 384),
        ];
        PageAppSettings explicitSettings = new PageAppSettings(
            "example-app",
            "Example App",
            "C:\\Example\\python.exe",
            actions,
            [],
            SettingsMenu: true,
            DoctorAction: "doctor",
            Secrets: specs);

        Assert.True(explicitSettings.SettingsMenu);
        Assert.Equal("doctor", explicitSettings.DoctorAction);
        Assert.Same(specs, explicitSettings.Secrets);
    }

    [Fact]
    public void PageAppSettingsReader_defaults_settings_menu_doctor_action_and_secrets_when_omitted()
    {
        Result<PageAppSettings> result = ReadPageApp(BasePageAppJson);

        Assert.True(result.IsSuccess);
        PageAppSettings settings = Assert.IsType<PageAppSettings>(result.Value);
        Assert.False(settings.SettingsMenu);
        Assert.Null(settings.DoctorAction);
        Assert.Empty(settings.Secrets);
    }

    [Theory]
    [InlineData("true", true)]
    [InlineData("false", false)]
    public void PageAppSettingsReader_parses_valid_settings_menu(string rawJson, bool expected)
    {
        string json = WithExtraProperty(BasePageAppJson, $"\"settings_menu\": {rawJson}");

        Result<PageAppSettings> result = ReadPageApp(json);

        Assert.True(result.IsSuccess);
        Assert.Equal(expected, result.Value!.SettingsMenu);
    }

    [Theory]
    [InlineData("\"true\"")]
    [InlineData("1")]
    [InlineData("null")]
    [InlineData("{}")]
    public void PageAppSettingsReader_rejects_non_bool_settings_menu(string rawJson)
    {
        string json = WithExtraProperty(BasePageAppJson, $"\"settings_menu\": {rawJson}");

        Assert.False(ReadPageApp(json).IsSuccess);
    }

    [Fact]
    public void PageAppSettingsReader_parses_valid_doctor_action_and_null()
    {
        string withDoctor = WithExtraProperty(BasePageAppJson, "\"doctor_action\": \"doctor\"");
        Result<PageAppSettings> doctorResult = ReadPageApp(withDoctor);
        Assert.True(doctorResult.IsSuccess);
        Assert.Equal("doctor", doctorResult.Value!.DoctorAction);

        string withNull = WithExtraProperty(BasePageAppJson, "\"doctor_action\": null");
        Result<PageAppSettings> nullResult = ReadPageApp(withNull);
        Assert.True(nullResult.IsSuccess);
        Assert.Null(nullResult.Value!.DoctorAction);
    }

    [Theory]
    [InlineData("\"missing-action\"")]
    [InlineData("\"\"")]
    [InlineData("123")]
    [InlineData("true")]
    [InlineData("{}")]
    public void PageAppSettingsReader_rejects_invalid_doctor_action(string rawJson)
    {
        string json = WithExtraProperty(BasePageAppJson, $"\"doctor_action\": {rawJson}");

        Assert.False(ReadPageApp(json).IsSuccess);
    }

    [Fact]
    public void PageAppSettingsReader_parses_valid_secrets_with_defaults_and_boundaries()
    {
        string maxId = "a" + new string('b', 31);
        string maxLabel = new string('L', 80);
        string maxHelp = new string('H', 398) + "\n!";
        string maxEnvKey = "A" + new string('Z', 63);
        string secretsProp = $$"""
            "secrets": [
              {
                "id": "{{maxId}}",
                "label": "{{maxLabel}}",
                "help": "{{maxHelp.Replace("\n", "\\n", StringComparison.Ordinal)}}",
                "target": "~/.config/example-app/token.env",
                "env_key": "{{maxEnvKey}}",
                "mode": 256
              },
              {
                "id": "a",
                "label": "Raw Token",
                "target": "~/.example_raw",
                "env_key": null
              },
              {
                "id": "key-3",
                "label": "Explicit Default Mode",
                "target": "~/.example_rw",
                "env_key": "K",
                "mode": 384
              }
            ]
            """;
        string json = WithExtraProperty(BasePageAppJson, secretsProp);

        Result<PageAppSettings> result = ReadPageApp(json);

        Assert.True(result.IsSuccess);
        IReadOnlyList<PageAppSecretSpec> secrets = result.Value!.Secrets;
        Assert.Equal(3, secrets.Count);

        Assert.Equal(maxId, secrets[0].Id);
        Assert.Equal(maxLabel, secrets[0].Label);
        Assert.Equal(maxHelp, secrets[0].Help);
        Assert.Equal("~/.config/example-app/token.env", secrets[0].Target);
        Assert.Equal(maxEnvKey, secrets[0].EnvKey);
        Assert.Equal(256, secrets[0].Mode);

        Assert.Equal("a", secrets[1].Id);
        Assert.Equal("Raw Token", secrets[1].Label);
        Assert.Equal(string.Empty, secrets[1].Help);
        Assert.Equal("~/.example_raw", secrets[1].Target);
        Assert.Null(secrets[1].EnvKey);
        Assert.Equal(384, secrets[1].Mode);

        Assert.Equal("K", secrets[2].EnvKey);
        Assert.Equal(384, secrets[2].Mode);
    }

    [Fact]
    public void PageAppSettingsReader_accepts_empty_and_sixteen_secrets_and_rejects_seventeen()
    {
        string emptyJson = WithExtraProperty(BasePageAppJson, "\"secrets\": []");
        Result<PageAppSettings> emptyResult = ReadPageApp(emptyJson);
        Assert.True(emptyResult.IsSuccess);
        Assert.Empty(emptyResult.Value!.Secrets);

        string sixteenItems = string.Join(
            ", ",
            Enumerable.Range(1, 16).Select(i => $$"""{"id": "k{{i}}", "label": "Key {{i}}", "target": "~/.app/k{{i}}"}"""));
        Result<PageAppSettings> sixteenResult = ReadPageApp(WithExtraProperty(BasePageAppJson, $"\"secrets\": [{sixteenItems}]"));
        Assert.True(sixteenResult.IsSuccess);
        Assert.Equal(16, sixteenResult.Value!.Secrets.Count);

        string seventeenItems = string.Join(
            ", ",
            Enumerable.Range(1, 17).Select(i => $$"""{"id": "k{{i}}", "label": "Key {{i}}", "target": "~/.app/k{{i}}"}"""));
        Assert.False(ReadPageApp(WithExtraProperty(BasePageAppJson, $"\"secrets\": [{seventeenItems}]")).IsSuccess);
    }

    [Theory]
    [InlineData("{}")]
    [InlineData("\"not-array\"")]
    [InlineData("null")]
    [InlineData("[\"not-object\"]")]
    [InlineData("[null]")]
    public void PageAppSettingsReader_rejects_malformed_secrets_container(string rawJson)
    {
        string json = WithExtraProperty(BasePageAppJson, $"\"secrets\": {rawJson}");

        Assert.False(ReadPageApp(json).IsSuccess);
    }

    [Theory]
    [InlineData("""{"label": "API", "target": "~/.app/a"}""")]
    [InlineData("""{"id": 123, "label": "API", "target": "~/.app/a"}""")]
    [InlineData("""{"id": "", "label": "API", "target": "~/.app/a"}""")]
    [InlineData("""{"id": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "label": "API", "target": "~/.app/a"}""")]
    [InlineData("""{"id": "1abc", "label": "API", "target": "~/.app/a"}""")]
    [InlineData("""{"id": "ApiKey", "label": "API", "target": "~/.app/a"}""")]
    [InlineData("""{"id": "api.key", "label": "API", "target": "~/.app/a"}""")]
    [InlineData("""{"id": "_api", "label": "API", "target": "~/.app/a"}""")]
    [InlineData("""{"id": "api", "target": "~/.app/a"}""")]
    [InlineData("""{"id": "api", "label": 123, "target": "~/.app/a"}""")]
    [InlineData("""{"id": "api", "label": "   ", "target": "~/.app/a"}""")]
    [InlineData("""{"id": "api", "label": "bad\nlabel", "target": "~/.app/a"}""")]
    [InlineData("""{"id": "api", "label": "API", "help": 123, "target": "~/.app/a"}""")]
    [InlineData("""{"id": "api", "label": "API", "help": null, "target": "~/.app/a"}""")]
    [InlineData("""{"id": "api", "label": "API", "help": "bad\rhelp", "target": "~/.app/a"}""")]
    [InlineData("""{"id": "api", "label": "API", "help": "bad\thelp", "target": "~/.app/a"}""")]
    [InlineData("""{"id": "api", "label": "API"}""")]
    [InlineData("""{"id": "api", "label": "API", "target": 123}""")]
    [InlineData("""{"id": "api", "label": "API", "target": "/abs/path"}""")]
    [InlineData("""{"id": "api", "label": "API", "target": "~/"}""")]
    [InlineData("""{"id": "api", "label": "API", "target": "~/.app\\key"}""")]
    [InlineData("""{"id": "api", "label": "API", "target": "~/.app/../key"}""")]
    [InlineData("""{"id": "api", "label": "API", "target": "~/D:evil"}""")]
    [InlineData("""{"id": "api", "label": "API", "target": "~/.app/token:ads"}""")]
    [InlineData("""{"id": "api", "label": "API", "target": "~/.app/a", "env_key": 123}""")]
    [InlineData("""{"id": "api", "label": "API", "target": "~/.app/a", "env_key": ""}""")]
    [InlineData("""{"id": "api", "label": "API", "target": "~/.app/a", "env_key": "1KEY"}""")]
    [InlineData("""{"id": "api", "label": "API", "target": "~/.app/a", "env_key": "api_key"}""")]
    [InlineData("""{"id": "api", "label": "API", "target": "~/.app/a", "env_key": "API-KEY"}""")]
    [InlineData("""{"id": "api", "label": "API", "target": "~/.app/a", "mode": "384"}""")]
    [InlineData("""{"id": "api", "label": "API", "target": "~/.app/a", "mode": 384.5}""")]
    [InlineData("""{"id": "api", "label": "API", "target": "~/.app/a", "mode": 420}""")]
    public void PageAppSettingsReader_rejects_invalid_secret_fields(string secretJson)
    {
        string json = WithExtraProperty(BasePageAppJson, $"\"secrets\": [{secretJson}]");

        Assert.False(ReadPageApp(json).IsSuccess);
    }

    [Fact]
    public void PageAppSettingsReader_rejects_overlong_secret_label_help_and_env_key()
    {
        string overlongLabel = new string('L', 81);
        Assert.False(ReadPageApp(WithExtraProperty(
            BasePageAppJson,
            $$""" "secrets": [{"id": "a", "label": "{{overlongLabel}}", "target": "~/.app/a"}] """)).IsSuccess);

        string overlongHelp = new string('H', 401);
        Assert.False(ReadPageApp(WithExtraProperty(
            BasePageAppJson,
            $$""" "secrets": [{"id": "a", "label": "API", "help": "{{overlongHelp}}", "target": "~/.app/a"}] """)).IsSuccess);

        string overlongEnvKey = "A" + new string('B', 64);
        Assert.False(ReadPageApp(WithExtraProperty(
            BasePageAppJson,
            $$""" "secrets": [{"id": "a", "label": "API", "target": "~/.app/a", "env_key": "{{overlongEnvKey}}"}] """)).IsSuccess);
    }

    [Fact]
    public void PageAppSettingsReader_rejects_duplicate_secret_id_and_case_insensitive_target()
    {
        string dupIdProp = """
            "secrets": [
              {"id": "api", "label": "One", "target": "~/.app/one"},
              {"id": "api", "label": "Two", "target": "~/.app/two"}
            ]
            """;
        Assert.False(ReadPageApp(WithExtraProperty(BasePageAppJson, dupIdProp)).IsSuccess);

        string dupTargetProp = """
            "secrets": [
              {"id": "api-one", "label": "One", "target": "~/.app/Secret.env"},
              {"id": "api-two", "label": "Two", "target": "~/.app/secret.env"}
            ]
            """;
        Assert.False(ReadPageApp(WithExtraProperty(BasePageAppJson, dupTargetProp)).IsSuccess);
    }

    [Fact]
    public void PageAppSecretPath_resolves_valid_targets_under_rooted_home()
    {
        string home = Path.Combine("C:\\", "Example", "Home");
        Result<string> single = PageAppSecretPath.Resolve(home, "~/.token");
        Assert.True(single.IsSuccess);
        Assert.Equal(Path.Combine(home, ".token"), single.Value);

        Result<string> nested = PageAppSecretPath.Resolve(home, "~/.config/example-app/api.env");
        Assert.True(nested.IsSuccess);
        Assert.Equal(Path.Combine(home, ".config", "example-app", "api.env"), nested.Value);
    }

    [Theory]
    [InlineData(null)]
    [InlineData("")]
    [InlineData("   ")]
    [InlineData("relative/home")]
    [InlineData("C:\\Example\\\u0007Home")]
    public void PageAppSecretPath_rejects_invalid_home_directory(string? homeDirectory)
    {
        Result<string> result = PageAppSecretPath.Resolve(homeDirectory!, "~/.app/token");

        Assert.False(result.IsSuccess);
        Assert.Null(result.Value);
        Assert.False(string.IsNullOrWhiteSpace(result.Error));
    }

    [Theory]
    [InlineData(null)]
    [InlineData("")]
    [InlineData("~")]
    [InlineData("~/")]
    [InlineData("/abs/path")]
    [InlineData("relative/path")]
    [InlineData("~/.app\\token")]
    [InlineData("~/.app//token")]
    [InlineData("~/.app/")]
    [InlineData("~/./token")]
    [InlineData("~/../token")]
    [InlineData("~/.app/./token")]
    [InlineData("~/.app/../token")]
    [InlineData("~/.app/\u0007token")]
    [InlineData("~/D:evil")]
    [InlineData("~/C:/Windows/evil")]
    [InlineData("~/.app/token:ads")]
    public void PageAppSecretPath_rejects_invalid_target(string? target)
    {
        Result<string> result = PageAppSecretPath.Resolve("C:\\Example\\Home", target!);

        Assert.False(result.IsSuccess);
        Assert.Null(result.Value);
        Assert.False(string.IsNullOrWhiteSpace(result.Error));
    }

    [Fact]
    public void PageAppSecretPath_formats_secret_content_with_and_without_env_key()
    {
        Assert.Equal("API_KEY=secret-value\n", PageAppSecretPath.FormatSecretContent("API_KEY", "secret-value"));
        Assert.Equal("secret-value\n", PageAppSecretPath.FormatSecretContent(null, "secret-value"));
    }

    [Theory]
    [InlineData(null)]
    [InlineData("")]
    [InlineData("line1\nline2")]
    [InlineData("line1\rline2")]
    [InlineData("has\ttab")]
    [InlineData("has\u0000null")]
    [InlineData("has\u202Ebidi")]
    public void PageAppSecretPath_rejects_invalid_secret_value(string? secretValue)
    {
        Assert.Throws<ArgumentException>(() => PageAppSecretPath.FormatSecretContent("API_KEY", secretValue!));
        Assert.Throws<ArgumentException>(() => PageAppSecretPath.FormatSecretContent(null, secretValue!));
    }

    private static Result<PageAppSettings> ReadPageApp(string json)
    {
        byte[] bytes = Encoding.UTF8.GetBytes(json);
        using MemoryStream stream = new MemoryStream(bytes);
        return PageAppSettingsReader.Read(stream, bytes.Length);
    }

    private static string WithExtraProperty(string baseJson, string propertyJson)
    {
        int lastBrace = baseJson.LastIndexOf('}');
        return $"{baseJson[..lastBrace]},\n  {propertyJson}\n}}";
    }
}
