// The menu-bar window: the track, its lyrics, the health rows, and the actions.
//
// Excluded from coverage as a real-host seam: it only draws `MenuModel`, which MonitorCore
// works out and tests.
//
// Drawn in the menu-bar kit's frame and rows, so its spacing, its rows, and its Settings
// read as every other tray's.
import AppKit
import MonitorCore
import SwiftUI

import struct MenubarKitViews.AcknowledgeAllItem
import enum MenubarKitViews.AcknowledgeControl
import enum MenubarKitViews.MenuActions
import struct MenubarKitViews.MenuGroup
import struct MenubarKitViews.MenuItem
import struct MenubarKitViews.MenuSection
import struct MenubarKitViews.MenuStack
import struct MenubarKitViews.MessageLine
import struct MenubarKitViews.NoteLine
import struct MenubarKitViews.ProblemRow
import struct MenubarKitViews.ScrollableRows
import struct MenubarKitViews.SectionHeader
import struct MenubarKitViews.SettingsStack
import struct MenubarKitViews.SwitchRow
import struct MenubarKitViews.TitleRow

/// The menu's content, redrawn every second so the elapsed time counts on.
struct MenuView: View {
  @ObservedObject var state: AppState
  /// When true, drawn inside a standalone `NSWindow` rather than a `MenuBarExtra` popover.
  var inWindow = false

  var body: some View {
    let content = TimelineView(.periodic(from: .now, by: 1)) { _ in
      MenuContent(model: state.controller.menu(), state: state)
    }
    .onAppear { state.menuOpened() }

    if inWindow {
      ScrollView {
        content
          .frame(maxWidth: .infinity, alignment: .leading)
          .padding(12)
      }
    } else {
      // The kit's window, at every tray's width: fit to the content's height, top-anchored,
      // and closed by every item before it acts.
      content.menuBarWindow()
    }
  }
}

/// One drawing of the menu from `model`.
private struct MenuContent: View {
  let model: MenuModel
  @ObservedObject var state: AppState

  /// The bundle's short version string, or nothing when the bundle has none.
  private static var version: String {
    Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? ""
  }

  var body: some View {
    MenuStack {
      TitleRow(title: Layout.displayName, version: Self.version)
      switch model.content {
      case .unconfigured(let text):
        MenuGroup {
          MessageLine(text)
        }
        // Setup & Doctor replaces the dead-end unconfigured screen; Settings needs no settings file.
        ItemGroups(groups: MenuItemKind.unconfiguredGroups, ready: nil, state: state)
      case .ready(let ready):
        // Headed in every state, as LYRICS is (E3).
        MenuSection(
          header: MenuText.songHeader, isEmpty: ready.nowPlaying.isEmpty,
          whenEmpty: ready.nowPlaying.whenEmpty
        ) {
          NowPlayingView(line: ready.nowPlaying, playing: model.playing, state: state)
        }
        LyricsPart(ready: ready, playing: model.playing, state: state)
        MenuSection(
          header: MenuText.healthHeader, isEmpty: ready.health.isEmpty,
          whenEmpty: ReadyMenu.healthWhenEmpty
        ) {
          ScrollableRows(ready.health, id: \.tool) { line in
            // Every row is the kit's ProblemRow, the healthy ones too, so they line up. It
            // brings the dot's spoken name and the tooltip.
            ProblemRow(
              light: line.light.kitLight, name: line.tool.displayName, detail: line.detail,
              help: line.help, control: control(for: line))
          }
          AcknowledgeAllItem(
            offered: ready.offersAcknowledgeAll, count: ready.acknowledgeable
          ) {
            state.controller.acknowledge(ready.health)
          }
        }
        ItemGroups(groups: MenuItemKind.groups, ready: ready, state: state)
      }
    }
  }
}

/// The button MonitorCore chose for a line, wired to the controller.
extension MenuContent {
  private func control(for line: HealthLine) -> AcknowledgeControl {
    let controller = state.controller
    switch line.control {
    case .none: return .none
    case .acknowledge: return .acknowledge { controller.acknowledge([line]) }
    case .undo: return .undo { controller.undoAcknowledge(line) }
    }
  }
}

/// The LYRICS section and the Lyrics timing row under it; the timing row alone, under a
/// divider, while the lyrics are switched off; nothing when neither shows.
private struct LyricsPart: View {
  let ready: ReadyMenu
  let playing: Bool
  let state: AppState

  var body: some View {
    if let lyrics = ready.lyrics {
      MenuSection(
        header: MenuText.lyricsHeader, isEmpty: lyrics.isEmpty, whenEmpty: lyrics.whenEmpty
      ) {
        if lyrics != .loading {
          LyricsSectionView(section: lyrics, playing: playing, state: state)
        }
        if let timing = ready.lyricsTiming { LyricsTimingView(row: timing, state: state) }
        if ready.offersNeverSearch {
          NeverSearchRow(state: state)
        }
      }
    } else if let timing = ready.lyricsTiming {
      MenuGroup { LyricsTimingView(row: timing, state: state) }
    }
  }
}

