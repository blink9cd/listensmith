using System;
using System.Collections.Generic;
using System.IO;
using System.Security;
using TrayKit.Core;

namespace TrayKit.Shell;

/// <summary>
/// Builds a multi-resolution Windows <c>.ico</c> file from small and large SVG icon sources.
/// </summary>
internal static class IconBundleBuilder
{
    private static readonly int[] SmallSizes = [16, 24, 32];
    private static readonly int[] LargeSizes = [48, 64, 256];

    /// <summary>
    /// Renders <paramref name="smallSvgPath"/> at 16, 24, and 32 pixels (cropped) and
    /// <paramref name="largeSvgPath"/> at 48, 64, and 256 pixels (uncropped), encodes them into a
    /// PNG-in-ICO container, and writes the result atomically to <paramref name="outputIcoPath"/>.
    /// </summary>
    /// <param name="smallSvgPath">Local path to the small SVG icon.</param>
    /// <param name="largeSvgPath">Local path to the large SVG icon.</param>
    /// <param name="outputIcoPath">Destination <c>.ico</c> file path.</param>
    /// <returns>A successful <see cref="Result{T}"/> with <see langword="true"/>, or an error reason.</returns>
    internal static Result<bool> WriteIco(string smallSvgPath, string largeSvgPath, string outputIcoPath)
    {
        if (string.IsNullOrWhiteSpace(outputIcoPath))
        {
            return new Result<bool>(false, "Output ICO path is required.");
        }

        List<IcoFrame> frames = new List<IcoFrame>(SmallSizes.Length + LargeSizes.Length);
        string? smallError = AppendFrames(frames, smallSvgPath, SmallSizes, cropDockMargin: true);
        if (smallError is not null)
        {
            return new Result<bool>(false, smallError);
        }

        string? largeError = AppendFrames(frames, largeSvgPath, LargeSizes, cropDockMargin: false);
        if (largeError is not null)
        {
            return new Result<bool>(false, largeError);
        }

        byte[] icoBytes = IcoEncoder.Encode(frames);
        return WriteAtomically(outputIcoPath, icoBytes);
    }

    private static string? AppendFrames(
        List<IcoFrame> frames,
        string svgPath,
        int[] sizes,
        bool cropDockMargin)
    {
        foreach (int size in sizes)
        {
            Result<byte[]> rendered = SvgIconRenderer.RenderPngBytes(svgPath, size, cropDockMargin);
            if (!rendered.IsSuccess || rendered.Value is null)
            {
                return rendered.Error ?? "Failed to render SVG frame.";
            }

            frames.Add(new IcoFrame(size, rendered.Value));
        }

        return null;
    }

    private static Result<bool> WriteAtomically(string outputIcoPath, byte[] icoBytes)
    {
        string? tempPath = null;
        try
        {
            string fullOutputPath = Path.GetFullPath(outputIcoPath);
            string? directory = Path.GetDirectoryName(fullOutputPath);
            if (string.IsNullOrEmpty(directory))
            {
                return new Result<bool>(false, "Output ICO path must include a directory.");
            }

            Directory.CreateDirectory(directory);
            string fileName = Path.GetFileName(fullOutputPath);
            tempPath = Path.Combine(directory, fileName + "." + Guid.NewGuid().ToString("N") + ".tmp");
            File.WriteAllBytes(tempPath, icoBytes);
            File.Move(tempPath, fullOutputPath, overwrite: true);
            tempPath = null;
            return new Result<bool>(true, null);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException or SecurityException)
        {
            return new Result<bool>(false, "Failed to write ICO file: " + ex.Message);
        }
        finally
        {
            if (tempPath is not null)
            {
                TryDeleteFile(tempPath);
            }
        }
    }

    private static void TryDeleteFile(string path)
    {
        try
        {
            File.Delete(path);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            // Best-effort cleanup of the temporary sibling file after a failed write.
        }
    }
}
