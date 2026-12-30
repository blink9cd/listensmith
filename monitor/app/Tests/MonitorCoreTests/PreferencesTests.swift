import Testing

@testable import MonitorCore

@Test func theDefaultsHideTheBarLineAndShowTheMenuLyrics() {
  #expect(
    MonitorPreferences.defaults
      == MonitorPreferences(
        showBarLine: false, showMenuLyrics: true, showLyricsTiming: true, globalHotkeys: true))
}

@Test func theKeysAreTheAppsOwn() {
  #expect(PreferenceKey.showBarLine == "showLyricLineInMenuBar")
  #expect(PreferenceKey.showMenuLyrics == "showLyricsInMenu")
  #expect(PreferenceKey.showLyricsTiming == "showLyricsTimingControls")
  #expect(PreferenceKey.globalHotkeys == "globalHotkeysEnabled")
  #expect(PreferenceKey.showFloatingStrip == "showFloatingLyricsStrip")
  #expect(PreferenceKey.keepInDock == "keepInDock")
}

@Test func thePreferencesWordingReadsAsPlaced() {
  #expect(PreferencesText.showBarLine == "Show the current lyric line in the menu bar")
  #expect(PreferencesText.showMenuLyrics == "Show the lyrics box in the menu")
  #expect(PreferencesText.showLyricsTiming == "Show lyrics timing controls")
  #expect(PreferencesText.globalHotkeys == "Global hotkeys")
  #expect(PreferencesText.showFloatingStrip == "Show floating lyrics strip")
  #expect(PreferencesText.keepInDock == "Keep in Dock")
}

@MainActor
@Test func anEmptyStoreGivesTheDefaults() {
  let book = PreferencesBook(store: FakePreferenceStore())
  #expect(book.current == .defaults)
}

@MainActor
@Test func aStoredBarLineOverridesItsDefault() {
  let store = FakePreferenceStore(values: [PreferenceKey.showBarLine: true])
  let book = PreferencesBook(store: store)
  #expect(book.current == MonitorPreferences(showBarLine: true, showMenuLyrics: true))
}

@MainActor
@Test func aStoredMenuLyricsOverridesItsDefault() {
  let store = FakePreferenceStore(values: [PreferenceKey.showMenuLyrics: false])
  let book = PreferencesBook(store: store)
  #expect(book.current == MonitorPreferences(showBarLine: false, showMenuLyrics: false))
}

@MainActor
@Test func aWritePersistsThroughAFreshBook() {
  let store = FakePreferenceStore()
  let book = PreferencesBook(store: store)
  book.setShowBarLine(true)
  book.setShowMenuLyrics(false)
  #expect(book.current == MonitorPreferences(showBarLine: true, showMenuLyrics: false))
  #expect(
    store.writes == [
      FakePreferenceStore.Write(key: PreferenceKey.showBarLine, value: true),
      FakePreferenceStore.Write(key: PreferenceKey.showMenuLyrics, value: false),
    ])
  #expect(PreferencesBook(store: store).current == book.current)
}

@MainActor
@Test func aChangedBarLineTellsTheListenerOnce() {
  let book = PreferencesBook(store: FakePreferenceStore())
  var calls = 0
  book.onChange = { calls += 1 }
  book.setShowBarLine(true)
  #expect(calls == 1)
}

@MainActor
@Test func aChangedMenuLyricsTellsTheListenerOnce() {
  let book = PreferencesBook(store: FakePreferenceStore())
  var calls = 0
  book.onChange = { calls += 1 }
  book.setShowMenuLyrics(false)
  #expect(calls == 1)
}

@MainActor
@Test func aSameValueSetIsSilentAndUnwritten() {
  let store = FakePreferenceStore()
  let book = PreferencesBook(store: store)
  var calls = 0
  book.onChange = { calls += 1 }
  book.setShowBarLine(false)
  book.setShowMenuLyrics(true)
  #expect(calls == 0)
  #expect(store.writes.isEmpty)
}

@MainActor
@Test func aChangeWithNoListenerStillWrites() {
  let store = FakePreferenceStore()
  let book = PreferencesBook(store: store)
  book.setShowBarLine(true)
  #expect(store.bool(forKey: PreferenceKey.showBarLine) == true)
}

@MainActor
@Test func storedTimingAndHotkeySwitchesOverrideTheirDefaults() {
  let store = FakePreferenceStore(values: [
    PreferenceKey.showLyricsTiming: false,
    PreferenceKey.globalHotkeys: false,
  ])
  let book = PreferencesBook(store: store)
  #expect(
    book.current
      == MonitorPreferences(
        showBarLine: false, showMenuLyrics: true, showLyricsTiming: false, globalHotkeys: false))
}

@MainActor
@Test func writingTimingAndHotkeySwitchesPersistsAndNotifies() {
  let store = FakePreferenceStore()
  let book = PreferencesBook(store: store)
  var calls = 0
  book.onChange = { calls += 1 }
  book.setShowLyricsTiming(false)
  book.setGlobalHotkeys(false)
  book.setShowFloatingStrip(true)
  book.setKeepInDock(false)
  book.setShowLyricsTiming(false)
  book.setGlobalHotkeys(false)
  book.setShowFloatingStrip(true)
  book.setKeepInDock(false)
  #expect(calls == 4)
  #expect(
    store.writes == [
      FakePreferenceStore.Write(key: PreferenceKey.showLyricsTiming, value: false),
      FakePreferenceStore.Write(key: PreferenceKey.globalHotkeys, value: false),
      FakePreferenceStore.Write(key: PreferenceKey.showFloatingStrip, value: true),
      FakePreferenceStore.Write(key: PreferenceKey.keepInDock, value: false),
    ])
  #expect(PreferencesBook(store: store).current == book.current)
}

@MainActor
@Test func controllerForwardsKeepInDockToggle() {
  let store = FakePreferenceStore()
  let controller = MonitorController(
    settings: .failed(.missing), runner: FakeRunner(),
    source: FakeEventSource(), clock: FakeClock(), fetcher: FakeFetcher(),
    poster: FakePoster(), tokens: FakeTokenReader(),
    preferences: store, acknowledgmentStore: FakeAcknowledgmentStore(),
    hostName: Sample.hostName)
  #expect(controller.preferences.keepInDock)
  controller.setKeepInDock(false)
  #expect(!controller.preferences.keepInDock)
  #expect(store.bool(forKey: PreferenceKey.keepInDock) == false)
}
