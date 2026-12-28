using Xunit;

namespace TrayKit.Core.Tests;

public sealed class LightTests
{
    [Theory]
    [InlineData(Light.Failed, 0)]
    [InlineData(Light.Attention, 1)]
    [InlineData(Light.Unknown, 2)]
    [InlineData(Light.Finding, 3)]
    [InlineData(Light.Good, 4)]
    [InlineData(Light.Off, 4)]
    public void Rank_matches_menubar_kit_order(Light light, int expectedRank)
    {
        Assert.Equal(expectedRank, light.Rank());
    }

    [Theory]
    [InlineData(Light.Good, "healthy")]
    [InlineData(Light.Attention, "alert")]
    [InlineData(Light.Failed, "failed")]
    [InlineData(Light.Unknown, "cannot judge")]
    [InlineData(Light.Finding, "finding")]
    [InlineData(Light.Off, "switched off")]
    public void SpokenName_matches_menubar_kit_words(Light light, string expected)
    {
        Assert.Equal(expected, light.SpokenName());
    }
}
