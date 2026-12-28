import Foundation
import Testing

@testable import MonitorCore

// Global hotkeys: the five actions, the manager's registration lifecycle, and dispatch through
// `MonitorController`.

/// A started controller wired with fake hotkeys and page-opening seams.
@MainActor
private final class HotkeyRig {
  let source = FakeEventSource()
  let fetcher = FakeFetcher()
  let poster = FakePoster()
  let store: FakePreferenceStore
  let hotkeys = FakeGlobalHotkeyRegistrar()
  let controller: MonitorController
  var openedURLs: [URL] = []
  var changes = 0

  init(
    settings: SettingsLoad = .loaded(Sample.settings), values: [String: Bool] = [:],
    start: Bool = true
  ) {
    let prefStore = FakePreferenceStore(values: values)
    store = prefStore
    let ctrl = MonitorController(
      settings: settings, runner: FakeRunner(), source: source, clock: FakeClock(),
      fetcher: fetcher, poster: poster, tokens: FakeTokenReader(), preferences: prefStore,
      acknowledgmentStore: FakeAcknowledgmentStore(), hostName: Sample.hostName, hotkeys: hotkeys)
    controller = ctrl
    controller.onOpenPage = { [unowned self] url in self.openedURLs.append(url) }
    controller.onChange = { [unowned self] in self.changes += 1 }
    if start { controller.start() }
  }

  /// Send a playing frame and answer its lyrics fetch with timed lyrics.
  func playTimed(_ frame: String = Sample.frame()) {
    source.send(frame)
    fetcher.answer(.fetched(Sample.timedLyrics))
  }
}

// MARK: actions and hints

@Test func allFiveActionsHaveTheirShortcutHints() {
  #expect(GlobalHotkeyAction.allCases.count == 5)
  #expect(GlobalHotkeyAction.lyricsEarlier.shortcutHint == "⌃⌥⌘[")
  #expect(GlobalHotkeyAction.lyricsLater.shortcutHint == "⌃⌥⌘]")
  #expect(GlobalHotkeyAction.lyricsReset.shortcutHint == "⌃⌥⌘\\")
  #expect(GlobalHotkeyAction.toggleBarLine.shortcutHint == "⌃⌥⌘L")
  #expect(GlobalHotkeyAction.openLivePage.shortcutHint == "⌃⌥⌘O")
}

@Test func eachNudgeStepMapsToItsHotkeyAction() {
  #expect(NudgeStep.earlier.hotkeyAction == .lyricsEarlier)
  #expect(NudgeStep.later.hotkeyAction == .lyricsLater)
  #expect(NudgeStep.reset.hotkeyAction == .lyricsReset)
}

// MARK: GlobalHotkeyManager

@MainActor
@Test func managerRegistersUnregistersAndIsIdempotent() {
  let registrar = FakeGlobalHotkeyRegistrar()
  var received: [GlobalHotkeyAction] = []
  let manager = GlobalHotkeyManager(registrar: registrar) { received.append($0) }
  #expect(!manager.isRegistered)

  manager.setEnabled(true)
  #expect(manager.isRegistered)
  #expect(registrar.activeActions == Set(GlobalHotkeyAction.allCases))
  #expect(registrar.registrations.count == 5)

  // Calling setEnabled(true) again does not double-register.
  manager.setEnabled(true)
  #expect(registrar.registrations.count == 5)

  for action in GlobalHotkeyAction.allCases { registrar.press(action) }
  #expect(received == GlobalHotkeyAction.allCases)

  manager.setEnabled(false)
  #expect(!manager.isRegistered)
  #expect(registrar.activeActions.isEmpty)

  // Calling setEnabled(false) again is a no-op.
  manager.setEnabled(false)
  #expect(registrar.activeActions.isEmpty)

  // Re-enabling registers all 5 again.
  manager.setEnabled(true)
  #expect(registrar.activeActions == Set(GlobalHotkeyAction.allCases))
  #expect(registrar.registrations.count == 10)
}

@MainActor
@Test func firingARegistrationAfterManagerDeallocDoesNothing() {
  let registrar = FakeGlobalHotkeyRegistrar()
  var called = false
  var manager: GlobalHotkeyManager? = GlobalHotkeyManager(registrar: registrar) { _ in
    called = true
  }
  manager?.setEnabled(true)
  let savedHandler = registrar.registrations.first?.handler
  manager = nil
  savedHandler?()
  #expect(!called)
}

// MARK: controller lifecycle

@MainActor
@Test func startingRegistersAllFiveHotkeysByDefaultAndStoppingUnregistersThem() {
  let rig = HotkeyRig(start: false)
  #expect(rig.hotkeys.activeActions.isEmpty)

  rig.controller.start()
  #expect(rig.hotkeys.activeActions == Set(GlobalHotkeyAction.allCases))

  rig.controller.stop()
  #expect(rig.hotkeys.activeActions.isEmpty)

  // Flipping the preference while stopped does not register until start() again.
  rig.controller.setGlobalHotkeys(false)
  rig.controller.setGlobalHotkeys(true)
  #expect(rig.hotkeys.activeActions.isEmpty)

  rig.controller.start()
  #expect(rig.hotkeys.activeActions == Set(GlobalHotkeyAction.allCases))
}

