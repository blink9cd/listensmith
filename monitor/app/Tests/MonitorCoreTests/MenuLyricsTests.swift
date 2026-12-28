import Foundation
import Testing

import enum MenubarKitCore.SectionFill

@testable import MonitorCore

/// Both lyrics switches on.
private let bothOn = MonitorPreferences(showBarLine: true, showMenuLyrics: true)

/// The sample track's view in `state` at `position`, at rate 1, `ended` as the relay says.
private func view(_ state: PlayState, at position: Double = 102, ended: Bool = false)
  -> RelayView
{
  RelayView(
    state: state, positionSeconds: position, rate: 1,
    track: RelayTrack(title: "Glass Harbor", durationSeconds: 268), key: "k-7f3a", ended: ended)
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
  #expect(model(view(.playing, at: 200), lyrics: timed).barLine?.content == .mark(.gap))
  #expect(
    model(view(.paused, at: 268, ended: true), lyrics: timed).barLine
      == BarLine(state: .paused, content: .mark(.end)))
}

/// The relay is authoritative: an ended view shows the end mark even mid-song.
@Test func anEndedViewShowsTheEndMarkWhateverThePosition() {
  #expect(model(view(.playing, ended: true), lyrics: timed).barLine?.content == .mark(.end))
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

/// Untimed lyrics and no lyrics add no slot to the bar, ended or not: the glyph shows alone,
/// and their mark row is in the menu only.
@Test(arguments: [false, true])
func theBarLineIsAbsentWithoutTimedLyrics(ended: Bool) {
  #expect(model(view(.playing, ended: ended), lyrics: .loaded(.untimed("words"))).barLine == nil)
  #expect(model(view(.playing, ended: ended), lyrics: .loaded(.none)).barLine == nil)
  #expect(model(view(.playing, ended: ended), lyrics: .unknown).barLine == nil)
}

@Test func theBarLineIsAbsentWithoutATrack() {
  #expect(model(RelayView(state: .idle), lyrics: timed).barLine == nil)
  #expect(model(RelayView(state: .playing, key: "k-7f3a"), lyrics: timed).barLine == nil)
  #expect(model(nil, lyrics: timed).barLine == nil)
  #expect(MenuModel.unconfigured(.missing).barLine == nil)
}

// MARK: the lyrics section

/// The sample's rows: the intro, its lines, the outro's gap, and the end.
private let allRows =
  [.mark(.start)] + Sample.timedLines.map { LyricContent.line($0.text) }
  + [.mark(.gap), .mark(.end)]

/// The sample's first line starts late, so the box opens on the start mark (the intro).
@Test func timedLyricsListEveryStampAndMarkTheCurrentOne() {
  #expect(
    section(view(.playing), lyrics: timed) == .timed(lines: allRows, current: 1, following: true))
  #expect(
    section(view(.paused, at: 104), lyrics: timed, following: false)
      == .timed(lines: allRows, current: 2, following: false))
}

@Test func beforeTheFirstLineTheStartMarkIsCurrent() {
  #expect(
    section(view(.playing, at: 50), lyrics: timed)
      == .timed(lines: allRows, current: 0, following: true))
}

/// Past the last line the outro's gap row is current; the end row only once ended, at any
/// position.
@Test func theEndRowIsCurrentOnlyOnceEnded() {
  #expect(
    section(view(.playing, at: 200), lyrics: timed)
      == .timed(lines: allRows, current: 4, following: true))
  #expect(
    section(view(.playing, ended: true), lyrics: timed)
      == .timed(lines: allRows, current: 5, following: true))
}

/// Timed lyrics with no lines hold only the end mark, current only once ended.
@Test func noLinesHaveNoCurrentRowBeforeTheEnd() {
  #expect(
    section(view(.playing, at: 1), lyrics: .loaded(.timed([])))
      == .timed(lines: [.mark(.end)], current: nil, following: true))
  #expect(
    section(view(.playing, at: 1, ended: true), lyrics: .loaded(.timed([])))
      == .timed(lines: [.mark(.end)], current: 0, following: true))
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
          .line("  lanterns low  "), .mark(.gap), .mark(.end),
        ],
        current: 2, following: true))
}

