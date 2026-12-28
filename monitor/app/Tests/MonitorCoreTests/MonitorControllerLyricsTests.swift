import Foundation
import Testing

@testable import MonitorCore

/// A started controller over fakes, its preferences stored as `values`, counting changes.
@MainActor
private final class Rig {
  let source = FakeEventSource()
  let clock = FakeClock()
  let fetcher = FakeFetcher()
  let store: FakePreferenceStore
  let controller: MonitorController
  var changes = 0

  init(values: [String: Bool] = [:], settings: SettingsLoad = .loaded(Sample.settings)) {
    store = FakePreferenceStore(values: values)
    controller = MonitorController(
      settings: settings, runner: FakeRunner(), source: source, clock: clock, fetcher: fetcher,
      poster: FakePoster(), tokens: FakeTokenReader(), preferences: store,
      acknowledgmentStore: FakeAcknowledgmentStore(), hostName: Sample.hostName)
    controller.onChange = { [unowned self] in self.changes += 1 }
    controller.start()
  }

  /// Send `frame`, then answer the lyrics fetch it starts with `lyrics`.
  func play(_ frame: String = Sample.frame(), lyrics: Data = Sample.timedLyrics) {
    source.send(frame)
    fetcher.answer(.fetched(lyrics))
  }

  /// The menu's lyrics section now.
  var section: LyricsSection? {
    guard case .ready(let ready) = controller.menu().content else { return nil }
    return ready.lyrics
  }

  /// Whether the menu's timed lyrics box follows the current line now.
  var following: Bool? {
    guard case .timed(_, _, let following) = section else { return nil }
    return following
  }
}

/// Whether `delays` match `expected` to within rounding.
private func near(_ delays: [Double], _ expected: [Double]) -> Bool {
  delays.count == expected.count && zip(delays, expected).allSatisfy { abs($0 - $1) < 1e-9 }
}

/// A `now` frame saying nothing plays.
private let idleFrame = "event: now\ndata: {\"state\":\"idle\"}\n\n"

// MARK: following the track

@MainActor
@Test func aPlayingTrackFetchesItsLyricsAndTheMenuShowsThem() {
  let rig = Rig()
  rig.play()
  #expect(rig.fetcher.requests.map(\.url.lastPathComponent) == ["k-7f3a"])
  // The fetched timed lyrics, not the loading section that stood before them.
  #expect(isTimed(rig.section))
  #expect(rig.changes == 2)  // the frame, then the lyrics
}

@MainActor
@Test func anIdleViewFetchesNothing() {
  let rig = Rig()
  rig.source.send(idleFrame)
  #expect(rig.fetcher.requests.isEmpty)
}

@MainActor
@Test func aTrackChangeDropsTheOldTracksLateAnswer() {
  let rig = Rig()
  rig.source.send(Sample.frame())
  rig.source.send(Sample.frame(key: "k-8b1c"))
  rig.fetcher.answer(.fetched(Sample.timedLyrics), at: 0)
  #expect(rig.section == .loading)
  #expect(rig.fetcher.requests[0].handle.canceled)
}

// MARK: the line timer

@MainActor
@Test func theLineTimerWaitsForTheNextStampAndRedraws() {
  let rig = Rig()
  rig.play()
  #expect(near(rig.clock.onceDelays, [1.0]))
  rig.clock.advance(by: 1.0)
  #expect(rig.changes == 3)
  #expect(near(rig.clock.onceDelays, [1.0, 2.5]))
}

@MainActor
@Test func theLineTimerRunsFasterAtAFasterRate() {
  let rig = Rig()
  rig.play(Sample.frame(rate: 2))
  #expect(near(rig.clock.onceDelays, [0.5]))
}

@MainActor
@Test(arguments: [
  Sample.frame(state: "paused"), Sample.frame(state: "stale"), Sample.frame(rate: 0),
  Sample.frame(position: 200),
])
func noLineTimerWhenTheLineCannotChange(frame: String) {
  let rig = Rig()
  rig.play(frame)
  #expect(rig.clock.onceDelays.isEmpty)
}

@MainActor
@Test func aViewWithoutARateTimesAtRateOne() {
  let rig = Rig()
  let frame =
    "event: now\ndata: {\"state\":\"playing\",\"position_seconds\":102,"
    + "\"track\":{\"title\":\"Glass Harbor\"},\"key\":\"k-7f3a\"}\n\n"
  rig.play(frame)
  #expect(near(rig.clock.onceDelays, [1.0]))
}

