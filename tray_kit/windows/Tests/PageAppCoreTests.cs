using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using Xunit;

namespace TrayKit.Core.Tests;

public sealed class PageAppCoreTests
{
    private const string ValidPageAppJson = """
        {
          "name": "example-app",
          "display_name": "Example App",
          "python": "C:\\Example\\venv\\Scripts\\python.exe",
          "actions": {
            "run-scan": {
              "command": ["{python}", "C:\\Example\\backend.py", "--request", "{request}"],
              "timeout_seconds": 120,
              "cancelable": true
            },
            "status": {
              "command": ["{python}", "C:\\Example\\status.py", "{request}"],
              "timeout_seconds": 30,
              "cancelable": false
            }
          }
        }
        """;

    [Fact]
    public void PageAppSettingsReader_loads_valid_minimal_and_extra_macos_keys()
    {
        string json = """
            {
              "name": "a1",
              "display_name": "Example App",
              "python": "C:\\Example\\venv\\Scripts\\python.exe",
              "actions": {
                "a": {
                  "command": ["{python}", "C:\\Example\\backend.py", "{request}"],
                  "timeout_seconds": 1,
                  "cancelable": false
                },
                "run-full-check": {
                  "command": ["{python}", "C:\\Example\\backend.py", "--full", "{request}"],
                  "timeout_seconds": 3600,
                  "cancelable": true
                }
              },
              "open_file_extensions": [".json", ".csv", ".txt"],
              "menu_items": [{"title": "Ignored"}],
              "homebrew": {"formula": "example"}
            }
            """;

        Result<PageAppSettings> result = ReadPageApp(json);

        Assert.True(result.IsSuccess);
        PageAppSettings settings = Assert.IsType<PageAppSettings>(result.Value);
        Assert.Equal("a1", settings.Name);
        Assert.Equal("Example App", settings.DisplayName);
        Assert.Equal("C:\\Example\\venv\\Scripts\\python.exe", settings.Python);
        Assert.Equal(2, settings.Actions.Count);
        Assert.Equal(["{python}", "C:\\Example\\backend.py", "{request}"], settings.Actions["a"].Command);
        Assert.Equal(1, settings.Actions["a"].TimeoutSeconds);
        Assert.False(settings.Actions["a"].Cancelable);
        Assert.Equal(3600, settings.Actions["run-full-check"].TimeoutSeconds);
        Assert.True(settings.Actions["run-full-check"].Cancelable);
        Assert.Equal([".json", ".csv", ".txt"], settings.OpenFileExtensions);
    }

    [Fact]
    public void PageAppSettingsReader_defaults_open_file_extensions_to_empty()
    {
        Result<PageAppSettings> result = ReadPageApp(ValidPageAppJson);

        Assert.True(result.IsSuccess);
        Assert.Empty(result.Value!.OpenFileExtensions);
    }

    [Fact]
    public void PageAppSettingsReader_accepts_sixteen_unique_extensions()
    {
        string exts = string.Join(", ", Enumerable.Range(1, 16).Select(i => $"\".ext{i}\""));
        string json = WithExtraProperty(ValidPageAppJson, $"\"open_file_extensions\": [{exts}]");

        Result<PageAppSettings> result = ReadPageApp(json);

        Assert.True(result.IsSuccess);
        Assert.Equal(16, result.Value!.OpenFileExtensions.Count);
    }

    [Fact]
    public void PageAppSettingsReader_validates_stream_and_size_limits()
    {
        Assert.Throws<ArgumentNullException>(() => PageAppSettingsReader.Read(null!, 0));

        using MemoryStream empty = new MemoryStream();
        Assert.False(PageAppSettingsReader.Read(empty, -1).IsSuccess);
        Assert.False(PageAppSettingsReader.Read(empty, (1024 * 1024) + 1).IsSuccess);
        Assert.False(ReadPageApp("not json").IsSuccess);
        Assert.False(ReadPageApp("[]").IsSuccess);
    }

    [Theory]
    [InlineData("name")]
    [InlineData("display_name")]
    [InlineData("python")]
    public void PageAppSettingsReader_rejects_missing_or_non_string_required_keys(string key)
    {
        string missing = ValidPageAppJson.Replace($"\"{key}\"", $"\"missing_{key}\"", StringComparison.Ordinal);
        Assert.False(ReadPageApp(missing).IsSuccess);

        string wrongType = ValidPageAppJson.Replace($"\"{key}\": \"", $"\"{key}\": 123, \"_unused\": \"", StringComparison.Ordinal);
        Assert.False(ReadPageApp(wrongType).IsSuccess);
    }

