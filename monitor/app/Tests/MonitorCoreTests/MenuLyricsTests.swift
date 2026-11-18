import Foundation
import Testing

@testable import MonitorCore

/// Both lyrics switches on.
private let bothOn = MonitorPreferences(showBarLine: true, showMenuLyrics: true)

/// The sample track's view in `state` at `position`, at rate 1.
private func view(_ state: PlayState, at position: Double = 102) -> RelayView {
  RelayView(
    state: state, positionSeconds: position, rate: 1,
    track: RelayTrack(title: "Glass Harbor", durationSeconds: 268), key: "k-7f3a")
}

/// The whole model for `view` arrived at 0, read at 0, with `lyrics` under `preferences`.
private func model(
  _ view: RelayView?, lyrics: LyricsState, preferences: MonitorPreferences = bothOn,
  following: Bool = true
) -> MenuModel {
  let latest = view.map { ArrivedView(view: $0, arrivedAt: 0) }
  return MenuModel.build(
    settings: Sample.settings, board: HealthBoard(),
    feed: FeedState(status: .connected, latest: latest), now: 0, hostName: Sample.hostName
  ).addingLyrics(lyrics, preferences: preferences, following: following, latest: latest, now: 0)
}

/// The lyrics section of the ready model for `view` with `lyrics` under `preferences`.
private func section(
  _ view: RelayView?, lyrics: LyricsState, preferences: MonitorPreferences = bothOn,
  following: Bool = true
) -> LyricsSection? {
  guard
    case .ready(let ready) = model(
      view, lyrics: lyrics, preferences: preferences, following: following
    ).content
  else { return nil }
  return ready.lyrics
}

/// The sample's timed lyrics, loaded.
private let timed = LyricsState.loaded(.timed(Sample.timedLines))

// MARK: the bar line

@Test func theBarLineIsOffByDefault() {
  #expect(model(view(.playing), lyrics: timed, preferences: .defaults).barLine == nil)
}

@Test func theBarLineShowsTheCurrentLineWhilePlaying() {
  #expect(
    model(view(.playing), lyrics: timed).barLine
      == BarLine(state: .playing, content: .line("salt on the window")))
  #expect(model(view(.playing, at: 104), lyrics: timed).barLine?.content == .line("lanterns low"))
  #expect(model(view(.playing, at: 50), lyrics: timed).barLine?.content == .mark(.start))
  #expect(model(view(.playing, at: 200), lyrics: timed).barLine?.content == .mark(.end))
}

/// A track held still (paused, or a stale view) shows the pause symbol and dims.
@Test(arguments: [PlayState.paused, .stale])
func theBarLinePausesWhileHeldStill(state: PlayState) {
  let line = model(view(state), lyrics: timed).barLine
  #expect(line == BarLine(state: .paused, content: .line("salt on the window")))
  #expect(line?.dimmed == true)
}

@Test func onlyAPausedBarLineDims() {
  #expect(!BarLine(state: .playing, content: .mark(.gap)).dimmed)
  #expect(BarLine(state: .paused, content: .mark(.gap)).dimmed)
}

@Test func theBarLineIsAbsentWithoutTimedLyrics() {
  #expect(model(view(.playing), lyrics: .loaded(.untimed("words"))).barLine == nil)
  #expect(model(view(.playing), lyrics: .loaded(.none)).barLine == nil)
  #expect(model(view(.playing), lyrics: .unknown).barLine == nil)
}

@Test func theBarLineIsAbsentWithoutATrack() {
  #expect(model(RelayView(state: .idle), lyrics: timed).barLine == nil)
  #expect(model(RelayView(state: .playing, key: "k-7f3a"), lyrics: timed).barLine == nil)
  #expect(model(nil, lyrics: timed).barLine == nil)
  #expect(MenuModel.unconfigured(.missing).barLine == nil)
}

// MARK: the lyrics section

/// The sample's first line starts late, so the box opens on the start mark (the intro).
@Test func timedLyricsListEveryStampAndMarkTheCurrentOne() {
  let all = [.mark(.start)] + Sample.timedLines.map { LyricContent.line($0.text) } + [.mark(.end)]
  #expect(section(view(.playing), lyrics: timed) == .timed(lines: all, current: 1, following: true))
  #expect(
    section(view(.paused, at: 104), lyrics: timed, following: false)
      == .timed(lines: all, current: 2, following: false))
}