@MainActor
@Test func noLineTimerForUntimedLyrics() {
  let rig = Rig()
  rig.play(lyrics: Sample.untimedLyrics)
  #expect(rig.clock.onceDelays.isEmpty)
}

@MainActor
@Test func noLineTimerForAStampPastTheTracksEnd() {
  let rig = Rig()
  rig.play(Sample.frame(duration: 105))
  rig.clock.advance(by: 1.0)
  #expect(near(rig.clock.onceDelays, [1.0]))
}

// MARK: the relay's end signal

/// Once the relay says ended, no lyric line can change the bar, so no line timer runs.
@MainActor
@Test func noLineTimerOnceEnded() {
  let rig = Rig(values: [PreferenceKey.showBarLine: true])
  rig.play(Sample.frame(ended: true))
  #expect(rig.clock.onceDelays.isEmpty)
  #expect(!rig.controller.followingLyrics)
  #expect(rig.controller.menu().barLine?.content == .mark(.end))
}

/// Regression: a long instrumental outro showed the end mark at 3:51 of 4:18. Past the last
/// line no stamp is left, so the bar holds the gap mark with no timer; the relay's ended
/// view, arriving at the true end, redraws it as the end mark.
@MainActor
@Test func theRelaysEndedViewRedrawsTheBarAsTheEnd() {
  let rig = Rig(values: [PreferenceKey.showBarLine: true])
  rig.play(Sample.frame(position: 231, duration: 258))
  #expect(rig.clock.onceDelays.isEmpty)
  rig.clock.advance(by: 25)
  #expect(rig.controller.menu().barLine?.content == .mark(.gap))
  let before = rig.changes
  rig.source.send(Sample.frame(position: 258, duration: 258, ended: true))
  #expect(rig.changes == before + 1)
  #expect(rig.controller.menu().barLine?.content == .mark(.end))
  // A scrub back before the end clears it: the relay's next view says so, and the line timer
  // runs again, to the next line's early start 1.0 second on.
  rig.source.send(Sample.frame(position: 102, duration: 258, ended: false))
  #expect(rig.controller.menu().barLine?.content == .line("salt on the window"))
  #expect(near(rig.clock.onceDelays, [1.0]))
  #expect(rig.controller.followingLyrics)
}

/// From the last line a line timer waits for the outro stamp, the last line plus the median
/// gap: 106 plus 2.5 seconds in the sample. Firing it switches the bar to the gap mark.
@MainActor
@Test func theLastLinesTimerSwitchesTheBarToTheOutroGap() {
  let rig = Rig(values: [PreferenceKey.showBarLine: true])
  rig.play(Sample.frame(position: 106))
  #expect(rig.controller.menu().barLine?.content == .line("the ferry turns"))
  #expect(near(rig.clock.onceDelays, [2.5]))
  let before = rig.changes
  rig.clock.advance(by: 2.5)
  #expect(rig.changes == before + 1)
  #expect(rig.controller.menu().barLine?.content == .mark(.gap))
  #expect(near(rig.clock.onceDelays, [2.5]))
}

/// Untimed lyrics and no lyrics keep the bar icon-only; the menu's one mark row redraws from
/// the gap mark to the end mark when the relay's ended view arrives, and back on a scrub.
@MainActor
@Test(arguments: [Sample.untimedLyrics, Sample.noLyrics])
func theMarkRowOfLyricsWithoutTimingRedrawsWhenEndedFlips(lyrics: Data) {
  let rig = Rig(values: [PreferenceKey.showBarLine: true])
  rig.play(Sample.frame(position: 200), lyrics: lyrics)
  #expect(rig.section.map(mark(of:)) == .gap)
  let before = rig.changes
  rig.source.send(Sample.frame(position: 268, ended: true))
  #expect(rig.changes == before + 1)
  #expect(rig.section.map(mark(of:)) == .end)
  #expect(rig.controller.menu().barLine == nil)
  rig.source.send(Sample.frame(position: 100, ended: false))
  #expect(rig.section.map(mark(of:)) == .gap)
  #expect(rig.clock.onceDelays.isEmpty)
}

/// Whether `section` holds timed lyrics.
private func isTimed(_ section: LyricsSection?) -> Bool {
  if case .timed = section { return true }
  return false
}

/// The mark row of an untimed or no-lyrics `section`, nil for any other.
private func mark(of section: LyricsSection) -> LyricMark? {
  switch section {
  case .timed, .noTrack, .loading: return nil
  case .untimed(_, _, let mark): return mark
  case .none(_, let mark): return mark
  }
}