    [Theory]
    [InlineData("a")]
    [InlineData("1abc")]
    [InlineData("BadName")]
    [InlineData("bad_name")]
    [InlineData("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")]
    public void PageAppSettingsReader_rejects_invalid_name(string badName)
    {
        string json = ValidPageAppJson.Replace("\"example-app\"", $"\"{badName}\"", StringComparison.Ordinal);
        Assert.False(ReadPageApp(json).IsSuccess);
    }

    [Theory]
    [InlineData("")]
    [InlineData("   ")]
    [InlineData(".hidden")]
    [InlineData("bad/name")]
    [InlineData("bad\\u0007name")]
    [InlineData("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")]
    public void PageAppSettingsReader_rejects_invalid_display_name(string badDisplayName)
    {
        string json = ValidPageAppJson.Replace("\"Example App\"", $"\"{badDisplayName}\"", StringComparison.Ordinal);
        Assert.False(ReadPageApp(json).IsSuccess);
    }

    [Theory]
    [InlineData("python.exe")]
    [InlineData("C:\\\\Example\\\\python.bat")]
    [InlineData("C:\\\\Example\\\\..\\\\python.exe")]
    [InlineData("\\\\\\\\server\\\\share\\\\python.exe")]
    public void PageAppSettingsReader_rejects_invalid_python(string badPython)
    {
        string json = ValidPageAppJson.Replace("C:\\\\Example\\\\venv\\\\Scripts\\\\python.exe", badPython, StringComparison.Ordinal);
        Assert.False(ReadPageApp(json).IsSuccess);
    }

    [Theory]
    [InlineData("[]")]
    [InlineData("{}")]
    [InlineData("{\"1bad\": {\"command\": [\"{python}\", \"{request}\"], \"timeout_seconds\": 10, \"cancelable\": false}}")]
    [InlineData("{\"Bad\": {\"command\": [\"{python}\", \"{request}\"], \"timeout_seconds\": 10, \"cancelable\": false}}")]
    [InlineData("{\"bad_key\": {\"command\": [\"{python}\", \"{request}\"], \"timeout_seconds\": 10, \"cancelable\": false}}")]
    [InlineData("{\"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\": {\"command\": [\"{python}\", \"{request}\"], \"timeout_seconds\": 10, \"cancelable\": false}}")]
    [InlineData("{\"\": {\"command\": [\"{python}\", \"{request}\"], \"timeout_seconds\": 10, \"cancelable\": false}}")]
    [InlineData("{\"choose-folder\": {\"command\": [\"{python}\", \"{request}\"], \"timeout_seconds\": 10, \"cancelable\": false}}")]
    [InlineData("{\"secret-status\": {\"command\": [\"{python}\", \"{request}\"], \"timeout_seconds\": 10, \"cancelable\": false}}")]
    [InlineData("{\"run\": \"not-an-object\"}")]
    [InlineData("{\"run\": {\"timeout_seconds\": 10, \"cancelable\": false}}")]
    [InlineData("{\"run\": {\"command\": \"not-array\", \"timeout_seconds\": 10, \"cancelable\": false}}")]
    [InlineData("{\"run\": {\"command\": [123, \"{python}\", \"{request}\"], \"timeout_seconds\": 10, \"cancelable\": false}}")]
    [InlineData("{\"run\": {\"command\": [\"{python}\", \"bad\\u0007arg\", \"{request}\"], \"timeout_seconds\": 10, \"cancelable\": false}}")]
    [InlineData("{\"run\": {\"command\": [\"{request}\"], \"timeout_seconds\": 10, \"cancelable\": false}}")]
    [InlineData("{\"run\": {\"command\": [\"{python}\"], \"timeout_seconds\": 10, \"cancelable\": false}}")]
    [InlineData("{\"run\": {\"command\": [\"{python}\", \"{python}\", \"{request}\"], \"timeout_seconds\": 10, \"cancelable\": false}}")]
    [InlineData("{\"run\": {\"command\": [\"{python}\", \"{request}\", \"{request}\"], \"timeout_seconds\": 10, \"cancelable\": false}}")]
    [InlineData("{\"run\": {\"command\": [\"{python}\", \"{request}\"], \"cancelable\": false}}")]
    [InlineData("{\"run\": {\"command\": [\"{python}\", \"{request}\"], \"timeout_seconds\": 0, \"cancelable\": false}}")]
    [InlineData("{\"run\": {\"command\": [\"{python}\", \"{request}\"], \"timeout_seconds\": 3601, \"cancelable\": false}}")]
    [InlineData("{\"run\": {\"command\": [\"{python}\", \"{request}\"], \"timeout_seconds\": 1.5, \"cancelable\": false}}")]
    [InlineData("{\"run\": {\"command\": [\"{python}\", \"{request}\"], \"timeout_seconds\": 10}}")]
    [InlineData("{\"run\": {\"command\": [\"{python}\", \"{request}\"], \"timeout_seconds\": 10, \"cancelable\": \"true\"}}")]
    public void PageAppSettingsReader_rejects_malformed_actions(string actionsLiteral)
    {
        string json = $$"""
            {
              "name": "example-app",
              "display_name": "Example App",
              "python": "C:\\Example\\venv\\Scripts\\python.exe",
              "actions": {{actionsLiteral}}
            }
            """;
        Assert.False(ReadPageApp(json).IsSuccess);
    }

