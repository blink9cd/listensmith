import Foundation
import Testing

@testable import MonitorCore

/// A lyrics feed over a fake fetcher, counting its change calls.
@MainActor
private final class Rig {
  let fetcher = FakeFetcher()
  let feed: LyricsFeed
  var changes = 0

  init() {
    feed = LyricsFeed(settings: Sample.settings, fetcher: fetcher)
    feed.onChange = { [unowned self] in self.changes += 1 }
  }
}

@MainActor
@Test func followingAKeyFetchesItsLyricsWithinTheLimits() throws {
  let rig = Rig()
  rig.feed.follow(key: "k-7f3a")
  let request = try #require(rig.fetcher.requests.first)
  #expect(request.url.absoluteString == "http://127.0.0.1:47832/lyrics/k-7f3a")
  #expect(request.timeoutSeconds == 10)
  #expect(request.maxBytes == 2_097_152)
  #expect(rig.feed.state == .unknown)
  #expect(rig.changes == 0)
}

@MainActor
@Test func anAnswerLoadsTheLyricsAndTellsTheListener() {
  let rig = Rig()
  rig.feed.follow(key: "k-7f3a")
  rig.fetcher.answer(.fetched(Sample.timedLyrics))
  #expect(rig.feed.state == .loaded(.timed(Sample.timedLines)))
  #expect(rig.changes == 1)
}

@MainActor
@Test func aFailedOrUndecodableAnswerLeavesTheLyricsUnknown() {
  let rig = Rig()
  rig.feed.follow(key: "k-7f3a")
  rig.fetcher.answer(.failed("the relay answered HTTP 404"))
  #expect(rig.feed.state == .unknown)
  rig.feed.follow(key: "k-8b1c")
  rig.fetcher.answer(.fetched(Data("not json".utf8)))
  #expect(rig.feed.state == .unknown)
  #expect(rig.changes == 0)
}

@MainActor
@Test func theSameKeyAgainFetchesNothingEvenAfterAFailure() {
  let rig = Rig()
  rig.feed.follow(key: "k-7f3a")
  rig.fetcher.answer(.failed("timed out"))
  rig.feed.follow(key: "k-7f3a")
  #expect(rig.fetcher.requests.count == 1)
  #expect(rig.feed.key == "k-7f3a")
}

@MainActor
@Test func aNewKeyCancelsTheFetchInFlightAndClearsTheLyrics() {
  let rig = Rig()
  rig.feed.follow(key: "k-7f3a")
  rig.fetcher.answer(.fetched(Sample.noLyrics))
  #expect(rig.feed.state == .loaded(.none))
  rig.feed.follow(key: "k-8b1c")
  #expect(rig.feed.state == .unknown)
  #expect(rig.changes == 2)
  rig.feed.follow(key: "k-9d2e")
  #expect(rig.fetcher.requests[1].handle.canceled)
  #expect(rig.fetcher.requests.count == 3)
  #expect(rig.fetcher.requests[2].url.lastPathComponent == "k-9d2e")
}

@MainActor
@Test func anAnswerForAKeyNoLongerCurrentIsDropped() {
  let rig = Rig()
  rig.feed.follow(key: "k-7f3a")
  rig.feed.follow(key: "k-8b1c")
  rig.fetcher.answer(.fetched(Sample.timedLyrics), at: 0)
  #expect(rig.feed.state == .unknown)
  #expect(rig.changes == 0)
  rig.fetcher.answer(.fetched(Sample.untimedLyrics), at: 1)
  #expect(rig.feed.state == .loaded(.untimed("salt on the window")))
}

@MainActor
@Test func noKeyClearsAndFetchesNothing() {
  let rig = Rig()
  rig.feed.follow(key: "k-7f3a")
  rig.fetcher.answer(.fetched(Sample.noLyrics))
  rig.feed.follow(key: nil)
  #expect(rig.feed.state == .unknown)
  #expect(rig.feed.key == nil)
  #expect(rig.fetcher.requests.count == 1)
}

