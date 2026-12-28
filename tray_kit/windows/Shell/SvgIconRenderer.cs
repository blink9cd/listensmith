using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Xml;
using SkiaSharp;
using Svg.Skia;
using TrayKit.Core;

namespace TrayKit.Shell;

/// <summary>
/// Renders local SVG files via <see cref="SKSvg"/> into PNG bytes, Win32 <see cref="Icon"/> instances
/// for the system tray, and frozen WPF <see cref="ImageSource"/> instances for windows.
/// </summary>
internal static class SvgIconRenderer
{
    private const int DefaultTrayIconSize = 32;
    private const int DefaultWindowIconSize = 64;
    private const float DockCanvasSize = 1024f;
    private const float DockMargin = 100f;
    private const float DockMatchEpsilon = 0.5f;
    private const byte OffAlpha = 115;
    private const float DotRadiusRatio = 0.21f;
    private const float DotEdgeInset = 1f;
    private const float CutoutRingPadding = 1f;
    private const float DotInnerInset = 0.5f;
    private const float OffStrokeRatio = 0.075f;
    private const float MinOffStrokeWidth = 1.5f;
    private const int PngQuality = 100;

    private static readonly SKColor CutoutRingColor = new SKColor(0x1A, 0x1A, 0x1A, 0xFF);
    private static readonly SKColor GoodColor = new SKColor(0x2E, 0x9E, 0x4F, 0xFF);
    private static readonly SKColor AttentionColor = new SKColor(0xE0, 0x8A, 0x1E, 0xFF);
    private static readonly SKColor FailedColor = new SKColor(0xD6, 0x3B, 0x3B, 0xFF);
    private static readonly SKColor FindingColor = new SKColor(0x2D, 0x7D, 0xD2, 0xFF);
    private static readonly SKColor UnknownColor = new SKColor(0x8A, 0x8A, 0x8A, 0xFF);

    /// <summary>
    /// Renders <paramref name="svgPath"/> to a square PNG byte array of <paramref name="sizePx"/> pixels.
    /// </summary>
    /// <param name="svgPath">Local path to the SVG file.</param>
    /// <param name="sizePx">Target square dimension in pixels.</param>
    /// <param name="cropDockMargin">
    /// When <see langword="true"/>, crops the standard 100-unit macOS Dock margin from 1024x1024 tiles.
    /// </param>
    /// <returns>The encoded PNG bytes on success, or an error reason on failure.</returns>
    internal static Result<byte[]> RenderPngBytes(string svgPath, int sizePx, bool cropDockMargin)
    {
        return RenderSvgToPng(svgPath, sizePx, cropDockMargin, light: null);
    }

    /// <summary>
    /// Pre-renders encoded ICO bytes for every <see cref="Light"/> value from <paramref name="svgPath"/>.
    /// </summary>
    /// <param name="svgPath">Local path to the small tray SVG file.</param>
    /// <returns>
    /// A dictionary containing every <see cref="Light"/> icon's ICO bytes on success, or
    /// <see langword="null"/> if any render fails.
    /// </returns>
    internal static Dictionary<Light, byte[]>? RenderAllTrayIconBytes(string svgPath)
    {
        Dictionary<Light, byte[]> icons = new Dictionary<Light, byte[]>();
        foreach (Light light in Enum.GetValues<Light>())
        {
            // Light.Good renders the clean app icon without a status badge dot.
            Light? badgeLight = light == Light.Good ? null : light;
            Result<byte[]> pngResult = RenderSvgToPng(svgPath, DefaultTrayIconSize, cropDockMargin: true, light: badgeLight);
            if (!pngResult.IsSuccess || pngResult.Value is null)
            {
                return null;
            }

            // H.NotifyIcon disposes the previous TaskbarIcon.Icon whenever a new Icon is assigned;
            // caching pure ICO bytes lets the shell decode a fresh Icon on each transition without
            // sharing native HICON ownership.
            icons[light] = IcoEncoder.Encode([new IcoFrame(DefaultTrayIconSize, pngResult.Value)]);
        }

        return icons;
    }