    [Fact]
    public void PageAppSettingsReader_rejects_missing_actions()
    {
        string json = """
            {
              "name": "example-app",
              "display_name": "Example App",
              "python": "C:\\Example\\venv\\Scripts\\python.exe"
            }
            """;
        Assert.False(ReadPageApp(json).IsSuccess);
    }

    [Theory]
    [InlineData("\"not-array\"")]
    [InlineData("[123]")]
    [InlineData("[\"\"]")]
    [InlineData("[\".\"]")]
    [InlineData("[\"txt\"]")]
    [InlineData("[\".TXT\"]")]
    [InlineData("[\".a-b\"]")]
    [InlineData("[\".abcdefghijklmnopq\"]")]
    [InlineData("[\".json\", \".json\"]")]
    [InlineData("[\".exe\"]")]
    [InlineData("[\".bat\"]")]
    [InlineData("[\".cmd\"]")]
    [InlineData("[\".ps1\"]")]
    [InlineData("[\".vbs\"]")]
    [InlineData("[\".js\"]")]
    [InlineData("[\".msi\"]")]
    [InlineData("[\".com\"]")]
    [InlineData("[\".scr\"]")]
    [InlineData("[\".py\"]")]
    [InlineData("[\".sh\"]")]
    [InlineData("[\".jar\"]")]
    public void PageAppSettingsReader_rejects_invalid_open_file_extensions(string extLiteral)
    {
        string json = WithExtraProperty(ValidPageAppJson, $"\"open_file_extensions\": {extLiteral}");
        Assert.False(ReadPageApp(json).IsSuccess);
    }

    [Fact]
    public void PageAppSettingsReader_rejects_more_than_sixteen_extensions()
    {
        string exts = string.Join(", ", Enumerable.Range(1, 17).Select(i => $"\".ext{i}\""));
        string json = WithExtraProperty(ValidPageAppJson, $"\"open_file_extensions\": [{exts}]");
        Assert.False(ReadPageApp(json).IsSuccess);
    }

    [Fact]
    public void PageAppArgvBuilder_replaces_exact_placeholders_only()
    {
        PageAppActionSpec spec = new PageAppActionSpec(
            ["{python}", "C:\\Example\\backend.py", "--literal={python}", "--req={request}", "{request}"],
            60,
            true);

        IReadOnlyList<string> argv = PageAppArgvBuilder.Build(spec, "C:\\Example\\python.exe", "C:\\Temp\\req.json");

        Assert.Equal(
            ["C:\\Example\\python.exe", "C:\\Example\\backend.py", "--literal={python}", "--req={request}", "C:\\Temp\\req.json"],
            argv);

        Assert.Throws<ArgumentNullException>(() => PageAppArgvBuilder.Build(null!, "p", "r"));
        Assert.Throws<ArgumentNullException>(() => PageAppArgvBuilder.Build(spec, null!, "r"));
        Assert.Throws<ArgumentNullException>(() => PageAppArgvBuilder.Build(spec, "p", null!));
    }

    [Theory]
    [InlineData("choose-folder", true)]
    [InlineData("choose-file", true)]
    [InlineData("save-file", true)]
    [InlineData("reveal", true)]
    [InlineData("open-recent", true)]
    [InlineData("cancel", true)]
    [InlineData("confirm", true)]
    [InlineData("open-file", true)]
    [InlineData("open-url", true)]
    [InlineData("open-settings", true)]
    [InlineData("sync-window", true)]
    [InlineData("open-secret-sheet", true)]
    [InlineData("secret-status", true)]
    [InlineData("render-pdf", true)]
    [InlineData("run-scan", false)]
    [InlineData("", false)]
    public void PageAppMessage_IsNativeAction_matches_fourteen_reserved_names(string action, bool expected)
    {
        Assert.Equal(expected, PageAppMessage.IsNativeAction(action));
    }

