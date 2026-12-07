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

import struct MenubarKitViews.HealthRow
import enum MenubarKitViews.MenuActions
import struct MenubarKitViews.MenuGroup
import struct MenubarKitViews.MenuItem
import struct MenubarKitViews.MenuSection
import struct MenubarKitViews.MenuStack
import struct MenubarKitViews.MessageLine
import struct MenubarKitViews.NoteLine
import struct MenubarKitViews.SectionHeader
import struct MenubarKitViews.SettingsStack
import struct MenubarKitViews.SwitchRow
import struct MenubarKitViews.TitleRow

/// The menu's content, redrawn every second so the elapsed time counts on.
struct MenuView: View {
  @ObservedObject var state: AppState

  var body: some View {
    TimelineView(.periodic(from: .now, by: 1)) { _ in
      MenuContent(model: state.controller.menu(), state: state)
    }
    // The kit's window, at every tray's width: fit to the content's height, top-anchored,
    // and closed by every item before it acts.
    .menuBarWindow()
    .onAppear { state.menuOpened() }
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
        // The switches are the app's own, so Settings needs no settings file.
        ItemGroups(groups: [[.settings], [.quit]], ready: nil, state: state)
      case .ready(let ready):
        // Headed in every state, as LYRICS is: with no track, the kit draws the section's
        // line (Nothing playing, or what the stream is doing) under the heading (E3).
        MenuSection(
          header: MenuText.songHeader, isEmpty: ready.nowPlaying.isEmpty,
          whenEmpty: ready.nowPlaying.whenEmpty
        ) {
          NowPlayingView(line: ready.nowPlaying)
        }
        LyricsPart(ready: ready, state: state)
        MenuSection(
          header: MenuText.healthHeader, isEmpty: ready.health.isEmpty,
          whenEmpty: ReadyMenu.healthWhenEmpty
        ) {
          ForEach(ready.health, id: \.tool) { row in
            // The kit's row brings the dot's spoken name and the tooltip.
            MenubarKitViews.HealthRow(
              light: row.light.kitLight, name: row.tool.displayName, detail: row.detail,
              detailAlignment: .trailing, help: row.problem)
          }
        }
        ItemGroups(groups: MenuItemKind.groups, ready: ready, state: state)
      }
    }
  }
}

/// The LYRICS section and the Lyrics timing row under it; the timing row alone, under a
/// divider, while the lyrics are switched off; nothing when neither shows.
private struct LyricsPart: View {
  let ready: ReadyMenu
  let state: AppState

  var body: some View {
    if let lyrics = ready.lyrics {
      // With no track, the kit draws its Nothing playing line under the heading (E3).
      MenuSection(
        header: MenuText.lyricsHeader, isEmpty: lyrics.isEmpty, whenEmpty: lyrics.whenEmpty
      ) {
        // While loading, the header alone: no empty padded row under it.
        if lyrics != .loading { LyricsSectionView(section: lyrics, state: state) }
        if let timing = ready.lyricsTiming { LyricsTimingView(row: timing, state: state) }
      }
    } else if let timing = ready.lyricsTiming {
      MenuGroup { LyricsTimingView(row: timing, state: state) }
    }
  }
}

/// The top section's track: a cover, the track's lines, and the progress bar. The line in
/// its place is the section's empty message, which the kit's `MenuSection` draws.
private struct NowPlayingView: View {
  /// The cover's side, in points.
  static let coverSide: CGFloat = 64

  let line: NowPlayingLine

  var body: some View {
    if case .track(let track) = line {
      HStack(alignment: .top, spacing: 12) {
        // Through its own ephemeral session, never the shared one's disk cache.
        CoverImage(url: track.coverURL, side: Self.coverSide)
        TrackText(track: track)
      }
      // The same inset as the kit's `MessageLine`, which stands in this place.
      .padding(.horizontal, 10).padding(.vertical, 4)
    }
  }
}

/// The track's title, artist, album, and progress.
private struct TrackText: View {
  let track: TrackLine

  var body: some View {
    VStack(alignment: .leading, spacing: 2) {
      HStack(spacing: 4) {
        Text(track.title).fontWeight(.semibold).lineLimit(1)
        if track.favorited { Image(systemName: "heart.fill").foregroundStyle(.red) }
      }
      Text(track.artist).foregroundStyle(.secondary).lineLimit(1)
      Text(track.albumLine).foregroundStyle(.secondary).lineLimit(1)
      if let progress = track.progress {
        ProgressView(value: min(max(progress, 0), 1)).tint(.orange)
      }
      HStack {
        Text(track.elapsedText)
        Spacer()
        Text(track.durationText ?? "")
      }
      .font(.caption2.monospacedDigit()).foregroundStyle(.secondary)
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
    case .fullStatus:
      StatusWindowController.shared.show(state: state)
    case .settings:
      state.settingsOpen.toggle()
    case .quit:
      MenuActions.quit()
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
  }
}
