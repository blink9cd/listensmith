import Foundation
import Testing

@testable import MonitorCore

@Test func decodesLookupPrefsAndDerivesLoopbackURLs() {
  let raw = Data(
    #"{"auto_fetch_lyrics":true,"online_lookup_notes":false,"lyricsmith_available":true}"#.utf8)
  #expect(
    LookupPrefsState.decode(raw)
      == LookupPrefsState(
        autoFetchLyrics: true, onlineLookupNotes: false, lyricsmithAvailable: true))
  #expect(LookupPrefsState.decode(Data("bad".utf8)) == nil)
  #expect(LookupPrefsText.autoFetchLyrics == "Auto-fetch missing lyrics")
  #expect(LookupPrefsText.onlineLookupNotes == "Online lookup for uncached artists & albums")
  #expect(LookupPrefsText.lyricsmithMissing == "Install lyricsmith to enable")
  #expect(LookupPrefsText.neverSearch == "Wrong lyrics (never search)")

  #expect(
    Sample.settings.lookupPrefsURL?.absoluteString == "http://127.0.0.1:47832/1/lookup-prefs")
  #expect(
    Sample.settings.lyricsNeverSearchURL?.absoluteString
      == "http://127.0.0.1:47832/1/lyrics-never-search")
  let noPort = MonitorSettings(
    format: 1, python: "/p", listensmith: "/l", scrobbler: nil,
    relayURL: URL(string: "http://localhost/")!)
  #expect(noPort.lookupPrefsURL == nil)
  #expect(noPort.lyricsNeverSearchURL == nil)
}

@Test func autoFetchToggleStaysEnabledToTurnOffWhenLyricsmithMissing() {
  let missingAndOff = LookupPrefsState(
    autoFetchLyrics: false, onlineLookupNotes: false, lyricsmithAvailable: false)
  #expect(!missingAndOff.canToggleAutoFetchLyrics)

  let missingButOn = LookupPrefsState(
    autoFetchLyrics: true, onlineLookupNotes: false, lyricsmithAvailable: false)
  #expect(missingButOn.canToggleAutoFetchLyrics)

  let availableAndOff = LookupPrefsState(
    autoFetchLyrics: false, onlineLookupNotes: false, lyricsmithAvailable: true)
  #expect(availableAndOff.canToggleAutoFetchLyrics)

  let availableAndOn = LookupPrefsState(
    autoFetchLyrics: true, onlineLookupNotes: false, lyricsmithAvailable: true)
  #expect(availableAndOn.canToggleAutoFetchLyrics)
}

@MainActor
@Test func lookupPrefsClientRefreshesAndUpdatesState() {
  let fetcher = FakeFetcher()
  let poster = FakePoster()
  let client = LookupPrefsClient(
    settings: Sample.settings, fetcher: fetcher, poster: poster, tokens: FakeTokenReader())
  var changes = 0
  client.onChange = { changes += 1 }

  let notesOn = Data(
    #"{"auto_fetch_lyrics":false,"online_lookup_notes":true,"lyricsmith_available":true}"#.utf8)
  client.refresh()
  fetcher.answer(.fetched(notesOn))
  #expect(client.current.onlineLookupNotes && client.current.lyricsmithAvailable)
  #expect(changes == 1)

  client.refresh()
  fetcher.answer(.fetched(notesOn))
  client.refresh()
  fetcher.answer(.failed("down"))
  #expect(changes == 1)

  client.update(autoFetchLyrics: true, onlineLookupNotes: false)
  poster.answer(
    .fetched(
      Data(
        #"{"auto_fetch_lyrics":true,"online_lookup_notes":false,"lyricsmith_available":true}"#
          .utf8)))
  #expect(client.current.autoFetchLyrics)
  #expect(changes == 2)
}

@MainActor
@Test func lookupPrefsClientHandlesNeverSearchStopAndGuards() {
  let fetcher = FakeFetcher()
  let poster = FakePoster()
  let tokens = FakeTokenReader()
  let client = LookupPrefsClient(
    settings: Sample.settings, fetcher: fetcher, poster: poster, tokens: tokens)

  client.update()
  #expect(poster.requests.isEmpty)

  client.markNeverSearch(key: "k_123")
  #expect(poster.requests.count == 1)
  #expect(poster.requests[0].request.url.path == "/1/lyrics-never-search")
  poster.answer(.fetched(Data(#"{"status":"ok"}"#.utf8)))

  client.markNeverSearch(key: "")
  #expect(poster.requests.count == 1)

  client.update(autoFetchLyrics: false)
  client.stop()
  #expect(poster.requests.last?.handle.canceled == true)
  // Late callbacks from canceled POST or GET requests must not mutate state.
  poster.answer(
    .fetched(
      Data(
        #"{"auto_fetch_lyrics":true,"online_lookup_notes":true,"lyricsmith_available":true}"#.utf8
      )))
  #expect(client.current == .defaults)

  client.refresh()
  client.stop()
  fetcher.answer(
    .fetched(
      Data(
        #"{"auto_fetch_lyrics":true,"online_lookup_notes":true,"lyricsmith_available":true}"#.utf8
      )))
  #expect(client.current == .defaults)

  tokens.answer = .refused("no")
  client.update(autoFetchLyrics: true)
  client.markNeverSearch(key: "k_1")
  #expect(poster.requests.count == 2)

  let noPort = MonitorSettings(
    format: 1, python: "/p", listensmith: "/l", scrobbler: nil,
    relayURL: URL(string: "http://localhost/")!)
  let idle = LookupPrefsClient(settings: noPort, fetcher: fetcher, poster: poster, tokens: tokens)
  idle.refresh()
  idle.update(autoFetchLyrics: true)
  idle.markNeverSearch(key: "k_1")
}

@MainActor
@Test func monitorControllerExposesLookupPrefsAndNeverSearch() {
  let unconfigured = MonitorController(
    settings: .failed(.missing), runner: FakeRunner(), source: FakeEventSource(),
    clock: FakeClock(), fetcher: FakeFetcher(), poster: FakePoster(),
    tokens: FakeTokenReader(), preferences: FakePreferenceStore(),
    acknowledgmentStore: FakeAcknowledgmentStore(), hostName: Sample.hostName)
  #expect(unconfigured.lookupPrefs == .defaults)
  unconfigured.markLyricsNeverSearch()

  let source = FakeEventSource()
  let fetcher = FakeFetcher()
  let poster = FakePoster()
  let controller = MonitorController(
    settings: .loaded(Sample.settings), runner: FakeRunner(), source: source,
    clock: FakeClock(), fetcher: fetcher, poster: poster, tokens: FakeTokenReader(),
    preferences: FakePreferenceStore(), acknowledgmentStore: FakeAcknowledgmentStore(),
    hostName: Sample.hostName)
  controller.start()
  controller.refreshLookupPrefs()
  fetcher.answer(
    .fetched(
      Data(
        #"{"auto_fetch_lyrics":true,"online_lookup_notes":false,"lyricsmith_available":true}"#
          .utf8)))
  #expect(controller.lookupPrefs.autoFetchLyrics)

  controller.setAutoFetchLyrics(false)
  controller.setOnlineLookupNotes(true)
  source.send(Sample.frame())
  controller.markLyricsNeverSearch()
  #expect(poster.requests.count == 3)
  controller.stop()
}
