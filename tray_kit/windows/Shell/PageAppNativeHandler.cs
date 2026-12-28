using System;
using System.Buffers;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Security;
using System.Text;
using System.Text.Json;
using System.Windows;
using Microsoft.Win32;
using TrayKit.Core;

namespace TrayKit.Shell;

/// <summary>
/// Handles reserved native host actions posted from a page app web view on Windows.
/// </summary>
internal sealed class PageAppNativeHandler
{
    private const int MaxDialogTitleLength = 120;
    private const int MaxDialogMessageLength = 1000;
    private const int MaxSettingsTargetLength = 64;
    private const int MaxSyncStateBytes = 262_144;

    private readonly Window owner;
    private readonly PageAppSettings settings;
    private readonly PageAppBackendRunner runner;
    private readonly Action<string?> onOpenSettings;
    private readonly Action<string> onSyncWindow;
    private readonly HashSet<string> allowedOpenExtensions;

    /// <summary>
    /// Initializes a new instance of the <see cref="PageAppNativeHandler"/> class.
    /// </summary>
    /// <param name="owner">The owning WPF window for modal dialogs.</param>
    /// <param name="settings">Validated <c>page-app.json</c> settings.</param>
    /// <param name="runner">Backend runner used to handle <c>cancel</c> requests.</param>
    /// <param name="onOpenSettings">Callback invoked to open or focus the settings peer window.</param>
    /// <param name="onSyncWindow">Callback invoked to forward a raw state JSON object to the peer window.</param>
    public PageAppNativeHandler(
        Window owner,
        PageAppSettings settings,
        PageAppBackendRunner runner,
        Action<string?> onOpenSettings,
        Action<string> onSyncWindow)
    {
        ArgumentNullException.ThrowIfNull(owner);
        ArgumentNullException.ThrowIfNull(settings);
        ArgumentNullException.ThrowIfNull(runner);
        ArgumentNullException.ThrowIfNull(onOpenSettings);
        ArgumentNullException.ThrowIfNull(onSyncWindow);

        this.owner = owner;
        this.settings = settings;
        this.runner = runner;
        this.onOpenSettings = onOpenSettings;
        this.onSyncWindow = onSyncWindow;
        allowedOpenExtensions = new HashSet<string>(settings.OpenFileExtensions, StringComparer.OrdinalIgnoreCase);
    }

    /// <summary>
    /// Dispatches a validated native <see cref="PageAppMessage"/> and returns its shaped JSON reply envelope.
    /// </summary>
    /// <param name="message">The parsed bridge message whose action is a native action.</param>
    /// <returns>The shaped JSON reply envelope.</returns>
    public string Handle(PageAppMessage message)
    {
        ArgumentNullException.ThrowIfNull(message);

        try
        {
            using JsonDocument document = JsonDocument.Parse(message.RequestJson);
            JsonElement request = document.RootElement;

            return message.Action switch
            {
                "choose-folder" => HandleChooseFolder(message.Id, request),
                "choose-file" => HandleChooseFile(message.Id, request),
                "save-file" => HandleSaveFile(message.Id, request),
                "reveal" => HandleReveal(message.Id, request),
                "confirm" => HandleConfirm(message.Id, request),
                "open-file" => HandleOpenFile(message.Id, request),
                "open-url" => HandleOpenUrl(message.Id, request),
                "cancel" => HandleCancel(message.Id),
                "open-recent" => PageAppReplyShaper.Success(message.Id, "{}"),
                "open-settings" => HandleOpenSettings(message.Id, request),
                "sync-window" => HandleSyncWindow(message.Id, request),
                "secret-status" => PageAppSecretActions.HandleStatus(message.Id, request, settings.Secrets),
                "open-secret-sheet" => PageAppSecretActions.HandleOpenSheet(message.Id, request, settings.Secrets, owner),
                _ => PageAppReplyShaper.Error(message.Id, "unknown-action", "Unknown native action."),
            };
        }
        catch (JsonException)
        {
            return PageAppReplyShaper.Error(message.Id, "bad-message", "Native request payload is not valid JSON.");
        }
    }