@MainActor
@Test func stoppingCancelsTheFetchAndForgetsTheKey() {
  let rig = Rig()
  rig.feed.follow(key: "k-7f3a")
  rig.fetcher.answer(.fetched(Sample.noLyrics))
  rig.feed.follow(key: "k-8b1c")
  rig.feed.stop()
  #expect(rig.fetcher.requests[1].handle.canceled)
  rig.fetcher.answer(.fetched(Sample.noLyrics), at: 1)
  #expect(rig.feed.state == .unknown)
  rig.feed.follow(key: "k-8b1c")
  #expect(rig.fetcher.requests.count == 3)
}

@MainActor
@Test func anAnswerAfterTheFeedIsGoneDoesNothing() {
  let fetcher = FakeFetcher()
  var feed: LyricsFeed? = LyricsFeed(settings: Sample.settings, fetcher: fetcher)
  feed?.follow(key: "k-7f3a")
  feed = nil
  fetcher.answer(.fetched(Sample.timedLyrics))
  #expect(feed == nil)
}

// MARK: the saved nudge

@MainActor
@Test func aNewKeyTakesItsOffsetWithoutAnExtraFetch() {
  let rig = Rig()
  rig.feed.follow(key: "k-7f3a", offsetMs: 500)
  #expect(rig.feed.offsetMs == 500)
  #expect(rig.fetcher.requests.count == 1)
  rig.feed.follow(key: "k-8b1c")
  #expect(rig.feed.offsetMs == 0)
}

@MainActor
@Test func theSameKeyWithAChangedOffsetRefetchesKeepingTheLyricsShown() {
  let rig = Rig()
  rig.feed.follow(key: "k-7f3a")
  rig.fetcher.answer(.fetched(Sample.timedLyrics))
  rig.feed.follow(key: "k-7f3a", offsetMs: -250)
  #expect(rig.fetcher.requests.count == 2)
  #expect(rig.fetcher.requests[1].url.lastPathComponent == "k-7f3a")
  #expect(rig.feed.offsetMs == -250)
  #expect(rig.feed.state == .loaded(.timed(Sample.timedLines)))
  rig.feed.follow(key: "k-7f3a", offsetMs: -250)
  #expect(rig.fetcher.requests.count == 2)
}

@MainActor
@Test func aRefetchCancelsTheOneBeforeAndItsAnswerReplacesTheLyrics() {
  let rig = Rig()
  rig.feed.follow(key: "k-7f3a")
  rig.feed.follow(key: "k-7f3a", offsetMs: 250)
  #expect(rig.fetcher.requests[0].handle.canceled)
  rig.fetcher.answer(.fetched(Sample.timedLyrics), at: 0)
  #expect(rig.feed.state == .unknown)
  rig.fetcher.answer(.fetched(Sample.untimedLyrics), at: 1)
  #expect(rig.feed.state == .loaded(.untimed("salt on the window")))
}

@MainActor
@Test func aFailedRefetchLeavesTheLyricsAsTheyAre() {
  let rig = Rig()
  rig.feed.follow(key: "k-7f3a")
  rig.fetcher.answer(.fetched(Sample.timedLyrics))
  rig.feed.follow(key: "k-7f3a", offsetMs: 750)
  rig.fetcher.answer(.failed("the relay answered HTTP 500"))
  #expect(rig.feed.state == .loaded(.timed(Sample.timedLines)))
  #expect(rig.changes == 1)
}

@MainActor
@Test func aSavedNudgeForTheKeyFollowedRefetchesAndIsKept() {
  let rig = Rig()
  rig.feed.follow(key: "k-7f3a")
  rig.fetcher.answer(.fetched(Sample.timedLyrics))
  rig.feed.saved(offsetMs: 250, forKey: "k-7f3a")
  #expect(rig.feed.offsetMs == 250)
  #expect(rig.fetcher.requests.count == 2)
  // The frame the relay republishes carries the same offset, so it fetches nothing more.
  rig.feed.follow(key: "k-7f3a", offsetMs: 250)
  #expect(rig.fetcher.requests.count == 2)
}

