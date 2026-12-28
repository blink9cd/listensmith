using System.Collections.Generic;
using Xunit;

namespace TrayKit.Core.Tests;

public sealed class TrayIconCacheTests
{
    [Fact]
    public void TrySelect_returns_bytes_on_round_trip_light_transitions_and_skips_unchanged()
    {
        byte[] goodBytes = [1, 2, 3];
        byte[] attentionBytes = [4, 5, 6];
        TrayIconCache cache = new TrayIconCache();
        cache.Reset(new Dictionary<Light, byte[]>
        {
            [Light.Good] = goodBytes,
            [Light.Attention] = attentionBytes,
        });

        Assert.True(cache.TrySelect(Light.Good, out byte[]? first));
        Assert.Same(goodBytes, first);

        // Repeated refreshes at the same light must be no-ops.
        Assert.False(cache.TrySelect(Light.Good, out byte[]? duplicate));
        Assert.Null(duplicate);

        // Transitioning away and back to Light.Good must still return intact bytes.
        Assert.True(cache.TrySelect(Light.Attention, out byte[]? second));
        Assert.Same(attentionBytes, second);

        Assert.True(cache.TrySelect(Light.Good, out byte[]? third));
        Assert.Same(goodBytes, third);
    }

    [Fact]
    public void TrySelect_returns_null_bytes_when_unpopulated_or_light_missing()
    {
        TrayIconCache cache = new TrayIconCache();

        Assert.True(cache.TrySelect(Light.Unknown, out byte[]? missingWhenNull));
        Assert.Null(missingWhenNull);
        Assert.False(cache.TrySelect(Light.Unknown, out byte[]? repeatedNull));
        Assert.Null(repeatedNull);

        cache.Reset(new Dictionary<Light, byte[]>
        {
            [Light.Good] = [7, 8],
        });

        // Reset clears the active light so the next selection always applies.
        Assert.True(cache.TrySelect(Light.Unknown, out byte[]? missingKey));
        Assert.Null(missingKey);

        Assert.True(cache.TrySelect(Light.Good, out byte[]? presentKey));
        Assert.Equal([7, 8], presentKey);
    }
}