    [Fact]
    public void PageAppMessage_Parse_accepts_valid_message_and_preserves_request_json()
    {
        Assert.Equal(4 * 1024 * 1024, PageAppMessage.MaxMessageBytes);
        Assert.Throws<ArgumentNullException>(() => PageAppMessage.IsNativeAction(null!));
        Assert.Throws<ArgumentNullException>(() => PageAppMessage.Parse(null!));

        string raw = """{"id":"req-01AZ","action":"run-scan","request":{"path":"C:\\Example","nested":{"n":1}}}""";
        Result<PageAppMessage> result = PageAppMessage.Parse(raw);

        Assert.True(result.IsSuccess);
        PageAppMessage message = Assert.IsType<PageAppMessage>(result.Value);
        Assert.Equal("req-01AZ", message.Id);
        Assert.Equal("run-scan", message.Action);
        Assert.Equal("""{"path":"C:\\Example","nested":{"n":1}}""", message.RequestJson);
    }

    [Theory]
    [InlineData("not json")]
    [InlineData("[]")]
    [InlineData("{\"action\":\"run\",\"request\":{}}")]
    [InlineData("{\"id\":123,\"action\":\"run\",\"request\":{}}")]
    [InlineData("{\"id\":\"\",\"action\":\"run\",\"request\":{}}")]
    [InlineData("{\"id\":\"bad_id\",\"action\":\"run\",\"request\":{}}")]
    [InlineData("{\"id\":\"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\",\"action\":\"run\",\"request\":{}}")]
    [InlineData("{\"id\":\"1\",\"request\":{}}")]
    [InlineData("{\"id\":\"1\",\"action\":123,\"request\":{}}")]
    [InlineData("{\"id\":\"1\",\"action\":\"   \",\"request\":{}}")]
    [InlineData("{\"id\":\"1\",\"action\":\"bad\\u0007\",\"request\":{}}")]
    [InlineData("{\"id\":\"1\",\"action\":\"run\"}")]
    [InlineData("{\"id\":\"1\",\"action\":\"run\",\"request\":[]}")]
    [InlineData("{\"id\":\"1\",\"action\":\"run\",\"request\":\"str\"}")]
    public void PageAppMessage_Parse_rejects_malformed_messages(string raw)
    {
        Assert.False(PageAppMessage.Parse(raw).IsSuccess);
    }

    [Fact]
    public void PageAppMessage_Parse_rejects_oversized_payload()
    {
        string oversized = new string('a', PageAppMessage.MaxMessageBytes + 1);
        Assert.False(PageAppMessage.Parse(oversized).IsSuccess);
    }

    [Fact]
    public void PageAppReplyShaper_Success_and_Error_format_expected_envelopes()
    {
        string okJson = PageAppReplyShaper.Success("id-1", """{"schema":1,"data":[1,2]}""");
        using (JsonDocument doc = JsonDocument.Parse(okJson))
        {
            Assert.Equal("id-1", doc.RootElement.GetProperty("id").GetString());
            Assert.True(doc.RootElement.GetProperty("ok").GetBoolean());
            Assert.Equal(1, doc.RootElement.GetProperty("reply").GetProperty("schema").GetInt32());
        }

        string errJson = PageAppReplyShaper.Error("id-2", "invalid", "Bad request");
        using (JsonDocument doc = JsonDocument.Parse(errJson))
        {
            Assert.Equal("id-2", doc.RootElement.GetProperty("id").GetString());
            Assert.False(doc.RootElement.GetProperty("ok").GetBoolean());
            Assert.Equal("invalid", doc.RootElement.GetProperty("error").GetProperty("kind").GetString());
            Assert.Equal("Bad request", doc.RootElement.GetProperty("error").GetProperty("detail").GetString());
        }

        string nullIdErr = PageAppReplyShaper.Error(null, "invalid", "No id");
        using (JsonDocument doc = JsonDocument.Parse(nullIdErr))
        {
            Assert.Equal(JsonValueKind.Null, doc.RootElement.GetProperty("id").ValueKind);
        }

        Assert.Throws<ArgumentNullException>(() => PageAppReplyShaper.Success(null!, "{}"));
        Assert.Throws<ArgumentNullException>(() => PageAppReplyShaper.Success("id", null!));
        Assert.Throws<ArgumentException>(() => PageAppReplyShaper.Success("id", "not json"));
        Assert.Throws<ArgumentException>(() => PageAppReplyShaper.Success("id", "[]"));
        Assert.Throws<ArgumentNullException>(() => PageAppReplyShaper.Error("id", null!, "d"));
        Assert.Throws<ArgumentNullException>(() => PageAppReplyShaper.Error("id", "k", null!));
    }