@Test func beforeTheFirstLineTheStartMarkIsCurrent() {
  #expect(
    section(view(.playing, at: 50), lyrics: timed)
      == .timed(
        lines: [.mark(.start)] + Sample.timedLines.map { .line($0.text) } + [.mark(.end)],
        current: 0, following: true))
}

/// Timed lyrics with no lines hold only the end mark, and nothing is current before it.
@Test func noLinesHaveNoCurrentRowBeforeTheEnd() {
  #expect(
    section(view(.playing, at: 1), lyrics: .loaded(.timed([])))
      == .timed(lines: [.mark(.end)], current: nil, following: true))
}

/// Regression: a wordless line mid-song showed as a blank row in the box. It shows the gap
/// mark, so no row is ever empty; a worded line is unchanged.
@Test func aWordlessLineShowsTheGapMarkInTheBox() {
  let given: [TimedLine] = [
    TimedLine(milliseconds: 101000, text: "salt on the window"),
    TimedLine(milliseconds: 102000, text: "  "),
    TimedLine(milliseconds: 103000, text: ""),
    TimedLine(milliseconds: 104000, text: "  lanterns low  "),
  ]
  #expect(
    section(view(.playing), lyrics: .loaded(.timed(given)))
      == .timed(
        lines: [
          .mark(.start), .line("salt on the window"), .mark(.gap), .mark(.gap),
          .line("  lanterns low  "), .mark(.end),
        ],
        current: 2, following: true))
}

@Test func untimedLyricsShowANoteOverTheText() {
  #expect(
    section(view(.playing), lyrics: .loaded(.untimed("salt on the window")))
      == .untimed(note: MenuText.untimedNote, text: "salt on the window"))
}

@Test func noLyricsShowsANote() {
  #expect(section(view(.playing), lyrics: .loaded(.none)) == .none(note: MenuText.noLyricsNote))
}

@Test func theSectionIsAbsentWhileUnknownSwitchedOffOrWithoutATrack() {
  #expect(section(view(.playing), lyrics: .unknown) == nil)
  let barOnly = MonitorPreferences(showBarLine: true, showMenuLyrics: false)
  #expect(section(view(.playing), lyrics: timed, preferences: barOnly) == nil)
  #expect(section(RelayView(state: .idle), lyrics: timed) == nil)
  #expect(section(nil, lyrics: timed) == nil)
}

@Test func theNotesReadAsDecided() {
  #expect(MenuText.untimedNote == "Lyrics not synced · scroll to read")
  #expect(MenuText.noLyricsNote == "No lyrics found")
}

@Test func thePreferencesItemReadsAsPlaced() {
  #expect(MenuText.preferencesItem == "Settings…")
}

@Test func aShortcutShowsTheCommandMarkAndAnUppercasedKey() {
  #expect(MenuText.shortcutLabel("q") == "⌘Q")
  #expect(MenuText.shortcutLabel(",") == "⌘,")
}

// MARK: regression

@Test func theUnconfiguredMenuTakesNoLyrics() {
  let plain = MenuModel.unconfigured(.missing)
  let latest = ArrivedView(view: view(.playing), arrivedAt: 0)
  #expect(
    plain.addingLyrics(timed, preferences: bothOn, following: true, latest: latest, now: 0)
      == plain)
}

@Test func aBuiltMenuHasNoLyricsUntilTheyAreLaidOn() {
  let built = MenuModel.build(
    settings: Sample.settings, board: HealthBoard(),
    feed: FeedState(
      status: .connected, latest: ArrivedView(view: view(.playing), arrivedAt: 0)),
    now: 0, hostName: Sample.hostName)
  #expect(built.barLine == nil)
  guard case .ready(let ready) = built.content else {
    Issue.record("a configured menu should be ready")
    return
  }
  #expect(ready.lyrics == nil)
}

@Test func lyricsLeaveTheRestOfTheMenuUnchanged() {
  let plain = model(view(.playing), lyrics: .unknown, preferences: .defaults)
  let full = model(view(.playing), lyrics: timed, preferences: bothOn, following: false)
  #expect(full.attention == plain.attention)
  #expect(full.playing == plain.playing)
  guard case .ready(let fullReady) = full.content, case .ready(let plainReady) = plain.content
  else {
    Issue.record("a configured menu should be ready")
    return
  }
  #expect(fullReady.nowPlaying == plainReady.nowPlaying)
  #expect(fullReady.health == plainReady.health)
  #expect(fullReady.pageURL == plainReady.pageURL)
  #expect(fullReady.tabletAddress == plainReady.tabletAddress)
}
