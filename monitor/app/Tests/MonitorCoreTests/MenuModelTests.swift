import Foundation
import Testing

import struct MenubarKitCore.Acknowledgments
import enum MenubarKitCore.CommandOutcome
import enum MenubarKitCore.SectionFill

@testable import MonitorCore

/// The ready menu for `latest` under `status`, at `now`, over a fresh board.
private func readyMenu(
  latest: ArrivedView?, status: FeedStatus = .connected, now: Double = 0,
  board: HealthBoard = HealthBoard()
) -> ReadyMenu? {
  let model = MenuModel.build(
    settings: Sample.settings, board: board, feed: FeedState(status: status, latest: latest),
    now: now,
    hostName: Sample.hostName)
  guard case .ready(let ready) = model.content else { return nil }
  return ready
}

/// The track line of the ready menu for `view` arrived at 0, read at `now`.
private func trackLine(_ view: RelayView, now: Double = 0) -> TrackLine? {
  guard
    case .track(let line) = readyMenu(latest: ArrivedView(view: view, arrivedAt: 0), now: now)?
      .nowPlaying
  else { return nil }
  return line
}

/// The sample track, playing at `position`.
private func playing(at position: Double, art: Bool? = true) -> RelayView {
  RelayView(
    state: .playing, positionSeconds: position, rate: 1,
    track: RelayTrack(
      artist: "Mara Vell", title: "Glass Harbor", album: "Low Tide Letters",
      durationSeconds: 268, year: 2019, favorited: true),
    key: "k-7f3a", art: art)
}

@Test func anIdleViewShowsNothingPlaying() {
  let menu = readyMenu(latest: ArrivedView(view: RelayView(state: .idle), arrivedAt: 0))
  #expect(menu?.nowPlaying == .message("Nothing playing"))
}

@Test func aViewWithoutATrackShowsNothingPlaying() {
  let menu = readyMenu(latest: ArrivedView(view: RelayView(state: .playing), arrivedAt: 0))
  #expect(menu?.nowPlaying == .message(MenuText.nothingPlaying))
}

@Test func noViewYetSaysWhatTheStreamIsDoing() {
  #expect(readyMenu(latest: nil, status: .connecting)?.nowPlaying == .message(MenuText.connecting))
  #expect(
    readyMenu(latest: nil, status: .unreachable)?.nowPlaying == .message(MenuText.unreachable))
  #expect(readyMenu(latest: nil, status: .connected)?.nowPlaying == .message(MenuText.connecting))
}

/// SONG answers E3 (the owner, 2026-12-01): a line in place of the track is the section's
/// empty message, which the kit draws under the heading as before.
@Test(arguments: [
  (FeedStatus.connected, RelayView(state: .idle) as RelayView?, "Nothing playing"),
  (.unreachable, nil, "The relay is not answering"),
])
func withoutATrackTheSongSectionIsEmptyWithItsLine(
  status: FeedStatus, view: RelayView?, text: String
) throws {
  let latest = view.map { ArrivedView(view: $0, arrivedAt: 0) }
  let line = try #require(readyMenu(latest: latest, status: status)?.nowPlaying)
  #expect(line.isEmpty)
  #expect(SectionFill.decide(isEmpty: line.isEmpty, whenEmpty: line.whenEmpty) == .message(text))
}

@Test func aTrackFillsTheSongSection() throws {
  let line = try #require(
    readyMenu(latest: ArrivedView(view: playing(at: 102), arrivedAt: 0))?.nowPlaying)
  #expect(!line.isEmpty)
  #expect(SectionFill.decide(isEmpty: line.isEmpty, whenEmpty: line.whenEmpty) == .content)
}

@Test func healthIsLeftOutWhenEmpty() {
  // Never empty today: the relay, the store and liner notes always have a row.
  #expect(ReadyMenu.healthWhenEmpty == .hide)
}

@Test func aPlayingTrackShowsItsLines() throws {
  let line = try #require(trackLine(playing(at: 102)))
  #expect(line.title == "Glass Harbor")
  #expect(line.artist == "Mara Vell")
  #expect(line.albumLine == "Low Tide Letters · 2019")
  #expect(line.favorited)
  #expect(!line.paused)
  #expect(line.elapsedText == "1:42")
  #expect(line.durationText == "4:28")
  #expect(abs((line.progress ?? 0) - 102.0 / 268.0) < 1e-9)
}

@Test func elapsedCountsOnFromTheViewsArrival() throws {
  let line = try #require(trackLine(playing(at: 102), now: 18))
  #expect(line.elapsedText == "2:00")
}

@Test func theCoverURLIsTheRelaysArtForTheKey() throws {
  let line = try #require(trackLine(playing(at: 0)))
  #expect(line.coverURL?.absoluteString == "http://127.0.0.1:47832/art/k-7f3a")
  #expect(trackLine(playing(at: 0, art: false))?.coverURL == nil)
  #expect(trackLine(playing(at: 0, art: nil))?.coverURL == nil)
}

@Test func missingFieldsFallBackToPlaceholders() throws {
  let view = RelayView(state: .paused, positionSeconds: 3725, track: RelayTrack(), art: true)
  let line = try #require(trackLine(view))
  #expect(line.title == MenuText.unknownTitle)
  #expect(line.artist == "")
  #expect(line.albumLine == "")
  #expect(!line.favorited)
  #expect(line.paused)
  #expect(line.elapsedText == "1:02:05")
  #expect(line.durationText == nil)
  #expect(line.progress == nil)
  #expect(line.coverURL == nil)
}

