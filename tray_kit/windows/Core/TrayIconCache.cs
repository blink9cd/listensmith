using System.Collections.Generic;

namespace TrayKit.Core;

/// <summary>
/// Caches encoded ICO bytes per <see cref="Light"/> and suppresses redundant icon assignments so
/// the tray shell decodes a fresh <c>System.Drawing.Icon</c> only on actual state transitions.
/// </summary>
public sealed class TrayIconCache
{
    private IReadOnlyDictionary<Light, byte[]>? icoBytesByLight;
    private Light? activeLight;

    /// <summary>
    /// Replaces the cached ICO bytes and clears the active light so the next selection applies.
    /// </summary>
    /// <param name="nextBytes">Encoded ICO bytes keyed by <see cref="Light"/>, or <see langword="null"/>.</param>
    public void Reset(IReadOnlyDictionary<Light, byte[]>? nextBytes)
    {
        icoBytesByLight = nextBytes;
        activeLight = null;
    }

    /// <summary>
    /// Selects the ICO bytes for <paramref name="nextLight"/> when the light has changed.
    /// </summary>
    /// <param name="nextLight">The light to display.</param>
    /// <param name="icoBytes">
    /// The encoded ICO bytes when an SVG icon is available for <paramref name="nextLight"/>, or
    /// <see langword="null"/> when the caller should fall back to static resources or skip updating.
    /// </param>
    /// <returns>
    /// <see langword="true"/> when the tray icon should be updated; <see langword="false"/> when
    /// <paramref name="nextLight"/> is already active.
    /// </returns>
    public bool TrySelect(Light nextLight, out byte[]? icoBytes)
    {
        if (activeLight == nextLight)
        {
            icoBytes = null;
            return false;
        }

        activeLight = nextLight;
        if (icoBytesByLight is not null && icoBytesByLight.TryGetValue(nextLight, out byte[]? cached))
        {
            icoBytes = cached;
        }
        else
        {
            icoBytes = null;
        }

        return true;
    }
}