@MainActor
@Test func startingWithGlobalHotkeysDisabledRegistersNothing() {
  let rig = HotkeyRig(values: [PreferenceKey.globalHotkeys: false])
  #expect(rig.hotkeys.activeActions.isEmpty)
}

@MainActor
@Test func togglingGlobalHotkeysRegistersAndUnregistersAllFive() {
  let rig = HotkeyRig()
  #expect(rig.hotkeys.activeActions == Set(GlobalHotkeyAction.allCases))

  rig.controller.setGlobalHotkeys(false)
  #expect(rig.hotkeys.activeActions.isEmpty)
  #expect(!rig.controller.preferences.globalHotkeys)

  rig.controller.setGlobalHotkeys(true)
  #expect(rig.hotkeys.activeActions == Set(GlobalHotkeyAction.allCases))
  #expect(rig.controller.preferences.globalHotkeys)
}

// MARK: controller dispatch

@MainActor
@Test func lyricsTimingHotkeysDispatchEarlierLaterAndReset() throws {
  let rig = HotkeyRig()
  rig.playTimed()

  rig.hotkeys.press(.lyricsEarlier)
  rig.hotkeys.press(.lyricsLater)
  rig.hotkeys.press(.lyricsReset)

  let steps = try rig.poster.requests.map { post -> String in
    let body = try #require(
      JSONSerialization.jsonObject(with: post.request.body) as? [String: String])
    return try #require(body["step"])
  }
  #expect(steps == ["earlier", "later", "reset"])
}

@MainActor
@Test func lyricsTimingHotkeysWorkEvenWhenTimingControlsAreHiddenInMenu() throws {
  let rig = HotkeyRig(values: [PreferenceKey.showLyricsTiming: false])
  rig.playTimed()
  if case .ready(let ready) = rig.controller.menu().content {
    #expect(ready.lyricsTiming == nil)
  } else {
    Issue.record("expected ready menu")
  }

  rig.hotkeys.press(.lyricsEarlier)
  #expect(rig.poster.requests.count == 1)
  let body = try #require(
    JSONSerialization.jsonObject(with: rig.poster.requests[0].request.body) as? [String: String])
  #expect(body == ["key": "k-7f3a", "step": "earlier"])
}

@MainActor
@Test func togglingShowLyricsTimingHidesAndShowsTheMenuRow() {
  let rig = HotkeyRig()
  rig.playTimed()

  rig.controller.setShowLyricsTiming(false)
  if case .ready(let ready) = rig.controller.menu().content {
    #expect(ready.lyricsTiming == nil)
  } else {
    Issue.record("expected ready menu")
  }

  rig.controller.setShowLyricsTiming(true)
  if case .ready(let ready) = rig.controller.menu().content {
    #expect(ready.lyricsTiming == LyricsTimingRow(offsetText: "0.00 s"))
  } else {
    Issue.record("expected ready menu")
  }
}

@MainActor
@Test func toggleBarLineHotkeyFlipsPreferenceAndNotifies() {
  let rig = HotkeyRig()
  #expect(!rig.controller.preferences.showBarLine)
  let before = rig.changes

  rig.hotkeys.press(.toggleBarLine)
  #expect(rig.controller.preferences.showBarLine)
  #expect(rig.store.bool(forKey: PreferenceKey.showBarLine) == true)
  #expect(rig.changes == before + 1)

  rig.hotkeys.press(.toggleBarLine)
  #expect(!rig.controller.preferences.showBarLine)
  #expect(rig.store.bool(forKey: PreferenceKey.showBarLine) == false)
}

@MainActor
@Test func openLivePageHotkeyOpensConfiguredPageURL() {
  let rig = HotkeyRig()
  rig.hotkeys.press(.openLivePage)
  #expect(rig.openedURLs == [Sample.settings.pageURL])
}

@MainActor
@Test func openLivePageHotkeyDoesNothingWhenUnconfigured() {
  let rig = HotkeyRig(settings: .failed(.missing))
  rig.hotkeys.press(.openLivePage)
  #expect(rig.openedURLs.isEmpty)
  // Toggle bar line still works when unconfigured.
  rig.hotkeys.press(.toggleBarLine)
  #expect(rig.controller.preferences.showBarLine)
}

@MainActor
@Test func openLivePageHotkeyWithNoHandlerDoesNothing() {
  let hotkeys = FakeGlobalHotkeyRegistrar()
  let controller = MonitorController(
    settings: .loaded(Sample.settings), runner: FakeRunner(), source: FakeEventSource(),
    clock: FakeClock(), fetcher: FakeFetcher(), poster: FakePoster(), tokens: FakeTokenReader(),
    preferences: FakePreferenceStore(), acknowledgmentStore: FakeAcknowledgmentStore(),
    hostName: Sample.hostName, hotkeys: hotkeys)
  controller.start()
  hotkeys.press(.openLivePage)
}
