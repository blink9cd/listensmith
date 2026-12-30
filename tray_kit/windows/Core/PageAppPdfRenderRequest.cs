using System;
using System.Collections.Frozen;
using System.Globalization;
using System.Text.Json;

namespace TrayKit.Core;

/// <summary>
/// Validated request parameters for the <c>render-pdf</c> native page-app action.
/// </summary>
/// <param name="Path">Validated absolute local path to the PDF file.</param>
/// <param name="MaxPages">Maximum number of pages to render, in the range <c>1..10</c>.</param>
/// <param name="MaxWidth">Maximum pixel width of each rendered page, in the range <c>200..2000</c>.</param>
public sealed record PageAppPdfRenderRequest(string Path, int MaxPages, int MaxWidth)
{
    /// <summary>
    /// Default maximum number of pages rendered when <c>max_pages</c> is omitted.
    /// </summary>
    public const int DefaultMaxPages = 5;

    /// <summary>
    /// Minimum permitted value for <c>max_pages</c>.
    /// </summary>
    public const int MinMaxPages = 1;

    /// <summary>
    /// Maximum permitted value for <c>max_pages</c>.
    /// </summary>
    public const int MaxMaxPages = 10;

    /// <summary>
    /// Default maximum pixel width when <c>max_width</c> is omitted.
    /// </summary>
    public const int DefaultMaxWidth = 1000;

    /// <summary>Maximum rendered pixel dimension along either edge.</summary>
    public const int MaxPixelEdge = 4096;

    /// <summary>Maximum total rendered pixel area (width * height) per page.</summary>
    public const long MaxPixelArea = 16_777_216L;

    /// <summary>
    /// Minimum permitted value for <c>max_width</c>.
    /// </summary>
    public const int MinMaxWidth = 200;

    /// <summary>
    /// Maximum permitted value for <c>max_width</c>.
    /// </summary>
    public const int MaxMaxWidth = 2000;

    /// <summary>
    /// Maximum PDF file size accepted by the native renderer, in bytes (25,000,000).
    /// </summary>
    public const long MaxPdfBytes = 25_000_000;

    /// <summary>
    /// Maximum scale factor applied to a PDF page so tiny pages do not expand into oversized bitmaps.
    /// </summary>
    public const double MaxScale = 2.0;

    private static readonly FrozenSet<string> AllowedKeys = FrozenSet.ToFrozenSet(
        ["path", "max_pages", "max_width"],
        StringComparer.Ordinal);

    /// <summary>
    /// Parses and validates a <c>render-pdf</c> JSON request object.
    /// </summary>
    /// <param name="request">The JSON element representing the <c>request</c> payload.</param>
    /// <param name="parsed">Receives the validated request on success, or <see langword="null"/> on failure.</param>
    /// <param name="error">Receives a human-readable error message on failure, or <see langword="null"/> on success.</param>
    /// <returns><see langword="true"/> when <paramref name="request"/> is valid; otherwise <see langword="false"/>.</returns>
    public static bool TryParse(
        JsonElement request,
        out PageAppPdfRenderRequest? parsed,
        out string? error)
    {
        parsed = null;
        if (request.ValueKind != JsonValueKind.Object)
        {
            error = "The render-pdf request must be a JSON object.";
            return false;
        }

        foreach (JsonProperty property in request.EnumerateObject())
        {
            if (!AllowedKeys.Contains(property.Name))
            {
                error = "The render-pdf request holds an unknown key.";
                return false;
            }
        }

        if (!StreamJsonHelper.TryGetRequiredString(request, "path", out string path)
            || !SettingsReader.IsAbsoluteLocalPath(path))
        {
            error = "The render-pdf path must be an absolute local path without control characters or traversal.";
            return false;
        }

        if (!TryParseOptionalInt(request, "max_pages", DefaultMaxPages, MinMaxPages, MaxMaxPages, out int maxPages, out error))
        {
            return false;
        }

        if (!TryParseOptionalInt(request, "max_width", DefaultMaxWidth, MinMaxWidth, MaxMaxWidth, out int maxWidth, out error))
        {
            return false;
        }

        parsed = new PageAppPdfRenderRequest(path, maxPages, maxWidth);
        error = null;
        return true;
    }

    /// <summary>
    /// Computes the rendered pixel dimensions for a PDF page scaled to at most <paramref name="maxWidth"/>
    /// pixels wide and capped at <see cref="MaxScale"/>, <see cref="MaxPixelEdge"/>, and <see cref="MaxPixelArea"/>.
    /// </summary>
    /// <param name="pageWidth">PDF page width in device-independent units.</param>
    /// <param name="pageHeight">PDF page height in device-independent units.</param>
    /// <param name="maxWidth">Maximum target pixel width.</param>
    /// <returns>The clamped positive pixel dimensions <c>(Width, Height)</c>.</returns>
    public static (int Width, int Height) ComputePixelSize(double pageWidth, double pageHeight, int maxWidth)
    {
        if (!double.IsFinite(pageWidth) || pageWidth <= 0.0)
        {
            throw new ArgumentOutOfRangeException(nameof(pageWidth), "PDF page width must be finite and positive.");
        }

        if (!double.IsFinite(pageHeight) || pageHeight <= 0.0)
        {
            throw new ArgumentOutOfRangeException(nameof(pageHeight), "PDF page height must be finite and positive.");
        }

        if (maxWidth <= 0)
        {
            throw new ArgumentOutOfRangeException(nameof(maxWidth), "Maximum width must be positive.");
        }

        double maxEdge = Math.Min(maxWidth, MaxPixelEdge);
        double scale = Math.Min(maxEdge / pageWidth, MaxScale);
        scale = Math.Min(scale, MaxPixelEdge / pageHeight);
        double area = (pageWidth * scale) * (pageHeight * scale);
        if (!double.IsFinite(area) || area > MaxPixelArea)
        {
            scale *= Math.Sqrt(MaxPixelArea / area);
        }

        int width = (int)Math.Clamp(Math.Round(pageWidth * scale, MidpointRounding.AwayFromZero), 1.0, MaxPixelEdge);
        int height = (int)Math.Clamp(Math.Round(pageHeight * scale, MidpointRounding.AwayFromZero), 1.0, MaxPixelEdge);
        return (width, height);
    }

    private static bool TryParseOptionalInt(
        JsonElement request,
        string key,
        int defaultValue,
        int minValue,
        int maxValue,
        out int value,
        out string? error)
    {
        if (!request.TryGetProperty(key, out JsonElement element))
        {
            value = defaultValue;
            error = null;
            return true;
        }

        if (!StreamJsonHelper.TryGetStrictInt32(element, out int candidate)
            || candidate < minValue
            || candidate > maxValue)
        {
            value = 0;
            error = string.Format(
                CultureInfo.InvariantCulture,
                "The render-pdf {0} must be an integer from {1} to {2}.",
                key,
                minValue,
                maxValue);
            return false;
        }

        value = candidate;
        error = null;
        return true;
    }
}
