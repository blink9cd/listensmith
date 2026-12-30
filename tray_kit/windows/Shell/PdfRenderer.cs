using System;
using System.Buffers;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Security;
using System.Text;
using System.Text.Json;
using System.Threading.Tasks;
using TrayKit.Core;
using Windows.Data.Pdf;
using Windows.Graphics.Imaging;
using Windows.Storage.Streams;
using Windows.UI;

namespace TrayKit.Shell;

/// <summary>
/// Renders pages of a local regular PDF file to base64-encoded PNG data URLs using the
/// built-in Windows <see cref="PdfDocument"/> API on a threadpool task.
/// </summary>
internal static class PdfRenderer
{
    private const int ReadChunkBytes = 65_536;
    private const string PngDataUrlPrefix = "data:image/png;base64,";
    private static readonly Color WhiteBackground = Color.FromArgb(255, 255, 255, 255);

    /// <summary>
    /// Validates and executes a <c>render-pdf</c> native action request asynchronously.
    /// </summary>
    /// <param name="id">Bridge message correlation identifier.</param>
    /// <param name="request">The JSON <c>request</c> object element.</param>
    /// <returns>A task producing the shaped JSON reply envelope.</returns>
    public static Task<string> HandleAsync(string id, JsonElement request)
    {
        if (!PageAppPdfRenderRequest.TryParse(request, out PageAppPdfRenderRequest? parsed, out string? error)
            || parsed is null)
        {
            return Task.FromResult(PageAppReplyShaper.Error(id, "native", error ?? "Invalid render-pdf request."));
        }

        return Task.Run(() => RenderToEnvelopeAsync(id, parsed));
    }

    private static async Task<string> RenderToEnvelopeAsync(string id, PageAppPdfRenderRequest request)
    {
        (byte[]? pdfBytes, string? readError) = ReadRegularPdfFile(request.Path);
        if (pdfBytes is null)
        {
            return PageAppReplyShaper.Error(id, "native", readError ?? "Could not read PDF file.");
        }

        try
        {
            using MemoryStream pdfMemory = new MemoryStream(pdfBytes, writable: false);
            using IRandomAccessStream pdfStream = pdfMemory.AsRandomAccessStream();
            PdfDocument document = await PdfDocument.LoadFromStreamAsync(pdfStream).AsTask().ConfigureAwait(false);
            if (document.IsPasswordProtected)
            {
                return PageAppReplyShaper.Error(id, "native", "PDF document is password-protected.");
            }

            uint pageCount = document.PageCount;
            if (pageCount == 0)
            {
                return PageAppReplyShaper.Error(id, "native", "PDF document has no pages.");
            }

            uint renderCount = Math.Min(pageCount, (uint)request.MaxPages);
            List<RenderedPage> renderedPages = new List<RenderedPage>((int)renderCount);
            for (uint index = 0; index < renderCount; index++)
            {
                using PdfPage page = document.GetPage(index);
                RenderedPage rendered = await RenderPageAsync(page, (int)index + 1, request.MaxWidth)
                    .ConfigureAwait(false);
                renderedPages.Add(rendered);
            }

            string payloadJson = SerializeResult((int)pageCount, renderedPages);
            return PageAppReplyShaper.Success(id, payloadJson);
        }
        catch (Exception ex) when (ex is COMException or IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException or SecurityException or InvalidOperationException)
        {
            return PageAppReplyShaper.Error(id, "native", "Could not render PDF document.");
        }
    }

    private static (byte[]? Bytes, string? Error) ReadRegularPdfFile(string path)
    {
        using NativeFileOpener.OpenedFile opened = NativeFileOpener.OpenForRead(path, PageAppPdfRenderRequest.MaxPdfBytes);
        if (!opened.Facts.Exists)
        {
            return (null, "Could not open PDF file.");
        }

        if (!opened.Facts.IsRegularFile || opened.Facts.IsReparsePoint)
        {
            return (null, "PDF path is not a regular local file.");
        }

        if (opened.Facts.Length > PageAppPdfRenderRequest.MaxPdfBytes || opened.Stream is null)
        {
            return (
                null,
                string.Format(
                    CultureInfo.InvariantCulture,
                    "PDF exceeds the {0}-byte limit.",
                    PageAppPdfRenderRequest.MaxPdfBytes));
        }

        try
        {
            using MemoryStream memory = new MemoryStream((int)Math.Min(opened.Facts.Length, PageAppPdfRenderRequest.MaxPdfBytes));
            byte[] buffer = new byte[ReadChunkBytes];
            long total = 0;

            while (true)
            {
                int read = opened.Stream.Read(buffer, 0, buffer.Length);
                if (read == 0)
                {
                    break;
                }

                total += read;
                if (total > PageAppPdfRenderRequest.MaxPdfBytes)
                {
                    return (
                        null,
                        string.Format(
                            CultureInfo.InvariantCulture,
                            "PDF exceeds the {0}-byte limit.",
                            PageAppPdfRenderRequest.MaxPdfBytes));
                }

                memory.Write(buffer, 0, read);
            }

            return (memory.ToArray(), null);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or NotSupportedException or SecurityException)
        {
            return (null, "Could not read PDF file.");
        }
    }

    private static async Task<RenderedPage> RenderPageAsync(PdfPage page, int pageNumber, int maxWidth)
    {
        (int width, int height) = PageAppPdfRenderRequest.ComputePixelSize(
            page.Size.Width,
            page.Size.Height,
            maxWidth);

        PdfPageRenderOptions options = new PdfPageRenderOptions
        {
            DestinationWidth = (uint)width,
            DestinationHeight = (uint)height,
            BackgroundColor = WhiteBackground,
            BitmapEncoderId = BitmapEncoder.PngEncoderId,
        };

        using InMemoryRandomAccessStream imageStream = new InMemoryRandomAccessStream();
        await page.RenderToStreamAsync(imageStream, options).AsTask().ConfigureAwait(false);
        imageStream.Seek(0);

        using Stream readStream = imageStream.AsStreamForRead();
        using MemoryStream pngBuffer = new MemoryStream();
        await readStream.CopyToAsync(pngBuffer).ConfigureAwait(false);

        string dataUrl = PngDataUrlPrefix + Convert.ToBase64String(pngBuffer.ToArray());
        return new RenderedPage(pageNumber, width, height, dataUrl);
    }

    private static string SerializeResult(int pageCount, List<RenderedPage> pages)
    {
        ArrayBufferWriter<byte> buffer = new ArrayBufferWriter<byte>();
        using (Utf8JsonWriter writer = new Utf8JsonWriter(buffer))
        {
            writer.WriteStartObject();
            writer.WriteNumber("page_count", pageCount);
            writer.WriteNumber("rendered_pages", pages.Count);
            writer.WriteStartArray("pages");
            foreach (RenderedPage page in pages)
            {
                writer.WriteStartObject();
                writer.WriteNumber("page", page.Page);
                writer.WriteNumber("width", page.Width);
                writer.WriteNumber("height", page.Height);
                writer.WriteString("data_url", page.DataUrl);
                writer.WriteEndObject();
            }

            writer.WriteEndArray();
            writer.WriteEndObject();
        }

        return Encoding.UTF8.GetString(buffer.WrittenSpan);
    }

    private sealed record RenderedPage(int Page, int Width, int Height, string DataUrl);
}
