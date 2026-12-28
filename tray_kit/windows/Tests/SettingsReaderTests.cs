using System;
using System.IO;
using System.Text;
using Xunit;

namespace TrayKit.Core.Tests;

public sealed class SettingsReaderTests
{
    private const string ValidJson = """
        {
          "format": 1,
          "display_name": "Example Tool",
          "version": "1.2.3",
          "python": "C:\\Example\\venv\\Scripts\\pythonw.exe",
          "command": "C:\\Example\\tool\\example_tray.py",
          "tray_file": "C:\\Example\\state\\tray.json",
          "attention_key": "items",
          "stale_after_minutes": 90,
          "pages": [
            {"name": "Status", "path": "C:\\Example\\pages\\status.html"},
            {"name": "Findings", "path": "C:\\Example\\pages\\findings.html"}
          ],
          "login_job": "local.example.tray"
        }
        """;

    [Fact]
    public void Read_loads_sample_settings_file()
    {
        string path = SampleLocator.SamplePath("settings.json");
        using FileStream stream = File.OpenRead(path);

        Result<TraySettings> result = SettingsReader.Read(stream, stream.Length);

        Assert.True(result.IsSuccess);
        Assert.Null(result.Error);
        TraySettings settings = Assert.IsType<TraySettings>(result.Value);
        Assert.Equal("Example Tool", settings.DisplayName);
        Assert.Equal("1.2.3", settings.Version);
        Assert.Equal("C:\\Example\\venv\\Scripts\\pythonw.exe", settings.Python);
        Assert.Equal("C:\\Example\\tool\\example_tray.py", settings.Command);
        Assert.Equal("C:\\Example\\state\\tray.json", settings.TrayFile);
        Assert.Equal("items", settings.AttentionKey);
        Assert.Equal(90, settings.StaleAfterMinutes);
        Assert.Equal("local.example.tray", settings.LoginJob);
        Assert.Equal(2, settings.Pages.Count);
        Assert.Equal(new TrayPage("Status", "C:\\Example\\pages\\status.html"), settings.Pages[0]);
        Assert.Equal(new TrayPage("Findings", "C:\\Example\\pages\\findings.html"), settings.Pages[1]);
        Assert.Null(settings.IconSmall);
        Assert.Null(settings.IconLarge);
        Assert.Empty(settings.Actions);
    }

    [Fact]
    public void Read_accepts_utf8_bom_and_ignores_unknown_extra_keys()
    {
        string json = """
            {
              "format": 1,
              "display_name": "Example Tool",
              "version": "1.0.0",
              "python": "C:\\Example\\pythonw.exe",
              "command": "C:\\Example\\tray.py",
              "tray_file": "C:\\Example\\tray.json",
              "attention_key": "items",
              "stale_after_minutes": 15,
              "pages": [],
              "login_job": "local.example.tray",
              "extra_key": {"nested": true}
            }
            """;
        byte[] payload = Encoding.UTF8.GetBytes(json);
        byte[] withBom = new byte[3 + payload.Length];
        withBom[0] = 0xEF;
        withBom[1] = 0xBB;
        withBom[2] = 0xBF;
        Buffer.BlockCopy(payload, 0, withBom, 3, payload.Length);

        using MemoryStream stream = new MemoryStream(withBom);
        Result<TraySettings> result = SettingsReader.Read(stream, withBom.Length);

        Assert.True(result.IsSuccess);
        Assert.Empty(result.Value!.Pages);
    }

    [Fact]
    public void Read_rejects_oversized_length_and_negative_length()
    {
        using MemoryStream empty = new MemoryStream();
        Assert.False(SettingsReader.Read(empty, -1).IsSuccess);
        Assert.False(SettingsReader.Read(empty, (1024 * 1024) + 1).IsSuccess);
    }

    [Fact]
    public void Read_rejects_stream_exceeding_one_mib()
    {
        byte[] oversized = new byte[(1024 * 1024) + 1];
        Array.Fill(oversized, (byte)' ');
        using MemoryStream stream = new MemoryStream(oversized);

        Result<TraySettings> result = SettingsReader.Read(stream, 100);

        Assert.False(result.IsSuccess);
    }

    [Fact]
    public void Read_rejects_io_exception()
    {
        using Stream stream = new FailingStream();

        Result<TraySettings> result = SettingsReader.Read(stream, 10);

        Assert.False(result.IsSuccess);
    }

    [Fact]
    public void Read_rejects_invalid_utf8()
    {
        byte[] badUtf8 = [0xFF, 0xFE, 0x00];
        using MemoryStream stream = new MemoryStream(badUtf8);

        Result<TraySettings> result = SettingsReader.Read(stream, badUtf8.Length);

        Assert.False(result.IsSuccess);
    }