    private static string HandleOpenUrl(string id, JsonElement request)
    {
        if (!TryGetNonEmptyString(request, "url", out string url) || !UrlGuard.IsAllowedExternalUrl(url))
        {
            return PageAppReplyShaper.Error(id, "native", "URL must be an allowlisted loopback HTTP or HTTPS URL.");
        }

        try
        {
            ProcessStartInfo startInfo = new ProcessStartInfo(url)
            {
                UseShellExecute = true,
            };
            using Process? started = Process.Start(startInfo);
            return PageAppReplyShaper.Success(id, """{"opened":true}""");
        }
        catch (Exception ex) when (ex is Win32Exception or InvalidOperationException)
        {
            return PageAppReplyShaper.Error(id, "native", "Could not open URL.");
        }
    }

    private static string HandleReveal(string id, JsonElement request)
    {
        if (!TryGetNonEmptyString(request, "path", out string rawPath) || !IsLocalAbsolutePath(rawPath))
        {
            return PageAppReplyShaper.Error(id, "native", "Reveal requires an absolute local path.");
        }

        string fullPath;
        try
        {
            fullPath = Path.GetFullPath(rawPath);
        }
        catch (Exception ex) when (ex is ArgumentException or NotSupportedException or PathTooLongException or SecurityException)
        {
            return PageAppReplyShaper.Error(id, "native", "Reveal path is invalid.");
        }

        bool isFile = File.Exists(fullPath);
        bool isDirectory = !isFile && Directory.Exists(fullPath);
        if (!isFile && !isDirectory)
        {
            return PageAppReplyShaper.Error(id, "native", "Path does not exist.");
        }

        try
        {
            ProcessStartInfo startInfo = new ProcessStartInfo
            {
                FileName = "explorer.exe",
                UseShellExecute = false,
            };

            if (isFile)
            {
                startInfo.ArgumentList.Add("/select,");
                startInfo.ArgumentList.Add(fullPath);
            }
            else
            {
                startInfo.ArgumentList.Add(fullPath);
            }

            using Process? started = Process.Start(startInfo);
            return PageAppReplyShaper.Success(id, "{}");
        }
        catch (Exception ex) when (ex is Win32Exception or InvalidOperationException)
        {
            return PageAppReplyShaper.Error(id, "native", "Could not open File Explorer.");
        }
    }

