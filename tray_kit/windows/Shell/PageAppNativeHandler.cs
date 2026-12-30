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
using System.Threading.Tasks;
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
    /// <returns>A task producing the shaped JSON reply envelope.</returns>
    public Task<string> HandleAsync(PageAppMessage message)
    {
        ArgumentNullException.ThrowIfNull(message);

        try
        {
            using JsonDocument document = JsonDocument.Parse(message.RequestJson);
            JsonElement request = document.RootElement;

            if (string.Equals(message.Action, "render-pdf", StringComparison.Ordinal))
            {
                return PdfRenderer.HandleAsync(message.Id, request);
            }

            string reply = message.Action switch
            {
                "choose-folder" => HandleChooseFolder(message.Id, request),
                "choose-file" => HandleChooseFile(message.Id, request),
                "save-file" => HandleSaveFile(message.Id, request),
                "reveal" => PageAppShellActions.HandleReveal(message.Id, request),
                "confirm" => HandleConfirm(message.Id, request),
                "open-file" => HandleOpenFile(message.Id, request),
                "open-url" => PageAppShellActions.HandleOpenUrl(message.Id, request),
                "cancel" => HandleCancel(message.Id),
                "open-recent" => PageAppReplyShaper.Success(message.Id, "{}"),
                "open-settings" => HandleOpenSettings(message.Id, request),
                "sync-window" => HandleSyncWindow(message.Id, request),
                "secret-status" => PageAppSecretActions.HandleStatus(message.Id, request, settings.Secrets),
                "open-secret-sheet" => PageAppSecretActions.HandleOpenSheet(message.Id, request, settings.Secrets, owner),
                _ => PageAppReplyShaper.Error(message.Id, "unknown-action", "Unknown native action."),
            };
            return Task.FromResult(reply);
        }
        catch (JsonException)
        {
            return Task.FromResult(PageAppReplyShaper.Error(message.Id, "bad-message", "Native request payload is not valid JSON."));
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

    private static bool TryResolveInitialDirectory(JsonElement request, out string fullDirectory)
    {
        fullDirectory = string.Empty;
        if (!PageAppShellActions.TryGetNonEmptyString(request, "initial_dir", out string rawDir)
            || !PageAppShellActions.IsLocalAbsolutePath(rawDir))
        {
            return false;
        }

        try
        {
            string candidate = Path.GetFullPath(rawDir);
            if (!Directory.Exists(candidate))
            {
                return false;
            }

            fullDirectory = candidate;
            return true;
        }
        catch (Exception ex) when (ex is ArgumentException or NotSupportedException or PathTooLongException or SecurityException or IOException or UnauthorizedAccessException)
        {
            return false;
        }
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

    private static string SerializePathsReply(IReadOnlyList<string> paths) =>
        SerializeObject(writer =>
        {
            writer.WritePropertyName("paths");
            writer.WriteStartArray();
            foreach (string path in paths)
            {
                writer.WriteStringValue(path);
            }

            writer.WriteEndArray();
        });

    private static string SerializeConfirmedReply(bool confirmed) =>
        SerializeObject(writer => writer.WriteBoolean("confirmed", confirmed));

    private string HandleChooseFolder(string id, JsonElement request)
    {
        OpenFolderDialog dialog = new OpenFolderDialog
        {
            Multiselect = false,
        };

        if (PageAppShellActions.TryGetNonEmptyString(request, "title", out string title))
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

        bool multiple = request.TryGetProperty("multiple", out JsonElement multElement)
            && multElement.ValueKind == JsonValueKind.True;

        OpenFileDialog dialog = new OpenFileDialog
        {
            Multiselect = multiple,
            CheckFileExists = true,
        };

        if (PageAppShellActions.TryGetNonEmptyString(request, "title", out string title))
        {
            dialog.Title = DisplayTextSanitizer.Sanitize(title, MaxDialogTitleLength);
        }

        if (TryResolveInitialDirectory(request, out string initialDirectory))
        {
            dialog.InitialDirectory = initialDirectory;
        }

        string? filter = BuildExtensionFilter(request);
        if (!string.IsNullOrEmpty(filter))
        {
            dialog.Filter = filter;
        }

        bool accepted = dialog.ShowDialog(owner) == true;
        if (multiple)
        {
            string[] selectedPaths = accepted ? dialog.FileNames : [];
            return PageAppReplyShaper.Success(id, SerializePathsReply(selectedPaths));
        }

        string? selected = accepted ? dialog.FileName : null;
        return PageAppReplyShaper.Success(id, SerializePathReply(selected));
    }

    private string HandleSaveFile(string id, JsonElement request)
    {
        if (!PageAppShellActions.TryGetNonEmptyString(request, "source", out string source)
            || !PageAppShellActions.IsLocalAbsolutePath(source)
            || NativeFileOpener.HasReparsePointInPath(source))
        {
            return PageAppReplyShaper.Error(id, "native", "Source file not found or not a regular local file.");
        }

        using (NativeFileOpener.OpenedFile probe = NativeFileOpener.OpenForRead(source, PageAppShellActions.MaxSaveFileBytes))
        {
            if (probe.Stream is null)
            {
                return PageAppReplyShaper.Error(id, "native", "Source file not found, not a regular local file, or exceeds size limit.");
            }
        }

        SaveFileDialog dialog = new SaveFileDialog
        {
            OverwritePrompt = true,
        };

        if (PageAppShellActions.TryGetNonEmptyString(request, "suggested_name", out string suggestedName))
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
            PageAppShellActions.CopyAtomically(source, destination);
            return PageAppReplyShaper.Success(id, SerializePathReply(destination));
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or SecurityException or ArgumentException or NotSupportedException)
        {
            return PageAppReplyShaper.Error(id, "native", "Could not save file.");
        }
    }

    private string HandleConfirm(string id, JsonElement request)
    {
        string title = PageAppShellActions.TryGetNonEmptyString(request, "title", out string rawTitle)
            ? DisplayTextSanitizer.Sanitize(rawTitle, MaxDialogTitleLength)
            : DisplayTextSanitizer.Sanitize(settings.DisplayName, MaxDialogTitleLength);

        string message = PageAppShellActions.TryGetNonEmptyString(request, "message", out string rawMessage)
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

        if (!PageAppShellActions.TryGetNonEmptyString(request, "path", out string rawPath)
            || !PageAppShellActions.IsLocalAbsolutePath(rawPath))
        {
            return PageAppReplyShaper.Error(id, "native", "File path must be an absolute local path.");
        }

        string extension = Path.GetExtension(rawPath);
        if (string.IsNullOrEmpty(extension) || !allowedOpenExtensions.Contains(extension))
        {
            return PageAppReplyShaper.Error(id, "native", "File extension is not allowed.");
        }

        string fullPath = Path.GetFullPath(rawPath);
        if (NativeFileOpener.HasReparsePointInPath(fullPath)
            || !NativeFileOpener.IsRegularLocalFile(fullPath))
        {
            return PageAppReplyShaper.Error(id, "native", "File not found or not a regular local file.");
        }

        try
        {
            // Note: Win32 ShellExecuteEx accepts only a file path, not an open handle, so a
            // narrow path-swap TOCTOU window remains between the reparse/regular check above
            // and Process.Start below.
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
