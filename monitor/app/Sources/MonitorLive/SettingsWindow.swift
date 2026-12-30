// Standalone Settings window: hosts Monitor's lyrics, lookup, podcast transcript, global
// hotkey, and login-agent switches outside the menu-bar popover.
//
// Excluded from coverage as a real-host seam: SwiftUI/AppKit window over MonitorCore's
// tested preferences, lookup preferences, and login toggle.
import AppKit
import MonitorCore
import SwiftUI

import struct MenubarKitViews.NoteLine
import struct MenubarKitViews.SectionHeader
import struct MenubarKitViews.SettingsStack
import struct MenubarKitViews.SwitchRow

/// Opens and reuses the single Settings window.
@MainActor
final class SettingsWindowController {
  /// Shared window controller.
  static let shared = SettingsWindowController()
  /// Initial window dimensions.
  static let size = NSSize(width: 460, height: 520)

  private var window: NSWindow?

  /// Show the Settings window in front.
  func show(state: AppState) {
    let window = window ?? makeWindow(state: state)
    self.window = window
    DockWindowCoordinator.shared.present(window)
  }

  private func makeWindow(state: AppState) -> NSWindow {
    let window = NSWindow(
      contentRect: NSRect(origin: .zero, size: Self.size),
      styleMask: [.titled, .closable, .resizable, .miniaturizable], backing: .buffered,
      defer: false)
    window.title = "\(Layout.displayName) Settings"
    window.isReleasedWhenClosed = false
    window.contentView = NSHostingView(rootView: SettingsWindowView(state: state))
    window.center()
    return window
  }
}

/// Scrollable container for Monitor's Settings switches.
struct SettingsWindowView: View {
  @ObservedObject var state: AppState

  var body: some View {
    ScrollView {
      SettingsSwitches(state: state)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(16)
    }
    .frame(minWidth: 420, minHeight: 420)
  }
}

/// The Settings window's content: the lyrics and lookup switches under LYRICS, then Global
/// hotkeys and Start at login under LISTENSMITH. The preference switches take effect at once;
/// Start at login runs the Monitor's `enable`/`disable` command and is disabled without
/// usable settings.
private struct SettingsSwitches: View {
  @ObservedObject var state: AppState

  var body: some View {
    let current = state.controller.preferences
    SettingsStack {
      SectionHeader(MenuText.lyricsHeader)
      SwitchRow(
        name: PreferencesText.showBarLine, isOn: current.showBarLine, pending: false,
        failure: current.globalHotkeys
          ? "Global shortcut: \(GlobalHotkeyAction.toggleBarLine.shortcutHint)" : nil
      ) { state.controller.setShowBarLine(!current.showBarLine) }
      SwitchRow(
        name: PreferencesText.showMenuLyrics, isOn: current.showMenuLyrics, pending: false,
        failure: nil
      ) { state.controller.setShowMenuLyrics(!current.showMenuLyrics) }
      SwitchRow(
        name: PreferencesText.showLyricsTiming, isOn: current.showLyricsTiming, pending: false,
        failure: nil
      ) { state.controller.setShowLyricsTiming(!current.showLyricsTiming) }
      SwitchRow(
        name: PreferencesText.showFloatingStrip, isOn: current.showFloatingStrip, pending: false,
        failure: "Hold Option (⌥) to drag anywhere on screen"
      ) { state.controller.setShowFloatingStrip(!current.showFloatingStrip) }
      let lookup = state.controller.lookupPrefs
      SwitchRow(
        name: LookupPrefsText.autoFetchLyrics, isOn: lookup.autoFetchLyrics, pending: false,
        failure: lookup.lyricsmithAvailable ? nil : LookupPrefsText.lyricsmithMissing
      ) { state.controller.setAutoFetchLyrics(!lookup.autoFetchLyrics) }
      .disabled(!lookup.canToggleAutoFetchLyrics)
      SwitchRow(
        name: LookupPrefsText.onlineLookupNotes, isOn: lookup.onlineLookupNotes, pending: false,
        failure: nil
      ) { state.controller.setOnlineLookupNotes(!lookup.onlineLookupNotes) }
      if state.controller.isPodcastsInstalled {
        PodcastTranscriptModeRow(state: state)
        if let transcriptError = state.controller.podcastTranscriptModeError {
          NoteLine(text: transcriptError)
        }
      }
      SectionHeader(MenuText.listensmithHeader)
      SwitchRow(
        name: PreferencesText.keepInDock, isOn: current.keepInDock, pending: false,
        failure: nil
      ) { state.controller.setKeepInDock(!current.keepInDock) }
      SwitchRow(
        name: PreferencesText.globalHotkeys, isOn: current.globalHotkeys, pending: false,
        failure: nil
      ) { state.controller.setGlobalHotkeys(!current.globalHotkeys) }
      if current.globalHotkeys {
        NoteLine(
          text:
            "Earlier \(GlobalHotkeyAction.lyricsEarlier.shortcutHint)"
            + " · Later \(GlobalHotkeyAction.lyricsLater.shortcutHint)"
            + " · Reset \(GlobalHotkeyAction.lyricsReset.shortcutHint)\n"
            + "Bar lyric \(GlobalHotkeyAction.toggleBarLine.shortcutHint)"
            + " · Live page \(GlobalHotkeyAction.openLivePage.shortcutHint)")
      }
      SwitchRow(
        name: MenuText.startAtLogin, isOn: state.controller.loginOn,
        pending: state.controller.loginPending, failure: state.controller.loginFailure
      ) { state.controller.toggleLogin() }
      .disabled(!state.controller.canToggleLogin)
      if let failure = state.controller.loginFailure { NoteLine(text: failure) }
    }
    .onAppear { state.controller.refreshLookupPrefs() }
  }
}

/// Segmented picker for the Podcasts adapter's transcript mode (`Line`, `Word`, `Off`).
private struct PodcastTranscriptModeRow: View {
  @ObservedObject var state: AppState

  var body: some View {
    let selection = Binding<PodcastTranscriptMode>(
      get: { state.controller.podcastTranscriptMode },
      set: { state.controller.setPodcastTranscriptMode($0) }
    )
    VStack(alignment: .leading, spacing: 4) {
      Text("Podcast transcripts")
        .font(.caption)
        .foregroundStyle(.secondary)
      Picker("Podcast transcripts", selection: selection) {
        ForEach(PodcastTranscriptMode.allCases, id: \.self) { mode in
          Text(mode.label).tag(mode)
        }
      }
      .labelsHidden()
      .pickerStyle(.segmented)
      .controlSize(.small)
    }
    .padding(.horizontal, 10)
    .padding(.vertical, 4)
  }
}
