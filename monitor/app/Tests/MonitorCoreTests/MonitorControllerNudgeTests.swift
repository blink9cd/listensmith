import Foundation
import Testing

@testable import MonitorCore

// The Lyrics timing row through the controller: when it shows, what a step posts, and how
// a saved nudge and the relay's frame refetch the lyrics.

/// A started controller over fakes, counting changes.
@MainActor
private final class Rig {
  let source = FakeEventSource()
  let fetcher = FakeFetcher()
  let poster = FakePoster()
  let tokens = FakeTokenReader()
  let controller: MonitorController
  var changes = 0

  init(settings: SettingsLoad = .loaded(Sample.settings), values: [String: Bool] = [:]) {
    controller = MonitorController(
      settings: settings, runner: FakeRunner(), source: source, clock: FakeClock(),
      fetcher: fetcher, poster: poster, tokens: tokens,
      preferences: FakePreferenceStore(values: values),
      acknowledgmentStore: FakeAcknowledgmentStore(), hostName: Sample.hostName)
    controller.onChange = { [unowned self] in self.changes += 1 }
    controller.start()
  }

  /// Send `frame`, then answer the lyrics fetch it starts with `lyrics`.
  func play(_ frame: String = Sample.frame(), lyrics: Data = Sample.timedLyrics) {
    source.send(frame)
    fetcher.answer(.fetched(lyrics))
  }

  /// The menu's Lyrics timing row now.
  var timing: LyricsTimingRow? {
    guard case .ready(let ready) = controller.menu().content else { return nil }
    return ready.lyricsTiming
  }
}

/// The relay's 200 answer saving `milliseconds`.
private func saved(_ milliseconds: Int) -> FetchOutcome {
  .fetched(Data("{\"lyrics_offset_ms\": \(milliseconds)}".utf8))
}

// MARK: the row

@MainActor
@Test func timedLyricsShowTheRowWithTheFramesNudge() {
  let rig = Rig()
  rig.play(Sample.frame(offset: 500))
  #expect(rig.timing == LyricsTimingRow(offsetText: "+0.50 s"))
}

@MainActor
@Test func aFrameWithoutTheFieldShowsZero() {
  let rig = Rig()
  rig.play()
  #expect(rig.timing == LyricsTimingRow(offsetText: "0.00 s"))
}

@MainActor
@Test(arguments: [Sample.untimedLyrics, Sample.noLyrics])
func lyricsWithoutTimingShowNoRow(lyrics: Data) {
  let rig = Rig()
  rig.play(lyrics: lyrics)
  #expect(rig.timing == nil)
}

@MainActor
@Test func lyricsStillLoadingShowNoRow() {
  let rig = Rig()
  rig.source.send(Sample.frame())
  #expect(rig.timing == nil)
}

@MainActor
@Test func theRowShowsWithTheMenuLyricsSwitchedOff() {
  let rig = Rig(values: [PreferenceKey.showMenuLyrics: false])
  rig.play()
  #expect(rig.timing == LyricsTimingRow(offsetText: "0.00 s"))
}

@MainActor
@Test func theUnconfiguredMenuHasNoRowAndANudgeDoesNothing() {
  let rig = Rig(settings: .failed(.missing))
  rig.controller.nudgeLyrics(.earlier)
  #expect(rig.timing == nil)
  #expect(rig.tokens.reads == 0)
}

// MARK: a step

@MainActor
@Test func aStepPostsTheShownKeyAndWord() throws {
  let rig = Rig()
  rig.play()
  rig.controller.nudgeLyrics(.later)
  let request = try #require(rig.poster.requests.first?.request)
  let body = try #require(
    JSONSerialization.jsonObject(with: request.body) as? [String: String])
  #expect(body == ["key": "k-7f3a", "step": "later"])
}

