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
  #expect(request.maxBytes == 1_048_576)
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
