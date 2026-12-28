using System;
using System.Buffers;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Security;
using System.Text;
using System.Text.Json;
using System.Windows;
using TrayKit.Core;

namespace TrayKit.Shell;

/// <summary>
/// Handles <c>secret-status</c> and <c>open-secret-sheet</c> native actions with atomic file writes
/// and without ever exposing secret bytes to web content.
/// </summary>
internal static class PageAppSecretActions
{
    private static readonly UTF8Encoding Utf8NoBom = new UTF8Encoding(encoderShouldEmitUTF8Identifier: false);

    /// <summary>
    /// Handles the <c>secret-status</c> native action by checking file presence without reading secret bytes.
    /// </summary>
    /// <param name="id">Correlation identifier of the bridge request.</param>
    /// <param name="request">Parsed JSON request payload.</param>
    /// <param name="secrets">Configured secret specifications from <c>page-app.json</c>.</param>
    /// <returns>The shaped JSON reply envelope.</returns>
    public static string HandleStatus(string id, JsonElement request, IReadOnlyList<PageAppSecretSpec> secrets)
    {
        if (!TryResolveSpecAndPath(id, request, secrets, out PageAppSecretSpec? spec, out string resolvedPath, out string? errorReply))
        {
            return errorReply!;
        }

        bool exists = NativeFileOpener.IsRegularLocalFile(resolvedPath);
        return PageAppReplyShaper.Success(id, SerializeStatusReply(spec!.Id, exists));
    }

    /// <summary>
    /// Handles the <c>open-secret-sheet</c> native action by prompting modally and persisting atomically on Save.
    /// </summary>
    /// <param name="id">Correlation identifier of the bridge request.</param>
    /// <param name="request">Parsed JSON request payload.</param>
    /// <param name="secrets">Configured secret specifications from <c>page-app.json</c>.</param>
    /// <param name="owner">Owning WPF window for the modal prompt.</param>
    /// <returns>The shaped JSON reply envelope containing only status metadata.</returns>
    public static string HandleOpenSheet(
        string id,
        JsonElement request,
        IReadOnlyList<PageAppSecretSpec> secrets,
        Window owner)
    {
        if (!TryResolveSpecAndPath(id, request, secrets, out PageAppSecretSpec? spec, out string resolvedPath, out string? errorReply))
        {
            return errorReply!;
        }

        SecretPromptWindow dialog = new SecretPromptWindow(spec!)
        {
            Owner = owner,
        };

        if (dialog.ShowDialog() == true && !string.IsNullOrEmpty(dialog.EnteredSecret))
        {
            try
            {
                if (NativeFileOpener.HasReparsePointInPath(resolvedPath))
                {
                    return PageAppReplyShaper.Error(id, "native", "Secret target path contains a symbolic link or junction.");
                }

                string content = PageAppSecretPath.FormatSecretContent(spec!.EnvKey, dialog.EnteredSecret);
                WriteAtomically(resolvedPath, content);
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or SecurityException or ArgumentException or NotSupportedException)
            {
                return PageAppReplyShaper.Error(id, "native", "Could not save secret.");
            }
        }

        bool configured = NativeFileOpener.IsRegularLocalFile(resolvedPath);
        return PageAppReplyShaper.Success(id, SerializeStatusReply(spec!.Id, configured));
    }

    /// <summary>
    /// Deletes a temporary file on a best-effort basis, ignoring file-system cleanup errors.
    /// </summary>
    /// <param name="tempPath">Path to the temporary file.</param>
    internal static void TryDeleteTempFile(string tempPath)
    {
        try
        {
            if (File.Exists(tempPath))
            {
                File.Delete(tempPath);
            }
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or SecurityException)
        {
            // Best-effort cleanup of temporary file.
        }
    }

    private static bool TryResolveSpecAndPath(
        string id,
        JsonElement request,
        IReadOnlyList<PageAppSecretSpec> secrets,
        out PageAppSecretSpec? spec,
        out string resolvedPath,
        out string? errorReply)
    {
        spec = null;
        resolvedPath = string.Empty;
        errorReply = null;

        if (!request.TryGetProperty("id", out JsonElement idElement) || idElement.ValueKind != JsonValueKind.String)
        {
            errorReply = PageAppReplyShaper.Error(id, "native", "Secret id is required.");
            return false;
        }

        string? secretId = idElement.GetString();
        if (string.IsNullOrWhiteSpace(secretId))
        {
            errorReply = PageAppReplyShaper.Error(id, "native", "Secret id is required.");
            return false;
        }

        foreach (PageAppSecretSpec candidate in secrets)
        {
            if (string.Equals(candidate.Id, secretId, StringComparison.Ordinal))
            {
                spec = candidate;
                break;
            }
        }

        if (spec is null)
        {
            errorReply = PageAppReplyShaper.Error(id, "native", "Unknown secret id.");
            return false;
        }

        string userProfile = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        Result<string> resolved = PageAppSecretPath.Resolve(userProfile, spec.Target);
        if (!resolved.IsSuccess || string.IsNullOrEmpty(resolved.Value))
        {
            errorReply = PageAppReplyShaper.Error(id, "native", resolved.Error ?? "Could not resolve secret path.");
            return false;
        }

        resolvedPath = resolved.Value;
        return true;
    }

    private static void WriteAtomically(string destinationPath, string content)
    {
        string? directory = Path.GetDirectoryName(destinationPath);
        if (string.IsNullOrEmpty(directory))
        {
            throw new IOException("Secret destination directory could not be determined.");
        }

        Directory.CreateDirectory(directory);
        string tempPath = Path.Combine(
            directory,
            string.Format(CultureInfo.InvariantCulture, ".traykit-secret-{0}.tmp", Guid.NewGuid().ToString("N")));

        try
        {
            byte[] bytes = Utf8NoBom.GetBytes(content);
            using (FileStream output = new FileStream(tempPath, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                output.Write(bytes, 0, bytes.Length);
                output.Flush(flushToDisk: true);
            }

            File.Move(tempPath, destinationPath, overwrite: true);
        }
        finally
        {
            TryDeleteTempFile(tempPath);
        }
    }

    private static string SerializeStatusReply(string secretId, bool configured)
    {
        ArrayBufferWriter<byte> buffer = new ArrayBufferWriter<byte>();
        using (Utf8JsonWriter writer = new Utf8JsonWriter(buffer))
        {
            writer.WriteStartObject();
            writer.WriteString("id", secretId);
            writer.WriteBoolean("configured", configured);
            writer.WriteBoolean("mode_ok", true);
            writer.WriteEndObject();
        }

        return Encoding.UTF8.GetString(buffer.WrittenSpan);
    }
}
