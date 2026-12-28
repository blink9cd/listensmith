import Foundation
import Testing

@testable import MonitorCore

private func makeArrived(
  state: PlayState = .playing, ended: Bool = false, positionSeconds: Double = 5,
  withTrack: Bool = true
) -> ArrivedView {
  let track: RelayTrack? =
    withTrack
    ? RelayTrack(
      artist: "Marigold Static", title: "Harbor Bells", album: "Low Tide",
      durationSeconds: 180, favorited: false)
    : nil
  let view = RelayView(
    state: state, positionSeconds: positionSeconds, rate: 1, track: track,
    key: withTrack ? "k1" : nil, ended: ended)
  return ArrivedView(view: view, arrivedAt: 100)
}

@Test func hiddenWhenDisabledPausedEndedUntimedOrNoTrack() {
  let lines = [
    TimedLine(milliseconds: 1000, text: "First"),
    TimedLine(milliseconds: 5000, text: "Second"),
  ]
  let timed: LyricsState = .loaded(.timed(lines))
  #expect(
    FloatingStrip.model(lyrics: timed, latest: makeArrived(), now: 100, enabled: false) == nil)
  #expect(FloatingStrip.model(lyrics: timed, latest: nil, now: 100, enabled: true) == nil)
  #expect(
    FloatingStrip.model(lyrics: timed, latest: makeArrived(state: .paused), now: 100, enabled: true)
      == nil)
  #expect(
    FloatingStrip.model(lyrics: timed, latest: makeArrived(ended: true), now: 100, enabled: true)
      == nil)
  #expect(
    FloatingStrip.model(
      lyrics: timed, latest: makeArrived(withTrack: false), now: 100, enabled: true) == nil)
  #expect(
    FloatingStrip.model(
      lyrics: .loaded(.untimed("Plain")), latest: makeArrived(), now: 100, enabled: true)
      == nil)
  #expect(
    FloatingStrip.model(lyrics: .loaded(.timed([])), latest: makeArrived(), now: 100, enabled: true)
      == nil)
}

@Test func producesCurrentNextAndWordProgress() {
  let words = [
    TimedWord(milliseconds: 2000, endMilliseconds: 3000, text: "Hold"),
    TimedWord(milliseconds: 3000, endMilliseconds: nil, text: "on"),
    TimedWord(milliseconds: 3500, endMilliseconds: 3500, text: "now"),
  ]
  let lines = [
    TimedLine(milliseconds: 2000, text: "Hold on now", words: words),
    TimedLine(milliseconds: 6000, text: "Next line"),
  ]
  let model = FloatingStrip.model(
    lyrics: .loaded(.timed(lines)), latest: makeArrived(positionSeconds: 3.25), now: 100,
    enabled: true)
  #expect(model != nil)
  #expect(model?.trackTitle == "Harbor Bells")
  #expect(model?.artistName == "Marigold Static")
  #expect(model?.current == .line("Hold on now"))
  #expect(model?.next == .line("Next line"))
  #expect(model?.words.count == 3)
  #expect(model?.words[0].fill == 1)
  #expect(model?.words[0].isCurrent == false)
  #expect(model?.words[1].fill == 0.5)
  #expect(model?.words[1].isCurrent == true)
  #expect(model?.words[2].fill == 0)
  #expect(model?.words[2].isCurrent == false)

  // At the final outro gap stamp, next is nil and lineProgress uses outroGapFallbackMs.
  let atOutro = FloatingStrip.model(
    lyrics: .loaded(.timed(lines)), latest: makeArrived(positionSeconds: 12), now: 100,
    enabled: true)
  #expect(atOutro?.current == .mark(.gap))
  #expect(atOutro?.next == nil)
  #expect(atOutro?.words.isEmpty == true)

  // Equal consecutive stamps exercise the zero-span guard; zero-span word at/past start fills 1.
  let zeroSpan = [
    TimedLine(
      milliseconds: 2000, text: "Instant",
      words: [TimedWord(milliseconds: 1600, endMilliseconds: 1600, text: "Instant")]),
    TimedLine(milliseconds: 2000, text: "Same"),
  ]
  let instant = FloatingStrip.model(
    lyrics: .loaded(.timed(zeroSpan)), latest: makeArrived(positionSeconds: 1.7), now: 100,
    enabled: true)
  // Track with nil title and artist coalesces cleanly to empty strings.
  let untitledView = RelayView(
    state: .playing, positionSeconds: 1.7, rate: 1, track: RelayTrack(), key: "k2", ended: false)
  let untitled = FloatingStrip.model(
    lyrics: .loaded(.timed(zeroSpan)), latest: ArrivedView(view: untitledView, arrivedAt: 100),
    now: 100, enabled: true)
  #expect(untitled?.trackTitle == "")
  #expect(untitled?.artistName == "")
  #expect(instant?.lineProgress == 1)
  #expect(instant?.words.first?.fill == 1)
}