@MainActor
@Test func aSavedNudgeForAnotherKeyDoesNothing() {
  let rig = Rig()
  rig.feed.follow(key: "k-8b1c")
  rig.feed.saved(offsetMs: 250, forKey: "k-7f3a")
  #expect(rig.feed.offsetMs == 0)
  #expect(rig.fetcher.requests.count == 1)
}

@MainActor
@Test func anOffsetWithNoKeyFetchesNothing() {
  let rig = Rig()
  rig.feed.follow(key: nil, offsetMs: 250)
  #expect(rig.fetcher.requests.isEmpty)
}

@MainActor
@Test func theSameKeyRefetchesWhenLyricsCachedFlips() {
  let rig = Rig()
  rig.feed.follow(key: "k-7f3a", offsetMs: 0, lyricsCached: false)
  rig.fetcher.answer(.fetched(Sample.noLyrics))
  #expect(rig.feed.state == .loaded(.none))
  #expect(!rig.feed.lyricsCached)

  // Auto-fetch completes in the background for the same key -> refetches /lyrics/<key>.
  rig.feed.follow(key: "k-7f3a", offsetMs: 0, lyricsCached: true)
  #expect(rig.feed.lyricsCached)
  #expect(rig.fetcher.requests.count == 2)
  rig.fetcher.answer(.fetched(Sample.timedLyrics))
  #expect(rig.feed.state == .loaded(.timed(Sample.timedLines)))

  // Repeated frame with same lyricsCached does not refetch.
  rig.feed.follow(key: "k-7f3a", offsetMs: 0, lyricsCached: true)
  #expect(rig.fetcher.requests.count == 2)

  // "Wrong lyrics (never search)" clears lyrics_cached -> refetches /lyrics/<key>.
  rig.feed.follow(key: "k-7f3a", offsetMs: 0, lyricsCached: false)
  #expect(!rig.feed.lyricsCached)
  #expect(rig.fetcher.requests.count == 3)
  rig.fetcher.answer(.fetched(Sample.noLyrics))
  #expect(rig.feed.state == .loaded(.none))

  rig.feed.stop()
  #expect(!rig.feed.lyricsCached)
}

@MainActor
@Test func theSameKeyRefetchesWhenLyricsRevAdvances() {
  let rig = Rig()
  rig.feed.follow(key: "k-pod1", offsetMs: 0, lyricsCached: false, lyricsRev: 0)
  rig.fetcher.answer(.fetched(Sample.noLyrics))
  #expect(rig.feed.state == .loaded(.none))
  #expect(rig.feed.lyricsRev == 0)

  // Async Shazam alignment lands on relay -> lyrics_rev increments and refetches /lyrics/<key>.
  rig.feed.follow(key: "k-pod1", offsetMs: 0, lyricsCached: false, lyricsRev: 1)
  #expect(rig.feed.lyricsRev == 1)
  #expect(rig.fetcher.requests.count == 2)
  rig.fetcher.answer(.fetched(Sample.timedLyrics))
  #expect(rig.feed.state == .loaded(.timed(Sample.timedLines)))

  // Repeated frame with same lyricsRev does not refetch.
  rig.feed.follow(key: "k-pod1", offsetMs: 0, lyricsCached: false, lyricsRev: 1)
  #expect(rig.fetcher.requests.count == 2)

  // Decoding a relay view preserves lyrics_rev and defaults to 0 when absent.
  let withRev = RelayView.decode(#"{"state":"playing","lyrics_rev":2}"#)
  #expect(withRev?.lyricsRev == 2)
  let withoutRev = RelayView.decode(#"{"state":"playing"}"#)
  #expect(withoutRev?.lyricsRev == 0)

  rig.feed.stop()
  #expect(rig.feed.lyricsRev == 0)
}