    /// <summary>
    /// Decodes a fresh Win32 <see cref="Icon"/> from encoded ICO bytes.
    /// </summary>
    /// <param name="icoBytes">Encoded ICO bytes produced by <see cref="IcoEncoder"/>.</param>
    /// <returns>A newly allocated <see cref="Icon"/> owned by the caller.</returns>
    internal static Icon DecodeIcon(byte[] icoBytes)
    {
        using MemoryStream stream = new MemoryStream(icoBytes, writable: false);
        return new Icon(stream);
    }

    /// <summary>
    /// Renders an unbadged cropped icon from <paramref name="svgPath"/> for use as a window icon.
    /// </summary>
    /// <param name="svgPath">Local path to the SVG file.</param>
    /// <param name="sizePx">Target square dimension in pixels.</param>
    /// <returns>A frozen <see cref="ImageSource"/> on success, or an error reason on failure.</returns>
    internal static Result<ImageSource> RenderWindowIcon(string svgPath, int sizePx = DefaultWindowIconSize)
    {
        Result<byte[]> pngResult = RenderPngBytes(svgPath, sizePx, cropDockMargin: true);
        if (!pngResult.IsSuccess || pngResult.Value is null)
        {
            return new Result<ImageSource>(null, pngResult.Error ?? "Failed to render window icon.");
        }

        return DecodeFrozenImage(pngResult.Value);
    }

    private static Result<byte[]> RenderSvgToPng(
        string svgPath,
        int sizePx,
        bool cropDockMargin,
        Light? light)
    {
        if (string.IsNullOrWhiteSpace(svgPath))
        {
            return new Result<byte[]>(null, "SVG path is required.");
        }

        if (sizePx <= 0)
        {
            return new Result<byte[]>(null, "Icon size must be positive.");
        }

        using NativeFileOpener.OpenedFile opened = NativeFileOpener.OpenForRead(svgPath);
        if (opened.Stream is null)
        {
            return new Result<byte[]>(null, "SVG file could not be opened or is not a regular local file within the 1 MiB limit.");
        }

        using SKSvg svg = new SKSvg();
        try
        {
            _ = svg.Load(opened.Stream);
        }
        catch (Exception ex) when (ex is XmlException or IOException or ArgumentException or FormatException or InvalidOperationException or NotSupportedException or OverflowException)
        {
            return new Result<byte[]>(null, "SVG file is corrupt or unsupported.");
        }

        SKPicture? picture = svg.Picture;
        if (picture is null)
        {
            return new Result<byte[]>(null, "SVG file did not produce a renderable picture.");
        }

        SKRect bounds = picture.CullRect;
        if (bounds.Width <= 0f || bounds.Height <= 0f)
        {
            return new Result<byte[]>(null, "SVG picture has empty bounds.");
        }

        SKRect sourceRect = ResolveSourceRect(bounds, cropDockMargin);
        return RasterizePicture(picture, sourceRect, sizePx, light);
    }

    private static SKRect ResolveSourceRect(SKRect bounds, bool cropDockMargin)
    {
        if (cropDockMargin
            && Math.Abs(bounds.Left) < DockMatchEpsilon
            && Math.Abs(bounds.Top) < DockMatchEpsilon
            && Math.Abs(bounds.Width - DockCanvasSize) < DockMatchEpsilon
            && Math.Abs(bounds.Height - DockCanvasSize) < DockMatchEpsilon)
        {
            return new SKRect(
                DockMargin,
                DockMargin,
                DockCanvasSize - DockMargin,
                DockCanvasSize - DockMargin);
        }

        return bounds;
    }

