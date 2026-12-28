using System;
using Xunit;

namespace TrayKit.Core.Tests;

public sealed class BarSpeechTests
{
    [Theory]
    [InlineData(Light.Finding, 1, "Example Tool: 1 to triage")]
    [InlineData(Light.Finding, 3, "Example Tool: 3 to triage")]
    [InlineData(Light.Attention, 1, "Example Tool: 1 alert")]
    [InlineData(Light.Attention, 3, "Example Tool: 3 alerts")]
    [InlineData(Light.Failed, 1, "Example Tool: 1 failure")]
    [InlineData(Light.Failed, 3, "Example Tool: 3 failures")]
    [InlineData(Light.Unknown, 1, "Example Tool: 1 unknown")]
    [InlineData(Light.Unknown, 3, "Example Tool: 3 unknown")]
    [InlineData(Light.Good, 1, "Example Tool: 1 alert")]
    [InlineData(Light.Good, 3, "Example Tool: 3 alerts")]
    [InlineData(Light.Off, 1, "Example Tool: 1 alert")]
    [InlineData(Light.Off, 3, "Example Tool: 3 alerts")]
    public void Describe_with_nonzero_count_uses_light_specific_wording(Light light, int count, string expected)
    {
        TraySummary summary = new TraySummary(count, light, Array.Empty<TrayRow>(), false);

        Assert.Equal(expected, BarSpeech.Describe("Example Tool", summary));
    }

    [Theory]
    [InlineData(Light.Good, "Example Tool: all clear")]
    [InlineData(Light.Attention, "Example Tool: alert")]
    [InlineData(Light.Failed, "Example Tool: failed")]
    [InlineData(Light.Unknown, "Example Tool: status unknown")]
    [InlineData(Light.Finding, "Example Tool: to triage")]
    [InlineData(Light.Off, "Example Tool: switched off")]
    public void Describe_with_zero_count_describes_light(Light light, string expected)
    {
        TraySummary summary = new TraySummary(0, light, Array.Empty<TrayRow>(), false);

        Assert.Equal(expected, BarSpeech.Describe("Example Tool", summary));
    }

    [Theory]
    [InlineData(Light.Finding, 1, "1 to triage")]
    [InlineData(Light.Finding, 16, "16 to triage")]
    [InlineData(Light.Attention, 1, "1 alert")]
    [InlineData(Light.Attention, 2, "2 alerts")]
    [InlineData(Light.Failed, 1, "1 failure")]
    [InlineData(Light.Failed, 3, "3 failures")]
    [InlineData(Light.Unknown, 1, "1 unknown")]
    [InlineData(Light.Unknown, 3, "3 unknown")]
    [InlineData(Light.Good, 1, "1 alert")]
    [InlineData(Light.Good, 3, "3 alerts")]
    [InlineData(Light.Off, 1, "1 alert")]
    [InlineData(Light.Off, 3, "3 alerts")]
    public void Words_with_nonzero_count_omits_app_prefix(Light light, int count, string expected)
    {
        TraySummary summary = new TraySummary(count, light, Array.Empty<TrayRow>(), false);

        Assert.Equal(expected, BarSpeech.Words(summary));
    }

    [Theory]
    [InlineData(Light.Good, "all clear")]
    [InlineData(Light.Attention, "alert")]
    [InlineData(Light.Failed, "failed")]
    [InlineData(Light.Unknown, "status unknown")]
    [InlineData(Light.Finding, "to triage")]
    [InlineData(Light.Off, "switched off")]
    public void Words_with_zero_count_omits_app_prefix(Light light, string expected)
    {
        TraySummary summary = new TraySummary(0, light, Array.Empty<TrayRow>(), false);

        Assert.Equal(expected, BarSpeech.Words(summary));
    }
}