    [Theory]
    [InlineData("not json")]
    [InlineData("[]")]
    [InlineData("42")]
    [InlineData("{}")]
    public void Read_rejects_invalid_json_or_non_object_root(string json)
    {
        Result<TraySettings> result = ReadString(json);
        Assert.False(result.IsSuccess);
    }

    [Theory]
    [InlineData("\"1\"")]
    [InlineData("1.0")]
    [InlineData("true")]
    [InlineData("0")]
    [InlineData("2")]
    [InlineData("null")]
    public void Read_rejects_bad_format_values(string formatLiteral)
    {
        string json = ValidJson.Replace("\"format\": 1", $"\"format\": {formatLiteral}", StringComparison.Ordinal);
        Assert.False(ReadString(json).IsSuccess);
    }

    [Theory]
    [InlineData("display_name")]
    [InlineData("version")]
    [InlineData("python")]
    [InlineData("command")]
    [InlineData("tray_file")]
    [InlineData("attention_key")]
    [InlineData("login_job")]
    public void Read_rejects_missing_or_non_string_required_keys(string key)
    {
        string wrongType = ValidJson.Replace($"\"{key}\": \"", $"\"{key}\": 123, \"_unused\": \"", StringComparison.Ordinal);
        Assert.False(ReadString(wrongType).IsSuccess);

        string renamed = ValidJson.Replace($"\"{key}\"", $"\"missing_{key}\"", StringComparison.Ordinal);
        Assert.False(ReadString(renamed).IsSuccess);
    }

    [Theory]
    [InlineData("0")]
    [InlineData("-5")]
    [InlineData("1.0")]
    [InlineData("true")]
    [InlineData("\"90\"")]
    [InlineData("null")]
    public void Read_rejects_non_positive_or_non_integer_stale_after_minutes(string valueLiteral)
    {
        string json = ValidJson.Replace("\"stale_after_minutes\": 90", $"\"stale_after_minutes\": {valueLiteral}", StringComparison.Ordinal);
        Assert.False(ReadString(json).IsSuccess);
    }

    [Fact]
    public void Read_rejects_missing_stale_after_minutes()
    {
        string json = ValidJson.Replace("\"stale_after_minutes\": 90,", string.Empty, StringComparison.Ordinal);
        Assert.False(ReadString(json).IsSuccess);
    }

    [Theory]
    [InlineData("{}")]
    [InlineData("[\"not an object\"]")]
    [InlineData("[{\"name\": \"Status\"}]")]
    [InlineData("[{\"path\": \"C:\\\\Example\\\\status.html\"}]")]
    [InlineData("[{\"name\": 1, \"path\": \"C:\\\\Example\\\\status.html\"}]")]
    [InlineData("[{\"name\": \"Status\", \"path\": 1}]")]
    public void Read_rejects_malformed_pages(string pagesLiteral)
    {
        int start = ValidJson.IndexOf("\"pages\": [", StringComparison.Ordinal);
        int end = ValidJson.IndexOf("],", start, StringComparison.Ordinal);
        string json = string.Concat(ValidJson.AsSpan(0, start), "\"pages\": ", pagesLiteral, ValidJson.AsSpan(end + 1));

        Assert.False(ReadString(json).IsSuccess);
    }

    [Fact]
    public void Read_rejects_missing_pages()
    {
        int start = ValidJson.IndexOf("\"pages\": [", StringComparison.Ordinal);
        int end = ValidJson.IndexOf("],", start, StringComparison.Ordinal);
        string json = string.Concat(ValidJson.AsSpan(0, start), ValidJson.AsSpan(end + 2));

        Assert.False(ReadString(json).IsSuccess);
    }

    [Theory]
    [InlineData("python", "python.exe")]
    [InlineData("python", "C:\\\\Example\\\\python.bat")]
    [InlineData("python", "C:\\\\Example\\\\python.cmd")]
    [InlineData("python", "\\\\\\\\server\\\\share\\\\python.exe")]
    [InlineData("python", "C:\\\\Example\\\\..\\\\python.exe")]
    [InlineData("command", "relative\\\\tray.py")]
    [InlineData("command", "\\\\\\\\server\\\\share\\\\tray.py")]
    [InlineData("tray_file", "relative\\\\tray.json")]
    [InlineData("tray_file", "C:\\\\Example\\\\..\\\\tray.json")]
    [InlineData("login_job", "bad job name")]
    [InlineData("login_job", "../escape")]
    [InlineData("display_name", "")]
    [InlineData("display_name", "Tool\\u0007Name")]
    [InlineData("display_name", "Tool\\u202eName")]
    public void Read_rejects_unsafe_paths_executables_job_names_and_controls(string key, string badValue)
    {
        string pattern = $"\"{key}\": \"";
        int start = ValidJson.IndexOf(pattern, StringComparison.Ordinal);
        int valueStart = start + pattern.Length;
        int valueEnd = ValidJson.IndexOf('"', valueStart);
        string json = string.Concat(ValidJson.AsSpan(0, valueStart), badValue, ValidJson.AsSpan(valueEnd));

        Assert.False(ReadString(json).IsSuccess);
    }