/// Untimed lyrics show their note over the text, then one mark row: the gap mark until the
/// relay says ended, the end mark after, whatever the position.
@Test(arguments: [(false, LyricMark.gap), (true, .end)])
func untimedLyricsShowANoteOverTheTextThenAMark(ended: Bool, mark: LyricMark) {
  for position in [0.0, 102, 268] {
    #expect(
      section(
        view(.playing, at: position, ended: ended), lyrics: .loaded(.untimed("salt on the window"))
      ) == .untimed(note: MenuText.untimedNote, text: "salt on the window", mark: mark))
  }
}

/// No lyrics show the note, then one mark row: the gap mark until ended, the end mark after.
@Test(arguments: [(false, LyricMark.gap), (true, .end)])
func noLyricsShowsANoteThenAMark(ended: Bool, mark: LyricMark) {
  for position in [0.0, 102, 268] {
    #expect(
      section(view(.playing, at: position, ended: ended), lyrics: .loaded(.none))
        == .none(note: MenuText.noLyricsNote, mark: mark))
  }
}

@Test func theSectionIsAbsentOnlyWhenSwitchedOff() {
  let barOnly = MonitorPreferences(showBarLine: true, showMenuLyrics: false)
  #expect(section(view(.playing), lyrics: timed, preferences: barOnly) == nil)
  #expect(section(nil, lyrics: timed, preferences: barOnly) == nil)
}

/// The LYRICS header stays put with nothing playing, over the SONG section's own line, so the
/// two empty sections say the same thing.
@Test func withoutATrackTheSectionSaysSo() {
  #expect(
    section(RelayView(state: .idle), lyrics: timed) == .noTrack(note: MenuText.nothingPlaying))
  #expect(section(nil, lyrics: timed) == .noTrack(note: MenuText.nothingPlaying))
  #expect(
    section(RelayView(state: .playing, key: "k-7f3a"), lyrics: .unknown)
      == .noTrack(note: MenuText.nothingPlaying))
}

/// While a track's lyrics load the header stays, so it does not blink out between tracks.
@Test func whileTheLyricsAreUnknownTheSectionIsLoading() {
  #expect(section(view(.playing), lyrics: .unknown) == .loading)
}

/// LYRICS answers E3 (the owner, 2026-12-01): with no track its `Nothing playing` line is the
/// section's empty message, drawn by the kit under the heading as before. Loading keeps the
/// heading alone, as the test above pins, so it is not the empty state.
@Test func withoutATrackTheLyricsSectionIsEmptyWithItsLine() {
  let empty = LyricsSection.noTrack(note: MenuText.nothingPlaying)
  #expect(empty.isEmpty)
  #expect(
    SectionFill.decide(isEmpty: empty.isEmpty, whenEmpty: empty.whenEmpty)
      == .message("Nothing playing"))
  let filled: [LyricsSection] = [
    .loading, .none(note: MenuText.noLyricsNote, mark: .gap),
    .untimed(note: MenuText.untimedNote, text: "salt", mark: .gap),
    .timed(lines: [], current: nil, following: true),
  ]
  for section in filled {
    #expect(!section.isEmpty)
    #expect(
      SectionFill.decide(isEmpty: section.isEmpty, whenEmpty: section.whenEmpty) == .content)
  }
}

@Test func theNotesReadAsDecided() {
  #expect(MenuText.untimedNote == "Lyrics not synced · scroll to read")
  #expect(MenuText.noLyricsNote == "No lyrics found")
  #expect(MenuText.nothingPlaying == "Nothing playing")
}

/// Settings opens in place now, as the other trays' does, so its title drops the ellipsis a
/// window-opening item carries.
@Test func thePreferencesItemReadsAsPlaced() {
  #expect(MenuText.preferencesItem == "Settings")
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
  #expect(ready.lyricsTiming == nil)
}

// MARK: the Lyrics timing row