    private static Result<byte[]> RasterizePicture(
        SKPicture picture,
        SKRect sourceRect,
        int sizePx,
        Light? light)
    {
        SKImageInfo info = new SKImageInfo(sizePx, sizePx, SKColorType.Bgra8888, SKAlphaType.Premul);
        using SKBitmap bitmap = new SKBitmap(info);
        using SKCanvas canvas = new SKCanvas(bitmap);
        canvas.Clear(SKColors.Transparent);

        float scale = Math.Min(sizePx / sourceRect.Width, sizePx / sourceRect.Height);
        float destWidth = sourceRect.Width * scale;
        float destHeight = sourceRect.Height * scale;
        float offsetX = ((sizePx - destWidth) / 2f) - (sourceRect.Left * scale);
        float offsetY = ((sizePx - destHeight) / 2f) - (sourceRect.Top * scale);
        SKMatrix matrix = SKMatrix.CreateScaleTranslation(scale, scale, offsetX, offsetY);

        canvas.Save();
        canvas.ClipRect(new SKRect(0f, 0f, sizePx, sizePx));
        if (light == Light.Off)
        {
            using SKPaint dimPaint = new SKPaint
            {
                Color = new SKColor(0xFF, 0xFF, 0xFF, OffAlpha),
                IsAntialias = true,
            };
            canvas.DrawPicture(picture, in matrix, dimPaint);
        }
        else
        {
            canvas.DrawPicture(picture, in matrix);
        }

        canvas.Restore();

        if (light is Light statusLight)
        {
            DrawStatusDot(canvas, sizePx, statusLight);
        }

        canvas.Flush();
        using SKImage image = SKImage.FromBitmap(bitmap);
        using SKData? encoded = image.Encode(SKEncodedImageFormat.Png, PngQuality);
        if (encoded is null)
        {
            return new Result<byte[]>(null, "Failed to encode rendered icon as PNG.");
        }

        return new Result<byte[]>(encoded.ToArray(), null);
    }

    private static void DrawStatusDot(SKCanvas canvas, int sizePx, Light light)
    {
        float radius = sizePx * DotRadiusRatio;
        float centerX = sizePx - radius - DotEdgeInset;
        float centerY = sizePx - radius - DotEdgeInset;

        using SKPaint cutoutPaint = new SKPaint
        {
            Color = CutoutRingColor,
            Style = SKPaintStyle.Fill,
            IsAntialias = true,
        };
        canvas.DrawCircle(centerX, centerY, radius + CutoutRingPadding, cutoutPaint);

        if (light == Light.Off)
        {
            float strokeWidth = Math.Max(MinOffStrokeWidth, sizePx * OffStrokeRatio);
            using SKPaint ringPaint = new SKPaint
            {
                Color = UnknownColor,
                Style = SKPaintStyle.Stroke,
                StrokeWidth = strokeWidth,
                IsAntialias = true,
            };
            canvas.DrawCircle(centerX, centerY, Math.Max(1f, radius - (strokeWidth / 2f)), ringPaint);
            return;
        }

        using SKPaint fillPaint = new SKPaint
        {
            Color = ResolveLightColor(light),
            Style = SKPaintStyle.Fill,
            IsAntialias = true,
        };
        canvas.DrawCircle(centerX, centerY, Math.Max(1f, radius - DotInnerInset), fillPaint);
    }

    private static SKColor ResolveLightColor(Light light) => light switch
    {
        Light.Good => GoodColor,
        Light.Attention => AttentionColor,
        Light.Failed => FailedColor,
        Light.Finding => FindingColor,
        Light.Unknown => UnknownColor,
        Light.Off => UnknownColor,
        _ => UnknownColor,
    };

    private static Result<ImageSource> DecodeFrozenImage(byte[] pngBytes)
    {
        try
        {
            using MemoryStream stream = new MemoryStream(pngBytes, writable: false);
            BitmapImage bitmap = new BitmapImage();
            bitmap.BeginInit();
            bitmap.CacheOption = BitmapCacheOption.OnLoad;
            bitmap.StreamSource = stream;
            bitmap.EndInit();
            bitmap.Freeze();
            return new Result<ImageSource>(bitmap, null);
        }
        catch (Exception ex) when (ex is IOException or NotSupportedException or InvalidOperationException)
        {
            return new Result<ImageSource>(null, "Failed to decode rendered PNG into a WPF image.");
        }
    }
}