@MainActor
@Test func noLineTimerWithBothSwitchesOffUntilOneIsOn() {
  let rig = Rig(values: [PreferenceKey.showBarLine: false, PreferenceKey.showMenuLyrics: false])
  rig.play()
  #expect(rig.clock.onceDelays.isEmpty)
  rig.controller.setShowBarLine(true)
  #expect(rig.controller.preferences.showBarLine)
  #expect(
    rig.store.writes == [FakePreferenceStore.Write(key: PreferenceKey.showBarLine, value: true)])
  #expect(near(rig.clock.onceDelays, [1.0]))
  #expect(rig.controller.menu().barLine?.content == .line("salt on the window"))
}

@MainActor
@Test func turningTheMenuLyricsOffHidesTheSection() {
  let rig = Rig()
  rig.play()
  let before = rig.changes
  rig.controller.setShowMenuLyrics(false)
  #expect(rig.changes == before + 1)
  #expect(rig.section == nil)
}

// MARK: the snap back

@MainActor
@Test func aHandScrollHoldsTheBoxThenSnapsBack() {
  let rig = Rig()
  rig.play(Sample.frame(state: "paused"))
  rig.controller.lyricsHandScrolled()
  #expect(rig.following == false)
  let before = rig.changes
  rig.clock.advance(by: 4)
  #expect(rig.changes == before + 1)
  #expect(rig.following == true)
}

@MainActor
@Test func aLaterHandScrollRestartsTheWait() {
  let rig = Rig()
  rig.play(Sample.frame(state: "paused"))
  rig.controller.lyricsHandScrolled()
  rig.clock.advance(by: 2)
  rig.controller.lyricsHandScrolled()
  let before = rig.changes
  rig.clock.advance(by: 2)
  #expect(rig.changes == before)
  #expect(rig.following == false)
  rig.clock.advance(by: 2)
  #expect(rig.changes == before + 1)
  #expect(rig.following == true)
}

@MainActor
@Test func aTrackChangeFollowsAgainAtOnce() {
  let rig = Rig()
  rig.play(Sample.frame(state: "paused"))
  rig.controller.lyricsHandScrolled()
  rig.source.send(Sample.frame(state: "paused", position: 110))
  #expect(rig.following == false)  // the same track: still held
  rig.play(Sample.frame(state: "paused", key: "k-8b1c"))
  #expect(rig.following == true)
}

// MARK: stopping and the unconfigured Monitor

@MainActor
@Test func stoppingCancelsBothTimers() {
  let rig = Rig()
  rig.play()
  rig.controller.lyricsHandScrolled()
  rig.controller.stop()
  let before = rig.changes
  rig.clock.advance(by: 10)
  #expect(rig.changes == before)
}

@MainActor
@Test func stoppingCancelsTheFetchInFlight() {
  let rig = Rig()
  rig.source.send(Sample.frame())
  rig.controller.stop()
  #expect(rig.fetcher.requests[0].handle.canceled)
}

@MainActor
@Test func anUnconfiguredMonitorKeepsItsSwitchesAndRunsNoLineTimer() {
  let rig = Rig(settings: .failed(.missing))
  rig.controller.setShowBarLine(true)
  rig.controller.setShowMenuLyrics(false)
  #expect(
    rig.controller.preferences == MonitorPreferences(showBarLine: true, showMenuLyrics: false))
  rig.controller.lyricsHandScrolled()
  rig.clock.advance(by: 4)
  #expect(rig.changes == 3)
  #expect(rig.controller.menu() == MenuModel.unconfigured(.missing))
  rig.controller.stop()
}

// MARK: timely line changes

/// Regression: the menu-bar line ran seconds late while the menu was closed, since macOS
/// naps an app with no window. The controller says when it is
/// following a song's lines, so the live layer can keep the timers prompt only then.
@MainActor
@Test func itFollowsTheLyricsOnlyWhileALineTimerIsSet() {
  let rig = Rig()
  #expect(!rig.controller.followingLyrics)
  rig.play()
  #expect(rig.controller.followingLyrics)
  rig.source.send(Sample.frame(state: "paused"))
  #expect(!rig.controller.followingLyrics)
  rig.source.send(Sample.frame())
  #expect(rig.controller.followingLyrics)
  rig.controller.stop()
  #expect(!rig.controller.followingLyrics)
}

@MainActor
@Test func aLineTimerReportsHowLateItFired() {
  let rig = Rig()
  var lateness: [Double] = []
  rig.controller.onLineTimerLate = { lateness.append($0) }
  rig.play()
  rig.clock.fireLateBy = 0.25
  rig.clock.advance(by: 2)
  #expect(near(lateness, [0.25]))
}
