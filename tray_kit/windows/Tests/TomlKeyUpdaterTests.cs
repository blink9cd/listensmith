using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using Xunit;

namespace TrayKit.Core.Tests;

public sealed class TomlKeyUpdaterTests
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
            }
          }
        }
        """;

    [Fact]
    public void PageAppSettingsReader_parses_shared_toml_key_secrets_with_underscore_ids()
    {
        string secretsProp = """
            "secrets": [
              {
                "id": "genius_access_token",
                "label": "Genius Token",
                "target": "~/.config/lyricsmith/config.toml",
                "format": "toml_key",
                "section": "lyrics",
                "key": "genius_access_token"
              },
              {
                "id": "musicbrainz_contact",
                "label": "MusicBrainz Contact",
                "target": "~/.config/lyricsmith/CONFIG.toml",
                "format": "toml_key",
                "section": "musicbrainz",
                "key": "contact"
              },
              {
                "id": "raw_explicit",
                "label": "Raw Explicit",
                "target": "~/.config/lyricsmith/raw.txt",
                "format": "raw",
                "env_key": null,
                "section": null,
                "key": null
              },
              {
                "id": "env_explicit",
                "label": "Env Explicit",
                "target": "~/.config/lyricsmith/api.env",
                "format": "env",
                "env_key": "API_KEY"
              }
            ]
            """;

        Result<PageAppSettings> result = ReadPageApp(WithExtraProperty(BasePageAppJson, secretsProp));

        Assert.True(result.IsSuccess);
        IReadOnlyList<PageAppSecretSpec> secrets = result.Value!.Secrets;
        Assert.Equal(4, secrets.Count);

        Assert.Equal("genius_access_token", secrets[0].Id);
        Assert.Equal(PageAppSecretFormat.TomlKey, secrets[0].Format);
        Assert.Equal("lyrics", secrets[0].Section);
        Assert.Equal("genius_access_token", secrets[0].Key);
        Assert.Null(secrets[0].EnvKey);

        Assert.Equal("musicbrainz_contact", secrets[1].Id);
        Assert.Equal(PageAppSecretFormat.TomlKey, secrets[1].Format);
        Assert.Equal("musicbrainz", secrets[1].Section);
        Assert.Equal("contact", secrets[1].Key);

        Assert.Equal(PageAppSecretFormat.Raw, secrets[2].Format);
        Assert.Null(secrets[2].Section);
        Assert.Null(secrets[2].Key);

        Assert.Equal(PageAppSecretFormat.Env, secrets[3].Format);
        Assert.Equal("API_KEY", secrets[3].EnvKey);
    }

    [Theory]
    [InlineData("""{"id": "a", "label": "A", "target": "~/.app/a.toml", "format": 123}""")]
    [InlineData("""{"id": "a", "label": "A", "target": "~/.app/a.toml", "format": "ini"}""")]
    [InlineData("""{"id": "a", "label": "A", "target": "~/.app/a.toml", "format": "raw", "env_key": "KEY"}""")]
    [InlineData("""{"id": "a", "label": "A", "target": "~/.app/a.toml", "format": "raw", "section": "s"}""")]
    [InlineData("""{"id": "a", "label": "A", "target": "~/.app/a.toml", "format": "raw", "key": "k"}""")]
    [InlineData("""{"id": "a", "label": "A", "target": "~/.app/a.toml", "format": "env"}""")]
    [InlineData("""{"id": "a", "label": "A", "target": "~/.app/a.toml", "format": "env", "env_key": "KEY", "section": "s"}""")]
    [InlineData("""{"id": "a", "label": "A", "target": "~/.app/a.toml", "format": "env", "env_key": "KEY", "key": "k"}""")]
    [InlineData("""{"id": "a", "label": "A", "target": "~/.app/a.toml", "format": "toml_key", "key": "k"}""")]
    [InlineData("""{"id": "a", "label": "A", "target": "~/.app/a.toml", "format": "toml_key", "section": "s"}""")]
    [InlineData("""{"id": "a", "label": "A", "target": "~/.app/a.toml", "format": "toml_key", "section": "", "key": "k"}""")]
    [InlineData("""{"id": "a", "label": "A", "target": "~/.app/a.toml", "format": "toml_key", "section": "s", "key": ""}""")]
    [InlineData("""{"id": "a", "label": "A", "target": "~/.app/a.toml", "format": "toml_key", "section": "bad.sec", "key": "k"}""")]
    [InlineData("""{"id": "a", "label": "A", "target": "~/.app/a.toml", "format": "toml_key", "section": "s", "key": "bad key"}""")]
    [InlineData("""{"id": "a", "label": "A", "target": "~/.app/a.toml", "format": "toml_key", "section": 123, "key": "k"}""")]
    [InlineData("""{"id": "a", "label": "A", "target": "~/.app/a.toml", "format": "toml_key", "section": "s", "key": 123}""")]
    [InlineData("""{"id": "a", "label": "A", "target": "~/.app/a.toml", "format": "toml_key", "section": "s", "key": "k", "env_key": "KEY"}""")]
    [InlineData("""{"id": "a", "label": "A", "target": "~/.app/a.toml", "section": "s"}""")]
    [InlineData("""{"id": "a", "label": "A", "target": "~/.app/a.toml", "key": "k"}""")]
    public void PageAppSettingsReader_rejects_invalid_toml_key_or_format_combinations(string secretJson)
    {
        string json = WithExtraProperty(BasePageAppJson, $"\"secrets\": [{secretJson}]");

        Assert.False(ReadPageApp(json).IsSuccess);
    }

    [Fact]
    public void PageAppSettingsReader_rejects_overlong_toml_section_or_key()
    {
        string overlong = new string('a', 65);
        string badSection = $$""" "secrets": [{"id": "a", "label": "A", "target": "~/.app/a.toml", "format": "toml_key", "section": "{{overlong}}", "key": "k"}] """;
        string badKey = $$""" "secrets": [{"id": "a", "label": "A", "target": "~/.app/a.toml", "format": "toml_key", "section": "s", "key": "{{overlong}}"}] """;

        Assert.False(ReadPageApp(WithExtraProperty(BasePageAppJson, badSection)).IsSuccess);
        Assert.False(ReadPageApp(WithExtraProperty(BasePageAppJson, badKey)).IsSuccess);
    }

    [Fact]
    public void PageAppSettingsReader_rejects_duplicate_toml_key_and_mixed_format_on_same_target()
    {
        string dupToml = """
            "secrets": [
              {"id": "one", "label": "One", "target": "~/.app/Config.toml", "format": "toml_key", "section": "s", "key": "k"},
              {"id": "two", "label": "Two", "target": "~/.app/config.toml", "format": "toml_key", "section": "s", "key": "k"}
            ]
            """;
        Assert.False(ReadPageApp(WithExtraProperty(BasePageAppJson, dupToml)).IsSuccess);

        string mixedRawThenToml = """
            "secrets": [
              {"id": "one", "label": "One", "target": "~/.app/config.toml"},
              {"id": "two", "label": "Two", "target": "~/.app/config.toml", "format": "toml_key", "section": "s", "key": "k"}
            ]
            """;
        Assert.False(ReadPageApp(WithExtraProperty(BasePageAppJson, mixedRawThenToml)).IsSuccess);

        string mixedTomlThenRaw = """
            "secrets": [
              {"id": "one", "label": "One", "target": "~/.app/config.toml", "format": "toml_key", "section": "s", "key": "k"},
              {"id": "two", "label": "Two", "target": "~/.app/config.toml"}
            ]
            """;
        Assert.False(ReadPageApp(WithExtraProperty(BasePageAppJson, mixedTomlThenRaw)).IsSuccess);
    }

    [Fact]
    public void HasValue_detects_basic_and_literal_strings_and_ignores_comments_and_other_sections()
    {
        string toml = """
            # global comment
            token = "outside"

            [[lyrics]]
            token = "array-table"

            [lyrics] # inline comment
            # token = "commented-out"
            not_an_assignment
            short_val = x
            empty_basic = ""
            empty_literal = ''
            unquoted = 123
            malformed_basic = "unterminated
            malformed_literal = 'unterminated
            trailing_junk = "ok" junk
            trailing_literal_junk = 'ok' junk
            token = "abc\"def\\ghi" # inline comment
            literal_key = 'single-quoted' # inline
            literal_plain = 'plain-literal'

            [broken_unclosed
            token = "ignored1"

            [lyrics] trailing_junk
            token = "ignored2"

            [musicbrainz]
            contact = "user@example.com"
            """;

        Assert.True(TomlKeyUpdater.HasValue(toml, "lyrics", "token"));
        Assert.True(TomlKeyUpdater.HasValue(toml, "lyrics", "literal_key"));
        Assert.True(TomlKeyUpdater.HasValue(toml, "lyrics", "literal_plain"));
        Assert.True(TomlKeyUpdater.HasValue(toml, "musicbrainz", "contact"));
        Assert.False(TomlKeyUpdater.HasValue(toml, "lyrics", "short_val"));
        Assert.False(TomlKeyUpdater.HasValue(toml, "lyrics", "empty_basic"));
        Assert.False(TomlKeyUpdater.HasValue(toml, "lyrics", "empty_literal"));
        Assert.False(TomlKeyUpdater.HasValue(toml, "lyrics", "unquoted"));
        Assert.False(TomlKeyUpdater.HasValue(toml, "lyrics", "malformed_basic"));
        Assert.False(TomlKeyUpdater.HasValue(toml, "lyrics", "malformed_literal"));
        Assert.False(TomlKeyUpdater.HasValue(toml, "lyrics", "trailing_junk"));
        Assert.False(TomlKeyUpdater.HasValue(toml, "lyrics", "trailing_literal_junk"));
        Assert.False(TomlKeyUpdater.HasValue(toml, "lyrics", "contact"));
        Assert.False(TomlKeyUpdater.HasValue(toml, "missing", "token"));
        Assert.False(TomlKeyUpdater.HasValue(string.Empty, "lyrics", "token"));
    }

    [Fact]
    public void UpsertStringValue_preserves_sibling_keys_comments_and_crlf_line_endings()
    {
        string initial =
            "# Lyricsmith config\r\n" +
            "[lyrics]\r\n" +
            "# Keep this comment\r\n" +
            "genius_access_token = \"old-token\"\r\n" +
            "prefer_synced = true\r\n" +
            "\r\n" +
            "[musicbrainz]\r\n" +
            "contact = \"user@example.com\"\r\n";

        string updated = TomlKeyUpdater.UpsertStringValue(initial, "lyrics", "genius_access_token", "new-token");

        string expected =
            "# Lyricsmith config\r\n" +
            "[lyrics]\r\n" +
            "# Keep this comment\r\n" +
            "genius_access_token = \"new-token\"\r\n" +
            "prefer_synced = true\r\n" +
            "\r\n" +
            "[musicbrainz]\r\n" +
            "contact = \"user@example.com\"\r\n";

        Assert.Equal(expected, updated);
        Assert.True(TomlKeyUpdater.HasValue(updated, "lyrics", "genius_access_token"));
        Assert.True(TomlKeyUpdater.HasValue(updated, "musicbrainz", "contact"));
    }

    [Fact]
    public void UpsertStringValue_inserts_into_existing_section_before_next_section_and_at_eof()
    {
        string beforeNext =
            "[lyrics]\n" +
            "prefer_synced = true\n" +
            "\n" +
            "[musicbrainz]\n" +
            "contact = \"user@example.com\"";

        string withLyricsKey = TomlKeyUpdater.UpsertStringValue(beforeNext, "lyrics", "genius_access_token", "tok1");
        Assert.Equal(
            "[lyrics]\nprefer_synced = true\ngenius_access_token = \"tok1\"\n\n[musicbrainz]\ncontact = \"user@example.com\"",
            withLyricsKey);

        string withMbKey = TomlKeyUpdater.UpsertStringValue(withLyricsKey, "musicbrainz", "app", "test");
        Assert.Equal(
            "[lyrics]\nprefer_synced = true\ngenius_access_token = \"tok1\"\n\n[musicbrainz]\ncontact = \"user@example.com\"\napp = \"test\"\n",
            withMbKey);

        string emptySection = "[lyrics]\n\n[musicbrainz]\ncontact = \"me\"\n";
        string intoEmpty = TomlKeyUpdater.UpsertStringValue(emptySection, "lyrics", "token", "abc");
        Assert.Equal("[lyrics]\ntoken = \"abc\"\n\n[musicbrainz]\ncontact = \"me\"\n", intoEmpty);
    }

    [Fact]
    public void UpsertStringValue_appends_new_section_and_escapes_special_characters()
    {
        string fromEmpty = TomlKeyUpdater.UpsertStringValue(
            string.Empty,
            "lyrics",
            "token",
            "a\\b\"c\nd\re\tf\u0007g\u007Fh");

        Assert.Equal(
            "[lyrics]\ntoken = \"a\\\\b\\\"c\\nd\\re\\tf\\u0007g\\u007Fh\"\n",
            fromEmpty);
        Assert.True(TomlKeyUpdater.HasValue(fromEmpty, "lyrics", "token"));

        string appended = TomlKeyUpdater.UpsertStringValue(fromEmpty, "musicbrainz", "contact", "me@example.com");
        Assert.Equal(
            "[lyrics]\ntoken = \"a\\\\b\\\"c\\nd\\re\\tf\\u0007g\\u007Fh\"\n\n[musicbrainz]\ncontact = \"me@example.com\"\n",
            appended);

        string trailingBlank = "[lyrics]\n\n";
        string appendedAfterBlank = TomlKeyUpdater.UpsertStringValue(trailingBlank, "other", "k", "v");
        Assert.Equal("[lyrics]\n\n[other]\nk = \"v\"\n", appendedAfterBlank);

        string noTrailingNewline = "[lyrics]\na = \"1\"";
        string appendedAfterNoNewline = TomlKeyUpdater.UpsertStringValue(noTrailingNewline, "other", "k", "v");
        Assert.Equal("[lyrics]\na = \"1\"\n\n[other]\nk = \"v\"\n", appendedAfterNoNewline);
    }

    [Fact]
    public void RemoveKey_removes_only_matching_key_in_target_section()
    {
        string content =
            "[lyrics]\n" +
            "# comment\n" +
            "genius_access_token = \"tok\"\n" +
            "prefer_synced = true\n" +
            "\n" +
            "[other]\n" +
            "genius_access_token = \"keep-me\"\n";

        string removed = TomlKeyUpdater.RemoveKey(content, "lyrics", "genius_access_token");

        Assert.Equal(
            "[lyrics]\n# comment\nprefer_synced = true\n\n[other]\ngenius_access_token = \"keep-me\"\n",
            removed);
        Assert.False(TomlKeyUpdater.HasValue(removed, "lyrics", "genius_access_token"));
        Assert.True(TomlKeyUpdater.HasValue(removed, "other", "genius_access_token"));

        Assert.Equal(removed, TomlKeyUpdater.RemoveKey(removed, "lyrics", "missing_key"));
    }

    [Fact]
    public void TomlKeyUpdater_validates_arguments()
    {
        Assert.Throws<ArgumentNullException>(() => TomlKeyUpdater.HasValue(null!, "s", "k"));
        Assert.Throws<ArgumentNullException>(() => TomlKeyUpdater.UpsertStringValue(null!, "s", "k", "v"));
        Assert.Throws<ArgumentNullException>(() => TomlKeyUpdater.UpsertStringValue(string.Empty, "s", "k", null!));
        Assert.Throws<ArgumentNullException>(() => TomlKeyUpdater.RemoveKey(null!, "s", "k"));

        Assert.Throws<ArgumentException>(() => TomlKeyUpdater.HasValue(string.Empty, string.Empty, "k"));
        Assert.Throws<ArgumentException>(() => TomlKeyUpdater.HasValue(string.Empty, "bad.sec", "k"));
        Assert.Throws<ArgumentException>(() => TomlKeyUpdater.HasValue(string.Empty, "s", string.Empty));
        Assert.Throws<ArgumentException>(() => TomlKeyUpdater.HasValue(string.Empty, "s", "bad key"));
    }

    [Fact]
    public void TomlScanner_handles_four_and_five_closing_quotes_and_line_ending_backslash()
    {
        string toml =
            "[sec]\n" +
            "empty_ml = \"\"\"\"\"\"\n" +
            "one_quote_same_line = \"\"\"\"\"\"\"\n" +
            "two_quotes_same_line = \"\"\"\"\"\"\"\"\n" +
            "ends_with_quote = \"\"\"hello\"\"\"\" # comment\n" +
            "ends_with_two_quotes = \"\"\"hello\"\"\"\"\" # comment\n" +
            "literal_four_quotes = '''hello'''' # comment\n" +
            "literal_five_quotes = '''hello''''' # comment\n" +
            "empty_backslash = \"\"\"\\\n" +
            "\"\"\"\n" +
            "empty_backslash_ws = \"\"\"\\   \n" +
            "    \\\n" +
            "\n" +
            "    \"\"\"\n" +
            "escaped_backslash = \"\"\"\\\\\n" +
            "\"\"\"\n" +
            "backslash_then_text = \"\"\"\\\n" +
            "    value\"\"\"\n" +
            "literal_backslash = '''\\\n" +
            "'''\n" +
            "arr = [\"\"\"a\"\"\"\", '''b''''']\n" +
            "after_arr = \"ok\"\n";

        Assert.False(TomlKeyUpdater.HasValue(toml, "sec", "empty_ml"));
        Assert.True(TomlKeyUpdater.HasValue(toml, "sec", "one_quote_same_line"));
        Assert.True(TomlKeyUpdater.HasValue(toml, "sec", "two_quotes_same_line"));
        Assert.True(TomlKeyUpdater.HasValue(toml, "sec", "ends_with_quote"));
        Assert.True(TomlKeyUpdater.HasValue(toml, "sec", "ends_with_two_quotes"));
        Assert.True(TomlKeyUpdater.HasValue(toml, "sec", "literal_four_quotes"));
        Assert.True(TomlKeyUpdater.HasValue(toml, "sec", "literal_five_quotes"));
        Assert.False(TomlKeyUpdater.HasValue(toml, "sec", "empty_backslash"));
        Assert.False(TomlKeyUpdater.HasValue(toml, "sec", "empty_backslash_ws"));
        Assert.True(TomlKeyUpdater.HasValue(toml, "sec", "escaped_backslash"));
        Assert.True(TomlKeyUpdater.HasValue(toml, "sec", "backslash_then_text"));
        Assert.True(TomlKeyUpdater.HasValue(toml, "sec", "literal_backslash"));
        Assert.True(TomlKeyUpdater.HasValue(toml, "sec", "after_arr"));

        // RemoveKey uses TomlScanner.Advance/FindValueEndLine: """a"""" and '''b''''' must close
        // cleanly so only the arr line is removed and after_arr remains intact.
        string withoutArr = TomlKeyUpdater.RemoveKey(toml, "sec", "arr");
        Assert.False(TomlKeyUpdater.HasValue(withoutArr, "sec", "arr"));
        Assert.True(TomlKeyUpdater.HasValue(withoutArr, "sec", "after_arr"));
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