@Test func anAlbumOrAYearAloneStandsAlone() throws {
  let albumOnly = RelayView(state: .playing, track: RelayTrack(title: "t", album: "A"))
  #expect(trackLine(albumOnly)?.albumLine == "A")
  let yearOnly = RelayView(state: .playing, track: RelayTrack(title: "t", year: 2001))
  #expect(trackLine(yearOnly)?.albumLine == "2001")
}

@Test func aZeroDurationHasNoProgress() throws {
  let view = RelayView(state: .playing, track: RelayTrack(title: "t", durationSeconds: 0))
  let line = try #require(trackLine(view))
  #expect(line.durationText == "0:00")
  #expect(line.progress == nil)
}

@Test func theAddressToCopyIsTheRelayURLOnTheMacsName() throws {
  let menu = try #require(readyMenu(latest: nil))
  #expect(menu.tabletAddress == "http://sample-mac.local:47832/")
  #expect(menu.pageURL == Sample.settings.relayURL)
}

/// A board whose `tool` row answered healthy with `rows`.
private func board(_ tool: Tool, rows: String) -> HealthBoard {
  var board = HealthBoard()
  let output = Sample.status(tool.rawValue, exit: 0, rows: rows)
  board.record(
    HealthJudge.answer(for: tool, outcome: .exited(code: 0, output: output, errorTail: ""))!)
  return board
}

/// Invented relay rows: its port, then its two page addresses, the tablet's first.
private let relayRows = """
  [["port", "47900"], ["page", "http://relay-sample.local:47900/"],
   ["page", "http://127.0.0.1:47900/"]]
  """

@Test func theAddressToCopyIsTheRelaysFirstPageRow() throws {
  let menu = try #require(readyMenu(latest: nil, board: board(.relay, rows: relayRows)))
  #expect(menu.tabletAddress == "http://relay-sample.local:47900/")
}

@Test func theAddressToCopyIsTheRelaysFirstPageRowOffLoopback() throws {
  let rows = """
    [["page", "http://127.0.0.1:47900/"], ["page", "http://relay-sample.local:47900/"]]
    """
  let menu = try #require(readyMenu(latest: nil, board: board(.relay, rows: rows)))
  #expect(menu.tabletAddress == "http://relay-sample.local:47900/")
}

@Test func aRelayBoundToLoopbackOffersNoTabletAddress() throws {
  let rows = "[[\"bind\", \"127.0.0.1\"], [\"page\", \"http://127.0.0.1:47900/\"]]"
  let menu = try #require(readyMenu(latest: nil, board: board(.relay, rows: rows)))
  #expect(menu.tabletAddress == nil)
}

@Test func aRelayAnswerWithNoPageRowFallsBackToTheSettings() throws {
  let rows = "[[\"port\", \"47900\"]]"
  let menu = try #require(readyMenu(latest: nil, board: board(.relay, rows: rows)))
  #expect(menu.tabletAddress == "http://sample-mac.local:47832/")
}

@Test func aPageRowFromAnotherToolIsNotTheRelays() throws {
  let menu = try #require(readyMenu(latest: nil, board: board(.store, rows: relayRows)))
  #expect(menu.tabletAddress == "http://sample-mac.local:47832/")
}

@Test func theHealthRowsAndTheDotComeFromTheBoard() {
  var board = HealthBoard()
  let output = Sample.status("store", exit: 1, summary: "queue has 3 waiting")
  board.record(
    HealthJudge.answer(for: .store, outcome: .exited(code: 1, output: output, errorTail: ""))!)
  let model = MenuModel.build(
    settings: Sample.settings, board: board, feed: FeedState(status: .connected, latest: nil),
    now: 0,
    hostName: Sample.hostName)
  #expect(model.attention)
  guard case .ready(let ready) = model.content else {
    Issue.record("a configured menu should be ready")
    return
  }
  #expect(ready.health == board.rows.map { HealthLine($0, given: Acknowledgments()) })
}

@Test func missingSettingsGiveOneExplainingRow() {
  let model = MenuModel.unconfigured(.missing)
  #expect(model.attention)
  #expect(model.content == .unconfigured(MenuText.noSettings))
}

@Test func theMissingSettingsRowGuidesToSetupAndDoctor() {
  #expect(MenuText.noSettings == "Not set up yet: open Setup & Doctor")
}

@Test func unreadableSettingsSayWhy() {
  let model = MenuModel.unconfigured(.invalid("format 3 is not supported"))
  #expect(
    model.content == .unconfigured("The settings could not be read: format 3 is not supported"))
}

@Test(arguments: [
  (0.0, "0:00"),
  (59.9, "0:59"),
  (60, "1:00"),
  (3600, "1:00:00"),
  (-5, "0:00"),
  (Double.nan, "0:00"),
  (Double.infinity, "0:00"),
  (-Double.infinity, "0:00"),
])
func clockTextReadsAsMinutesAndSeconds(seconds: Double, text: String) {
  #expect(TimeText.format(seconds) == text)
}

@Test func clockTextClampsHugeFiniteSecondsWithoutOverflow() {
  #expect(!TimeText.format(1e30).isEmpty)
}

/// The whole model for `view`, arrived at 0.
private func model(for view: RelayView) -> MenuModel {
  MenuModel.build(
    settings: Sample.settings, board: HealthBoard(),
    feed: FeedState(status: .connected, latest: ArrivedView(view: view, arrivedAt: 0)), now: 0,
    hostName: Sample.hostName)
}

@Test func theGlyphShowsPlayingOnlyWhileATrackPlays() {
  #expect(model(for: playing(at: 10)).playing)
  let paused = RelayView(
    state: .paused, positionSeconds: 10, rate: 0, track: playing(at: 10).track, key: "k-7f3a")
  #expect(!model(for: paused).playing)
  #expect(!model(for: RelayView(state: .idle)).playing)
  #expect(!MenuModel.unconfigured(.missing).playing)
}