    [Fact]
    public void PageAppReplyShaper_ShapeBackendReply_covers_all_outcomes()
    {
        Assert.Throws<ArgumentNullException>(() => PageAppReplyShaper.ShapeBackendReply(null!, string.Empty, false, null, 0, false, false, 100));
        Assert.Throws<ArgumentNullException>(() => PageAppReplyShaper.ShapeBackendReply("id", null!, false, null, 0, false, false, 100));

        string canceled = PageAppReplyShaper.ShapeBackendReply("id-1", """{"schema":1}""", true, "err", 0, true, true, 1024);
        AssertError(canceled, "id-1", "canceled", "The action was canceled.");

        string timedOut = PageAppReplyShaper.ShapeBackendReply("id-2", """{"schema":1}""", true, "err", 0, true, false, 1024);
        AssertError(timedOut, "id-2", "timeout", "The action timed out.");

        string truncated = PageAppReplyShaper.ShapeBackendReply("id-3", """{"schema":1}""", true, "err", 0, false, false, 4096);
        AssertError(truncated, "id-3", "backend", "The reply exceeded the 4096 byte limit.");

        string successZero = PageAppReplyShaper.ShapeBackendReply("id-4", "  {\"schema\":1,\"v\":2}  \n", false, null, 0, false, false, 4096);
        using (JsonDocument doc = JsonDocument.Parse(successZero))
        {
            Assert.True(doc.RootElement.GetProperty("ok").GetBoolean());
            Assert.Equal(2, doc.RootElement.GetProperty("reply").GetProperty("v").GetInt32());
        }

        string successNonZero = PageAppReplyShaper.ShapeBackendReply("id-5", """{"schema":1,"ok":false}""", false, "warn", 1, false, false, 4096);
        using (JsonDocument doc = JsonDocument.Parse(successNonZero))
        {
            Assert.True(doc.RootElement.GetProperty("ok").GetBoolean());
            Assert.False(doc.RootElement.GetProperty("reply").GetProperty("ok").GetBoolean());
        }

        string badWithStderr = PageAppReplyShaper.ShapeBackendReply("id-6", "not json", false, "boom on stderr", 2, false, false, 4096);
        AssertError(badWithStderr, "id-6", "backend", "boom on stderr");

        string badNoStderr = PageAppReplyShaper.ShapeBackendReply("id-7", """{"schema":2}""", false, "   ", 7, false, false, 4096);
        AssertError(badNoStderr, "id-7", "backend", "The backend exited with status 7 and printed no reply.");

        string badMissingSchema = PageAppReplyShaper.ShapeBackendReply("id-8", "{}", false, null, 1, false, false, 4096);
        AssertError(badMissingSchema, "id-8", "backend", "The backend exited with status 1 and printed no reply.");

        string badArray = PageAppReplyShaper.ShapeBackendReply("id-9", "[]", false, null, 1, false, false, 4096);
        AssertError(badArray, "id-9", "backend", "The backend exited with status 1 and printed no reply.");

        string badSchemaType = PageAppReplyShaper.ShapeBackendReply("id-10", """{"schema":"1"}""", false, null, 1, false, false, 4096);
        AssertError(badSchemaType, "id-10", "backend", "The backend exited with status 1 and printed no reply.");
    }

    private static Result<PageAppSettings> ReadPageApp(string json)
    {
        byte[] bytes = Encoding.UTF8.GetBytes(json);
        using MemoryStream stream = new MemoryStream(bytes);
        return PageAppSettingsReader.Read(stream, bytes.Length);
    }

    private static string WithExtraProperty(string baseJson, string extraProperty)
    {
        int closeBrace = baseJson.LastIndexOf('}');
        return string.Concat(baseJson.AsSpan(0, closeBrace), ",\n  ", extraProperty, "\n}");
    }

    private static void AssertError(string envelopeJson, string expectedId, string expectedKind, string expectedDetail)
    {
        using JsonDocument doc = JsonDocument.Parse(envelopeJson);
        Assert.Equal(expectedId, doc.RootElement.GetProperty("id").GetString());
        Assert.False(doc.RootElement.GetProperty("ok").GetBoolean());
        JsonElement error = doc.RootElement.GetProperty("error");
        Assert.Equal(expectedKind, error.GetProperty("kind").GetString());
        Assert.Equal(expectedDetail, error.GetProperty("detail").GetString());
    }
}