    private static void CopyAtomically(string sourcePath, string destinationPath)
    {
        string? directory = Path.GetDirectoryName(destinationPath);
        if (string.IsNullOrEmpty(directory))
        {
            throw new IOException("Destination directory could not be determined.");
        }

        string tempPath = Path.Combine(
            directory,
            string.Format(CultureInfo.InvariantCulture, ".traykit-save-{0}.tmp", Guid.NewGuid().ToString("N")));

        try
        {
            using (FileStream input = new FileStream(sourcePath, FileMode.Open, FileAccess.Read, FileShare.Read))
            using (FileStream output = new FileStream(tempPath, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                input.CopyTo(output);
                output.Flush(flushToDisk: true);
            }

            File.Move(tempPath, destinationPath, overwrite: true);
        }
        catch
        {
            PageAppSecretActions.TryDeleteTempFile(tempPath);
            throw;
        }
    }

    private static string? BuildExtensionFilter(JsonElement request)
    {
        if (!request.TryGetProperty("extensions", out JsonElement extElement)
            || extElement.ValueKind != JsonValueKind.Array)
        {
            return null;
        }

        List<string> patterns = new List<string>();
        foreach (JsonElement item in extElement.EnumerateArray())
        {
            if (item.ValueKind != JsonValueKind.String)
            {
                continue;
            }

            string raw = item.GetString()!.Trim().TrimStart('.');
            if (raw.Length == 0 || !IsAsciiAlphanumeric(raw))
            {
                continue;
            }

            patterns.Add("*." + raw);
        }

        if (patterns.Count == 0)
        {
            return null;
        }

        string joined = string.Join(';', patterns);
        return string.Format(CultureInfo.InvariantCulture, "Allowed files ({0})|{0}|All files (*.*)|*.*", joined);
    }

    private static bool IsAsciiAlphanumeric(string value)
    {
        foreach (char ch in value)
        {
            if (!char.IsAsciiLetterOrDigit(ch))
            {
                return false;
            }
        }

        return true;
    }

    private static bool IsLocalAbsolutePath(string path)
    {
        return !string.IsNullOrWhiteSpace(path)
            && !DisplayTextSanitizer.ContainsUnsafeControl(path)
            && !path.StartsWith("\\\\", StringComparison.Ordinal)
            && !path.StartsWith("//", StringComparison.Ordinal)
            && Path.IsPathFullyQualified(path);
    }

    private static bool TryGetNonEmptyString(JsonElement obj, string propertyName, out string value)
    {
        value = string.Empty;
        if (!obj.TryGetProperty(propertyName, out JsonElement element) || element.ValueKind != JsonValueKind.String)
        {
            return false;
        }

        string? candidate = element.GetString();
        if (string.IsNullOrWhiteSpace(candidate))
        {
            return false;
        }

        value = candidate;
        return true;
    }

    private static string SerializeObject(Action<Utf8JsonWriter> writeProperties)
    {
        ArrayBufferWriter<byte> buffer = new ArrayBufferWriter<byte>();
        using (Utf8JsonWriter writer = new Utf8JsonWriter(buffer))
        {
            writer.WriteStartObject();
            writeProperties(writer);
            writer.WriteEndObject();
        }

        return Encoding.UTF8.GetString(buffer.WrittenSpan);
    }

    private static string SerializePathReply(string? path) =>
        SerializeObject(writer =>
        {
            if (path is null)
            {
                writer.WriteNull("path");
            }
            else
            {
                writer.WriteString("path", path);
            }
        });

    private static string SerializeConfirmedReply(bool confirmed) =>
        SerializeObject(writer => writer.WriteBoolean("confirmed", confirmed));

    private string HandleChooseFolder(string id, JsonElement request)
    {
        OpenFolderDialog dialog = new OpenFolderDialog
        {
            Multiselect = false,
        };

        if (TryGetNonEmptyString(request, "title", out string title))
        {
            dialog.Title = DisplayTextSanitizer.Sanitize(title, MaxDialogTitleLength);
        }

        string? selected = dialog.ShowDialog(owner) == true ? dialog.FolderName : null;
        return PageAppReplyShaper.Success(id, SerializePathReply(selected));
    }

    private string HandleChooseFile(string id, JsonElement request)
    {
        if (request.TryGetProperty("directories", out JsonElement dirElement)
            && dirElement.ValueKind == JsonValueKind.True)
        {
            return HandleChooseFolder(id, request);
        }

        OpenFileDialog dialog = new OpenFileDialog
        {
            Multiselect = false,
            CheckFileExists = true,
        };

        if (TryGetNonEmptyString(request, "title", out string title))
        {
            dialog.Title = DisplayTextSanitizer.Sanitize(title, MaxDialogTitleLength);
        }

        string? filter = BuildExtensionFilter(request);
        if (!string.IsNullOrEmpty(filter))
        {
            dialog.Filter = filter;
        }

        string? selected = dialog.ShowDialog(owner) == true ? dialog.FileName : null;
        return PageAppReplyShaper.Success(id, SerializePathReply(selected));
    }

    private string HandleSaveFile(string id, JsonElement request)
    {
        if (!TryGetNonEmptyString(request, "source", out string source)
            || !IsLocalAbsolutePath(source)
            || !NativeFileOpener.IsRegularLocalFile(source))
        {
            return PageAppReplyShaper.Error(id, "native", "Source file not found or not a regular local file.");
        }

        SaveFileDialog dialog = new SaveFileDialog
        {
            OverwritePrompt = true,
        };

        if (TryGetNonEmptyString(request, "suggested_name", out string suggestedName))
        {
            string safeFileName = Path.GetFileName(suggestedName);
            if (!string.IsNullOrWhiteSpace(safeFileName))
            {
                dialog.FileName = safeFileName;
                string ext = Path.GetExtension(safeFileName).TrimStart('.');
                if (ext.Length > 0 && IsAsciiAlphanumeric(ext))
                {
                    dialog.DefaultExt = "." + ext;
                    dialog.Filter = string.Format(
                        CultureInfo.InvariantCulture,
                        "{0} files (*.{1})|*.{1}|All files (*.*)|*.*",
                        ext.ToUpperInvariant(),
                        ext);
                }
            }
        }

        if (dialog.ShowDialog(owner) != true || string.IsNullOrWhiteSpace(dialog.FileName))
        {
            return PageAppReplyShaper.Success(id, SerializePathReply(null));
        }

        string destination = dialog.FileName;
        try
        {
            CopyAtomically(source, destination);
            return PageAppReplyShaper.Success(id, SerializePathReply(destination));
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or SecurityException or ArgumentException or NotSupportedException)
        {
            return PageAppReplyShaper.Error(id, "native", "Could not save file.");
        }
    }

    private string HandleConfirm(string id, JsonElement request)
    {
        string title = TryGetNonEmptyString(request, "title", out string rawTitle)
            ? DisplayTextSanitizer.Sanitize(rawTitle, MaxDialogTitleLength)
            : DisplayTextSanitizer.Sanitize(settings.DisplayName, MaxDialogTitleLength);

        string message = TryGetNonEmptyString(request, "message", out string rawMessage)
            ? DisplayTextSanitizer.Sanitize(rawMessage, MaxDialogMessageLength)
            : "Are you sure?";

        MessageBoxResult result = MessageBox.Show(
            owner,
            message,
            title,
            MessageBoxButton.OKCancel,
            MessageBoxImage.Question);

        return PageAppReplyShaper.Success(id, SerializeConfirmedReply(result == MessageBoxResult.OK));
    }

    private string HandleOpenFile(string id, JsonElement request)
    {
        if (allowedOpenExtensions.Count == 0)
        {
            return PageAppReplyShaper.Error(id, "native", "Opening files is not enabled for this app.");
        }

        if (!TryGetNonEmptyString(request, "path", out string rawPath) || !IsLocalAbsolutePath(rawPath))
        {
            return PageAppReplyShaper.Error(id, "native", "File path must be an absolute local path.");
        }

        string extension = Path.GetExtension(rawPath);
        if (string.IsNullOrEmpty(extension) || !allowedOpenExtensions.Contains(extension))
        {
            return PageAppReplyShaper.Error(id, "native", "File extension is not allowed.");
        }

        if (!NativeFileOpener.IsRegularLocalFile(rawPath))
        {
            return PageAppReplyShaper.Error(id, "native", "File not found or not a regular local file.");
        }

        try
        {
            string fullPath = Path.GetFullPath(rawPath);
            ProcessStartInfo startInfo = new ProcessStartInfo(fullPath)
            {
                UseShellExecute = true,
            };
            using Process? started = Process.Start(startInfo);
            return PageAppReplyShaper.Success(id, "{}");
        }
        catch (Exception ex) when (ex is Win32Exception or InvalidOperationException or ArgumentException or NotSupportedException or PathTooLongException or SecurityException)
        {
            return PageAppReplyShaper.Error(id, "native", "Could not open file.");
        }
    }

    private string HandleCancel(string id)
    {
        PageAppBackendRunner.CancelResult result = runner.TryCancel();
        if (result == PageAppBackendRunner.CancelResult.NotCancelable)
        {
            return PageAppReplyShaper.Error(id, "native", "The running action cannot be canceled.");
        }

        return PageAppReplyShaper.Success(id, "{}");
    }

    private string HandleOpenSettings(string id, JsonElement request)
    {
        if (!settings.SettingsMenu)
        {
            return PageAppReplyShaper.Error(id, "native", "Settings window is not enabled for this app.");
        }

        string? target = null;
        if (request.TryGetProperty("target", out JsonElement targetElement)
            && targetElement.ValueKind != JsonValueKind.Null)
        {
            if (targetElement.ValueKind != JsonValueKind.String)
            {
                return PageAppReplyShaper.Error(id, "native", "Settings target must be a string or null.");
            }

            string candidate = targetElement.GetString()!;
            if (candidate.Length > MaxSettingsTargetLength || DisplayTextSanitizer.ContainsUnsafeControl(candidate))
            {
                return PageAppReplyShaper.Error(id, "native", "Settings target is invalid.");
            }

            target = candidate;
        }

        onOpenSettings(target);
        return PageAppReplyShaper.Success(id, "{}");
    }

    private string HandleSyncWindow(string id, JsonElement request)
    {
        if (!settings.SettingsMenu)
        {
            return PageAppReplyShaper.Error(id, "native", "Settings window is not enabled for this app.");
        }

        if (!request.TryGetProperty("state", out JsonElement stateElement)
            || stateElement.ValueKind != JsonValueKind.Object)
        {
            return PageAppReplyShaper.Error(id, "native", "Window sync requires a state JSON object.");
        }

        string stateRawJson = stateElement.GetRawText();
        if (Encoding.UTF8.GetByteCount(stateRawJson) > MaxSyncStateBytes)
        {
            return PageAppReplyShaper.Error(id, "native", "Window sync state exceeds the 256 KiB limit.");
        }

        onSyncWindow(stateRawJson);
        return PageAppReplyShaper.Success(id, "{}");
    }
}