/// The Lyrics timing row of the ready model for `view` with `lyrics` and `offsetMs`.
private func timingRow(_ view: RelayView?, lyrics: LyricsState, offsetMs: Int) -> LyricsTimingRow? {
  let latest = view.map { ArrivedView(view: $0, arrivedAt: 0) }
  let built = MenuModel.build(
    settings: Sample.settings, board: HealthBoard(),
    feed: FeedState(status: .connected, latest: latest), now: 0, hostName: Sample.hostName
  ).addingLyrics(
    lyrics, preferences: .defaults, following: true, latest: latest, now: 0, offsetMs: offsetMs)
  guard case .ready(let ready) = built.content else { return nil }
  return ready.lyricsTiming
}

@Test func timedLyricsForTheShownTrackCarryTheRowAndItsNudge() {
  #expect(
    timingRow(view(.paused), lyrics: timed, offsetMs: -500)
      == LyricsTimingRow(offsetText: "-0.50 s"))
}

@Test func hidingTimingControlsOmitsTheRowEvenWithTimedLyrics() {
  let hidden = MonitorPreferences(
    showBarLine: true, showMenuLyrics: true, showLyricsTiming: false, globalHotkeys: true)
  let latest = ArrivedView(view: view(.playing), arrivedAt: 0)
  let built = MenuModel.build(
    settings: Sample.settings, board: HealthBoard(),
    feed: FeedState(status: .connected, latest: latest), now: 0, hostName: Sample.hostName
  ).addingLyrics(timed, preferences: hidden, following: true, latest: latest, now: 0, offsetMs: 250)
  guard case .ready(let ready) = built.content else {
    Issue.record("a configured menu should be ready")
    return
  }
  #expect(ready.lyricsTiming == nil)
  #expect(ready.lyrics != nil)
}

@Test func noShownTrackOrNoTimingCarriesNoRow() {
  #expect(timingRow(nil, lyrics: timed, offsetMs: 0) == nil)
  #expect(timingRow(RelayView(state: .idle), lyrics: timed, offsetMs: 0) == nil)
  #expect(timingRow(view(.playing), lyrics: .loaded(.untimed("words")), offsetMs: 0) == nil)
  #expect(timingRow(view(.playing), lyrics: .unknown, offsetMs: 0) == nil)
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

@Test func neverSearchRowOffersOnlyForAutoFetchedCachedLyrics() {
  let localView = RelayView(
    state: .playing, positionSeconds: 102, rate: 1,
    track: RelayTrack(title: "Glass Harbor", durationSeconds: 268), key: "k-7f3a",
    lyricsCached: false)
  let cachedView = RelayView(
    state: .playing, positionSeconds: 102, rate: 1,
    track: RelayTrack(title: "Glass Harbor", durationSeconds: 268), key: "k-7f3a",
    lyricsCached: true)

  func offers(_ view: RelayView?, lyrics: LyricsState, prefs: MonitorPreferences = bothOn) -> Bool {
    guard case .ready(let ready) = model(view, lyrics: lyrics, preferences: prefs).content else {
      return false
    }
    return ready.offersNeverSearch
  }

  // Local .lrc / embedded lyrics never show the never-search button.
  #expect(!offers(localView, lyrics: timed))
  #expect(!offers(localView, lyrics: .loaded(.untimed("words"))))

  // Auto-fetched cached timed or untimed lyrics offer the never-search button.
  #expect(offers(cachedView, lyrics: timed))
  #expect(offers(cachedView, lyrics: .loaded(.untimed("words"))))

  // Loading, missing, idle, or hidden menu lyrics never offer the button.
  #expect(!offers(cachedView, lyrics: .loaded(.none)))
  #expect(!offers(cachedView, lyrics: .unknown))
  #expect(!offers(RelayView(state: .idle, lyricsCached: true), lyrics: timed))
  let menuOff = MonitorPreferences(showBarLine: true, showMenuLyrics: false)
  #expect(!offers(cachedView, lyrics: timed, prefs: menuOff))
}