    [Theory]
    [InlineData("[{\"name\": \"Status\", \"path\": \"relative\\\\status.html\"}]")]
    [InlineData("[{\"name\": \"Status\", \"path\": \"\\\\\\\\server\\\\share\\\\status.html\"}]")]
    [InlineData("[{\"name\": \"Status\", \"path\": \"//server/share/status.html\"}]")]
    [InlineData("[{\"name\": \"Status\", \"path\": \"C:\\\\Example\\\\..\\\\status.html\"}]")]
    [InlineData("[{\"name\": \"Bad\\u0000Name\", \"path\": \"C:\\\\Example\\\\status.html\"}]")]
    public void Read_rejects_unsafe_page_entries(string pagesLiteral)
    {
        int start = ValidJson.IndexOf("\"pages\": [", StringComparison.Ordinal);
        int end = ValidJson.IndexOf("],", start, StringComparison.Ordinal);
        string json = string.Concat(ValidJson.AsSpan(0, start), "\"pages\": ", pagesLiteral, ValidJson.AsSpan(end + 1));

        Assert.False(ReadString(json).IsSuccess);
    }

    [Fact]
    public void Read_accepts_posix_rooted_paths()
    {
        string json = """
            {
              "format": 1,
              "display_name": "Example Tool",
              "version": "1.0.0",
              "python": "/opt/example/python.exe",
              "command": "/opt/example/tray.py",
              "tray_file": "C:/Example/tray.json",
              "attention_key": "items",
              "stale_after_minutes": 15,
              "pages": [{"name": "Status", "path": "/opt/example/status.html"}],
              "login_job": "local.example.tray"
            }
            """;

        Assert.True(ReadString(json).IsSuccess);
    }

    [Fact]
    public void Read_loads_optional_icon_small_and_icon_large_when_both_present()
    {
        string json = """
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
              "login_job": "local.example.tray",
              "icon_small": "C:\\Example\\icons\\small.png",
              "icon_large": "C:\\Example\\icons\\large.png"
            }
            """;

        Result<TraySettings> result = ReadString(json);

        Assert.True(result.IsSuccess);
        TraySettings settings = Assert.IsType<TraySettings>(result.Value);
        Assert.Equal("C:\\Example\\icons\\small.png", settings.IconSmall);
        Assert.Equal("C:\\Example\\icons\\large.png", settings.IconLarge);
    }

    [Theory]
    [InlineData("\"icon_small\": \"C:\\\\Example\\\\icons\\\\small.png\"")]
    [InlineData("\"icon_large\": \"C:\\\\Example\\\\icons\\\\large.png\"")]
    public void Read_rejects_when_only_one_icon_path_is_set(string iconProperty)
    {
        string json = ValidJson.Replace(
            "\"login_job\": \"local.example.tray\"",
            $"\"login_job\": \"local.example.tray\",\n  {iconProperty}",
            StringComparison.Ordinal);

        Result<TraySettings> result = ReadString(json);

        Assert.False(result.IsSuccess);
        Assert.Equal("Settings icon_small and icon_large must both be set or both be omitted.", result.Error);
    }

    [Theory]
    [InlineData("123", "\"C:\\\\Example\\\\icons\\\\large.png\"")]
    [InlineData("\"C:\\\\Example\\\\icons\\\\small.png\"", "456")]
    [InlineData("null", "\"C:\\\\Example\\\\icons\\\\large.png\"")]
    [InlineData("\"relative\\\\small.png\"", "\"C:\\\\Example\\\\icons\\\\large.png\"")]
    [InlineData("\"C:\\\\Example\\\\icons\\\\small.png\"", "\"relative\\\\large.png\"")]
    [InlineData("\"\\\\\\\\server\\\\share\\\\small.png\"", "\"C:\\\\Example\\\\icons\\\\large.png\"")]
    [InlineData("\"C:\\\\Example\\\\icons\\\\small.png\"", "\"//server/share/large.png\"")]
    [InlineData("\"C:\\\\Example\\\\..\\\\small.png\"", "\"C:\\\\Example\\\\icons\\\\large.png\"")]
    [InlineData("\"C:\\\\Example\\\\icons\\\\small.png\"", "\"C:\\\\Example\\\\..\\\\large.png\"")]
    public void Read_rejects_non_string_or_unsafe_icon_paths(string iconSmallLiteral, string iconLargeLiteral)
    {
        string json = ValidJson.Replace(
            "\"login_job\": \"local.example.tray\"",
            $"\"login_job\": \"local.example.tray\",\n  \"icon_small\": {iconSmallLiteral},\n  \"icon_large\": {iconLargeLiteral}",
            StringComparison.Ordinal);

        Result<TraySettings> result = ReadString(json);

        Assert.False(result.IsSuccess);
        Assert.Equal("Settings paths must be absolute local paths without traversal.", result.Error);
    }