@MainActor
@Test func aStepWithoutTimedLyricsPostsNothing() {
  let rig = Rig()
  rig.play(lyrics: Sample.untimedLyrics)
  rig.controller.nudgeLyrics(.earlier)
  rig.source.send(Sample.frame(key: "k-8b1c"))
  rig.controller.nudgeLyrics(.earlier)
  #expect(rig.poster.requests.isEmpty)
}

@MainActor
@Test func aTwoHundredShowsTheNewNudgeAndRefetchesTheLyrics() {
  let rig = Rig()
  rig.play()
  rig.controller.nudgeLyrics(.earlier)
  let before = rig.changes
  rig.poster.answer(saved(250))
  #expect(rig.timing == LyricsTimingRow(offsetText: "+0.25 s"))
  #expect(rig.fetcher.requests.count == 2)
  #expect(rig.changes == before + 1)
  // The frame the relay then republishes carries the same nudge: nothing more to fetch.
  rig.source.send(Sample.frame(offset: 250))
  #expect(rig.fetcher.requests.count == 2)
}

@MainActor
@Test func twoStepsAnsweredOutOfOrderKeepTheNewestNudge() {
  let rig = Rig()
  rig.play()
  rig.controller.nudgeLyrics(.earlier)
  rig.controller.nudgeLyrics(.earlier)
  rig.poster.answer(saved(750), at: 1)
  rig.poster.answer(saved(500), at: 0)
  #expect(rig.timing == LyricsTimingRow(offsetText: "+0.75 s"))
  // One refetch for the newest answer; the older answer's would have been pointless.
  #expect(rig.fetcher.requests.count == 2)
}

@MainActor
@Test func aFailedStepLeavesTheLyricsAndTheNudgeAsTheyAre() {
  let rig = Rig()
  rig.play(Sample.frame(offset: -250))
  rig.controller.nudgeLyrics(.reset)
  let before = rig.changes
  rig.poster.answer(.failed("the relay answered HTTP 401"))
  #expect(rig.timing == LyricsTimingRow(offsetText: "-0.25 s"))
  #expect(rig.fetcher.requests.count == 1)
  #expect(rig.changes == before)
}

@MainActor
@Test func aTwoHundredAfterTheTrackChangedRefetchesNothing() {
  let rig = Rig()
  rig.play()
  rig.controller.nudgeLyrics(.earlier)
  rig.source.send(Sample.frame(key: "k-8b1c"))
  rig.poster.answer(saved(250))
  #expect(rig.fetcher.requests.map(\.url.lastPathComponent) == ["k-7f3a", "k-8b1c"])
}

@MainActor
@Test func stoppingCancelsAStepInFlight() {
  let rig = Rig()
  rig.play()
  rig.controller.nudgeLyrics(.earlier)
  rig.controller.stop()
  #expect(rig.poster.requests[0].handle.canceled)
}

@MainActor
@Test func aTwoHundredAfterTheControllerIsGoneDoesNothing() {
  let source = FakeEventSource()
  let fetcher = FakeFetcher()
  let poster = FakePoster()
  var controller: MonitorController? = MonitorController(
    settings: .loaded(Sample.settings), runner: FakeRunner(), source: source,
    clock: FakeClock(), fetcher: fetcher, poster: poster, tokens: FakeTokenReader(),
    preferences: FakePreferenceStore(), acknowledgmentStore: FakeAcknowledgmentStore(),
    hostName: Sample.hostName)
  controller?.start()
  source.send(Sample.frame())
  fetcher.answer(.fetched(Sample.timedLyrics))
  controller?.nudgeLyrics(.later)
  controller = nil
  poster.answer(saved(-250))
  #expect(fetcher.requests.count == 1)
}

// MARK: the relay's frame

@MainActor
@Test func aFrameWithANewNudgeForTheSameTrackRefetchesTheLyrics() {
  let rig = Rig()
  rig.play()
  rig.source.send(Sample.frame(offset: 750))
  #expect(rig.fetcher.requests.map(\.url.lastPathComponent) == ["k-7f3a", "k-7f3a"])
  #expect(rig.timing == LyricsTimingRow(offsetText: "+0.75 s"))
}