@Test func decodesTimedWordsFromRelayPayload() {
  let payload = """
    {"kind":"timed","lines":[{"ms":1000,"text":"Hi there",\
    "words":[{"ms":1000,"end":1400,"text":"Hi"},{"ms":1400,"text":"there"}]}]}
    """
  let json = Data(payload.utf8)
  guard case .timed(let lines)? = LyricsDoc.decode(json) else {
    Issue.record("expected timed lyrics")
    return
  }
  #expect(lines.count == 1)
  #expect(lines[0].words?.count == 2)
  #expect(lines[0].words?[0] == TimedWord(milliseconds: 1000, endMilliseconds: 1400, text: "Hi"))
  #expect(lines[0].words?[1] == TimedWord(milliseconds: 1400, endMilliseconds: nil, text: "there"))
}

@Test func defaultOriginAndSnapToCenterGeometry() {
  let bounds = StripBounds(minX: 0, minY: 0, width: 1440, height: 900)
  let size = StripSize(width: 600, height: 96)
  let origin = FloatingStrip.defaultOrigin(size: size, in: bounds)
  #expect(origin == StripOrigin(originX: 420, originY: 72))

  // Within snap threshold (420 +/- 24) snaps to exact center 420.
  let snapped = FloatingStrip.snapOrigin(
    StripOrigin(originX: 435, originY: 120), size: size, in: bounds)
  #expect(snapped == StripOrigin(originX: 420, originY: 120))

  // Far from center stays where placed, clamped to screen edges.
  let clamped = FloatingStrip.snapOrigin(
    StripOrigin(originX: -50, originY: 950), size: size, in: bounds)
  #expect(clamped == StripOrigin(originX: 0, originY: 804))
}

@MainActor
@Test func controllerExposesFloatingStripAndSchedulesLineTimer() {
  let unconfigured = MonitorController(
    settings: .failed(.missing), runner: FakeRunner(),
    source: FakeEventSource(), clock: FakeClock(), fetcher: FakeFetcher(),
    poster: FakePoster(), tokens: FakeTokenReader(),
    preferences: FakePreferenceStore(), acknowledgmentStore: FakeAcknowledgmentStore(),
    hostName: Sample.hostName)
  #expect(unconfigured.floatingStrip() == nil)
  #expect(unconfigured.currentLineWords().isEmpty)

  let source = FakeEventSource()
  let fetcher = FakeFetcher()
  let clock = FakeClock()
  let prefs = FakePreferenceStore(values: [
    PreferenceKey.showBarLine: false,
    PreferenceKey.showMenuLyrics: false,
    PreferenceKey.showFloatingStrip: false,
  ])
  let controller = MonitorController(
    settings: .loaded(Sample.settings), runner: FakeRunner(), source: source, clock: clock,
    fetcher: fetcher, poster: FakePoster(), tokens: FakeTokenReader(),
    preferences: prefs, acknowledgmentStore: FakeAcknowledgmentStore(), hostName: Sample.hostName)
  controller.start()
  #expect(controller.currentLineWords().isEmpty)
  source.send(Sample.frame())
  fetcher.answer(.fetched(Sample.timedLyrics))
  #expect(controller.floatingStrip() == nil)
  #expect(controller.currentLineWords().isEmpty)
  #expect(!controller.followingLyrics)

  controller.setShowFloatingStrip(true)
  #expect(controller.floatingStrip() != nil)
  #expect(controller.followingLyrics)
}