    [Fact]
    public void Read_loads_valid_command_open_and_page_app_actions()
    {
        string actionsJson = """
            "actions": [
              {
                "name": "Run check",
                "kind": "command",
                "command": "C:\\Example\\tool\\run_check.py",
                "args": ["--quick", "--format=json"],
                "timeout_seconds": 120,
                "busy_label": "Checking..."
              },
              {
                "name": "Refresh",
                "kind": "command",
                "command": "C:\\Example\\tool\\refresh.py"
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
        string json = ValidJson.Replace(
            "\"login_job\": \"local.example.tray\"",
            $"\"login_job\": \"local.example.tray\",\n  {actionsJson}",
            StringComparison.Ordinal);

        Result<TraySettings> result = ReadString(json);

        Assert.True(result.IsSuccess);
        TraySettings settings = Assert.IsType<TraySettings>(result.Value);
        Assert.Equal(4, settings.Actions.Count);

        TrayAction first = settings.Actions[0];
        Assert.Equal(new TrayAction("Run check", TrayActionKind.Command, "C:\\Example\\tool\\run_check.py", first.Args, 120, "Checking..."), first);
        Assert.Equal(["--quick", "--format=json"], first.Args);
        Assert.Null(first.WebRoot);

        TrayAction second = settings.Actions[1];
        Assert.Equal(new TrayAction("Refresh", TrayActionKind.Command, "C:\\Example\\tool\\refresh.py", second.Args, 300, "Refresh\u2026"), second);
        Assert.Empty(second.Args);

        TrayAction third = settings.Actions[2];
        Assert.Equal(new TrayAction("Open log", TrayActionKind.Open, "C:\\Example\\state\\tool.log", third.Args, 0, string.Empty), third);
        Assert.Empty(third.Args);

        TrayAction fourth = settings.Actions[3];
        Assert.Equal("Open dashboard", fourth.Name);
        Assert.Equal(TrayActionKind.PageApp, fourth.Kind);
        Assert.Equal("C:\\Example\\app\\page-app.json", fourth.Target);
        Assert.Empty(fourth.Args);
        Assert.Equal(0, fourth.TimeoutSeconds);
        Assert.Equal(string.Empty, fourth.BusyLabel);
        Assert.Equal("C:\\Example\\app\\web", fourth.WebRoot);
    }

    [Theory]
    [InlineData("{}")]
    [InlineData("null")]
    [InlineData("[\"not an object\"]")]
    [InlineData("[{\"kind\": \"open\", \"path\": \"C:\\\\Example\\\\a.log\"}]")]
    [InlineData("[{\"name\": \"\", \"kind\": \"open\", \"path\": \"C:\\\\Example\\\\a.log\"}]")]
    [InlineData("[{\"name\": \"Bad\\u0007Name\", \"kind\": \"open\", \"path\": \"C:\\\\Example\\\\a.log\"}]")]
    [InlineData("[{\"name\": \"Open\"}]")]
    [InlineData("[{\"name\": \"Open\", \"kind\": \"unknown\", \"path\": \"C:\\\\Example\\\\a.log\"}]")]
    [InlineData("[{\"name\": \"Open\", \"kind\": \"open\"}]")]
    [InlineData("[{\"name\": \"Open\", \"kind\": \"open\", \"path\": \"relative\\\\a.log\"}]")]
    [InlineData("[{\"name\": \"Open\", \"kind\": \"open\", \"path\": \"C:\\\\Example\\\\..\\\\a.log\"}]")]
    [InlineData("[{\"name\": \"Run\", \"kind\": \"command\"}]")]
    [InlineData("[{\"name\": \"Run\", \"kind\": \"command\", \"command\": \"relative\\\\run.py\"}]")]
    [InlineData("[{\"name\": \"Run\", \"kind\": \"command\", \"command\": \"C:\\\\Example\\\\run.py\", \"args\": \"--flag\"}]")]
    [InlineData("[{\"name\": \"Run\", \"kind\": \"command\", \"command\": \"C:\\\\Example\\\\run.py\", \"args\": [123]}]")]
    [InlineData("[{\"name\": \"Run\", \"kind\": \"command\", \"command\": \"C:\\\\Example\\\\run.py\", \"args\": [\"bad\\u0007arg\"]}]")]
    [InlineData("[{\"name\": \"Run\", \"kind\": \"command\", \"command\": \"C:\\\\Example\\\\run.py\", \"timeout_seconds\": 0}]")]
    [InlineData("[{\"name\": \"Run\", \"kind\": \"command\", \"command\": \"C:\\\\Example\\\\run.py\", \"timeout_seconds\": -5}]")]
    [InlineData("[{\"name\": \"Run\", \"kind\": \"command\", \"command\": \"C:\\\\Example\\\\run.py\", \"timeout_seconds\": 1.5}]")]
    [InlineData("[{\"name\": \"Run\", \"kind\": \"command\", \"command\": \"C:\\\\Example\\\\run.py\", \"timeout_seconds\": \"60\"}]")]
    [InlineData("[{\"name\": \"Run\", \"kind\": \"command\", \"command\": \"C:\\\\Example\\\\run.py\", \"busy_label\": 42}]")]
    [InlineData("[{\"name\": \"Run\", \"kind\": \"command\", \"command\": \"C:\\\\Example\\\\run.py\", \"busy_label\": \"\"}]")]
    [InlineData("[{\"name\": \"Run\", \"kind\": \"command\", \"command\": \"C:\\\\Example\\\\run.py\", \"busy_label\": \"Bad\\u0007Label\"}]")]
    [InlineData("[{\"name\": \"App\", \"kind\": \"page_app\", \"web_root\": \"C:\\\\Example\\\\web\"}]")]
    [InlineData("[{\"name\": \"App\", \"kind\": \"page_app\", \"settings_path\": \"relative\\\\page-app.json\", \"web_root\": \"C:\\\\Example\\\\web\"}]")]
    [InlineData("[{\"name\": \"App\", \"kind\": \"page_app\", \"settings_path\": \"C:\\\\Example\\\\..\\\\page-app.json\", \"web_root\": \"C:\\\\Example\\\\web\"}]")]
    [InlineData("[{\"name\": \"App\", \"kind\": \"page_app\", \"settings_path\": \"C:\\\\Example\\\\page-app.json\"}]")]
    [InlineData("[{\"name\": \"App\", \"kind\": \"page_app\", \"settings_path\": \"C:\\\\Example\\\\page-app.json\", \"web_root\": \"relative\\\\web\"}]")]
    [InlineData("[{\"name\": \"App\", \"kind\": \"page_app\", \"settings_path\": \"C:\\\\Example\\\\page-app.json\", \"web_root\": \"C:\\\\Example\\\\..\\\\web\"}]")]
    public void Read_rejects_malformed_actions(string actionsLiteral)
    {
        string json = ValidJson.Replace(
            "\"login_job\": \"local.example.tray\"",
            $"\"login_job\": \"local.example.tray\",\n  \"actions\": {actionsLiteral}",
            StringComparison.Ordinal);

        Result<TraySettings> result = ReadString(json);

        Assert.False(result.IsSuccess);
        Assert.Equal("Settings actions must be an array of valid action objects.", result.Error);
    }

    [Fact]
    public void TraySettings_positional_constructor_defaults_actions_to_empty()
    {
        TraySettings settings = new TraySettings("Example Tool", "1.0.0", "C:\\Example\\pythonw.exe", "C:\\Example\\tray.py", "C:\\Example\\tray.json", "items", 60, [], "local.example.tray");

        Assert.Empty(settings.Actions);
    }

    private static Result<TraySettings> ReadString(string json)
    {
        byte[] bytes = Encoding.UTF8.GetBytes(json);
        using MemoryStream stream = new MemoryStream(bytes);
        return SettingsReader.Read(stream, bytes.Length);
    }

    private sealed class FailingStream : Stream
    {
        public override bool CanRead => true;

        public override bool CanSeek => false;

        public override bool CanWrite => false;

        public override long Length => throw new NotSupportedException();

        public override long Position
        {
            get => throw new NotSupportedException();
            set => throw new NotSupportedException();
        }

        public override void Flush() => throw new NotSupportedException();

        public override int Read(byte[] buffer, int offset, int count) => throw new IOException("disk read error");

        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();

        public override void SetLength(long value) => throw new NotSupportedException();

        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
    }
}
