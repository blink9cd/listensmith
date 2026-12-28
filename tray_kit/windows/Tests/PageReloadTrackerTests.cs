using Xunit;

namespace TrayKit.Core.Tests;

public sealed class PageReloadTrackerTests
{
    [Fact]
    public void Observe_tracks_changes_and_missing_transitions()
    {
        PageReloadTracker tracker = new PageReloadTracker();
        FileFingerprint first = new FileFingerprint(100, 50);
        FileFingerprint second = new FileFingerprint(200, 60);

        Assert.Null(tracker.WatchedPath);
        Assert.Equal(PageReloadAction.None, tracker.Observe(null));
        Assert.Equal(PageReloadAction.Reload, tracker.Observe(first));
        Assert.Equal(PageReloadAction.None, tracker.Observe(first));
        Assert.Equal(PageReloadAction.Reload, tracker.Observe(second));
        Assert.Equal(PageReloadAction.BecameMissing, tracker.Observe(null));
        Assert.Equal(PageReloadAction.None, tracker.Observe(null));
    }

    [Fact]
    public void Reset_sets_watched_path_and_baseline()
    {
        PageReloadTracker tracker = new PageReloadTracker();
        FileFingerprint initial = new FileFingerprint(100, 50);

        tracker.Reset("C:\\Example\\pages\\status.html", initial);

        Assert.Equal("C:\\Example\\pages\\status.html", tracker.WatchedPath);
        Assert.Equal(PageReloadAction.None, tracker.Observe(initial));
        Assert.Equal(PageReloadAction.Reload, tracker.Observe(new FileFingerprint(101, 50)));
    }
}