/// The Lyrics timing row: its label, the saved nudge, and the three steps (item 46). Its
/// buttons are not `MenuItem`s: a nudge is tried by ear while the song plays, so a click
/// keeps the menu open rather than closing it first.
private struct LyricsTimingView: View {
  let row: LyricsTimingRow
  let state: AppState

  var body: some View {
    let hotkeysOn = state.controller.preferences.globalHotkeys
    HStack(spacing: 6) {
      Text(MenuText.lyricsTiming)
      Text(row.offsetText).monospacedDigit().foregroundStyle(.secondary)
      Spacer()
      ForEach(NudgeStep.allCases, id: \.self) { step in
        Button(step.title) { state.controller.nudgeLyrics(step) }
          .accessibilityLabel(step.accessibilityLabel)
          .help(
            hotkeysOn
              ? "\(step.accessibilityLabel) (\(step.hotkeyAction.shortcutHint))"
              : step.accessibilityLabel)
      }
    }
    .controlSize(.small)
    .padding(.horizontal, 10).padding(.vertical, 4)
  }
}

/// The items, each group under the kit's divider, Settings with its switches under it while
/// open.
private struct ItemGroups: View {
  let groups: [[MenuItemKind]]
  /// The configured menu, which the page items need; nil in the one-row menu.
  let ready: ReadyMenu?
  @ObservedObject var state: AppState

  var body: some View {
    ForEach(groups.indices, id: \.self) { index in
      MenuGroup {
        ForEach(groups[index], id: \.self) { kind in
          // Settings opens in place and keeps the menu open; every other item closes
          // it first, as a menu does, so a window it opens comes up on its own.
          MenuItem(
            title: kind.title, symbol: kind.symbol,
            disclosure: kind.opensInPlace ? state.settingsOpen : nil,
            closes: !kind.opensInPlace, enabled: enabled(kind), shortcut: kind.shortcut
          ) { perform(kind) }
          .help(itemHelp(kind))
          if kind.opensInPlace && state.settingsOpen { SettingsSwitches(state: state) }
        }
      }
    }
  }

  /// Copy Live Page Link is disabled, not hidden, when the relay is bound to this Mac: no
  /// other device reaches it.
  private func enabled(_ kind: MenuItemKind) -> Bool {
    kind != .copyPageLink || ready?.tabletAddress != nil
  }

  /// Tooltip text for `kind`: shows the global hotkey hint for Open Live Page when enabled.
  private func itemHelp(_ kind: MenuItemKind) -> String {
    guard kind == .openPage, state.controller.preferences.globalHotkeys else { return "" }
    return "Global shortcut: \(GlobalHotkeyAction.openLivePage.shortcutHint)"
  }

  /// Do what `kind` names.
  private func perform(_ kind: MenuItemKind) {
    switch kind {
    case .openPage:
      if let ready { PageActions.openPage(ready.pageURL) }
    case .copyPageLink:
      if let address = ready?.tabletAddress { PageActions.copyAddress(address) }
    case .linernotesReview, .storePlayEdit, .recap, .studio, .fullStatus, .setupDoctor:
      openToolWindow(kind)
    case .settings:
      state.settingsOpen.toggle()
    case .quit:
      MenuActions.quit()
    }
  }

  /// Show the AppKit tool window for `kind`.
  private func openToolWindow(_ kind: MenuItemKind) {
    switch kind {
    case .linernotesReview: LinernotesReviewWindowController.shared.show(state: state)
    case .storePlayEdit: StorePlayEditWindowController.shared.show(state: state)
    case .recap: RecapWindowController.shared.show(state: state)
    case .studio: StudioWindowController.shared.show(state: state)
    case .fullStatus: StatusWindowController.shared.show(state: state)
    case .setupDoctor: SetupDoctorWindowController.shared.show(state: state)
    case .openPage, .copyPageLink, .settings, .quit: break
    }
  }
}

/// The Settings disclosure's content: the three lyrics switches under LYRICS, then Global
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

/// Compact per-track opt-out button clearing auto-fetched lyrics and adding to never-search.
private struct NeverSearchRow: View {
  let state: AppState

  var body: some View {
    HStack {
      Spacer()
      Button(LookupPrefsText.neverSearch) {
        state.controller.markLyricsNeverSearch()
      }
      .buttonStyle(.borderless)
      .font(.caption)
      .foregroundStyle(.secondary)
    }
    .padding(.horizontal, 10)
    .padding(.bottom, 4)
  }
}
