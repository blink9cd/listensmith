// The menu-bar window: the track, its lyrics, the health rows, and the actions.
//
// Excluded from coverage as a real-host seam: it only draws `MenuModel`, which MonitorCore
// works out and tests.
import AppKit
import MonitorCore
import SwiftUI

/// The menu's content, redrawn every second so the elapsed time counts on.
struct MenuView: View {
  /// The menu's width, as in the mockup.
  static let width: CGFloat = 320

  @ObservedObject var state: AppState
  /// The menu's own window, which every item closes before it acts.
  @State private var window = MenuWindowRef()

  var body: some View {
    TimelineView(.periodic(from: .now, by: 1)) { _ in
      MenuContent(model: state.controller.menu(), state: state)
        // Its own height whatever the window offers, so the measure below is the content's.
        .fixedSize(horizontal: false, vertical: true)
        .onGeometryChange(for: CGFloat.self) { proxy in
          proxy.size.height
        } action: { [window] height in
          window.fit(contentHeight: height)
        }
    }
    .frame(width: Self.width, alignment: .top)
    .background(MenuWindowReader(ref: window))
    .environment(\.closeMenu, { [window] in window.close() })
    .onAppear { state.menuOpened() }
  }
}

/// One drawing of the menu from `model`.
private struct MenuContent: View {
  let model: MenuModel
  let state: AppState

  var body: some View {
    VStack(alignment: .leading, spacing: 6) {
      TitleRow()
      Divider()
      switch model.content {
      case .unconfigured(let text):
        Text(text).font(.callout).padding(.horizontal, 10).padding(.vertical, 6)
      case .ready(let ready):
        NowPlayingView(line: ready.nowPlaying)
        Divider()
        if let lyrics = ready.lyrics {
          LyricsSectionView(section: lyrics, state: state)
          Divider()
        }
        HealthSection(rows: ready.health)
        Divider()
        MenuItem(title: "Open Live Page") { MenuActions.openPage(ready.pageURL) }
        // Disabled, not hidden, when the relay is bound to this Mac: no tablet reaches it.
        MenuItem(title: "Copy Page Address for a Tablet", enabled: ready.tabletAddress != nil) {
          if let address = ready.tabletAddress { MenuActions.copyAddress(address) }
        }
        MenuItem(title: "Show Full Status…", shortcut: "s") {
          StatusWindowController.shared.show(state: state)
        }
      }
      // In both menus: the switches are the app's own, so they need no settings file.
      MenuItem(title: MenuText.preferencesItem, shortcut: ",") {
        PreferencesWindowController.shared.show(state: state)
      }
      Divider()
      MenuItem(title: "Quit", shortcut: "q") { MenuActions.quit() }
    }
    // The window brings its own inset; 6 sideways and 4 above and below sit between the
    // half row the first build left empty and the cramped edge the second one had.
    .padding(.horizontal, 6).padding(.vertical, 4)
  }
}

/// The menu's first row: the app's name, and its version from the bundle, so the menu says
/// whose it is.
private struct TitleRow: View {
  /// The bundle's short version string, or nothing when the bundle has none.
  private var version: String {
    Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? ""
  }

  var body: some View {
    HStack {
      Text("Listensmith Monitor").fontWeight(.semibold)
      Spacer()
      Text(version).foregroundStyle(.secondary)
    }
    .padding(.horizontal, 10).padding(.vertical, 4)
  }
}

/// The top section: a cover, the track's lines, and the progress bar; or one line.
private struct NowPlayingView: View {
  /// The cover's side, in points.
  static let coverSide: CGFloat = 64

  let line: NowPlayingLine

  var body: some View {
    switch line {
    case .message(let text):
      // The same vertical pad as a menu item, so the line sits like one.
      Text(text).foregroundStyle(.secondary).padding(.horizontal, 10).padding(.vertical, 4)
    case .track(let track):
      HStack(alignment: .top, spacing: 12) {
        // Through its own ephemeral session, never the shared one's disk cache.
        CoverImage(url: track.coverURL, side: Self.coverSide)
        TrackText(track: track)
      }
      .padding(10)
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

/// The HEALTH heading and one row per tool.
private struct HealthSection: View {
  let rows: [HealthRow]

  var body: some View {
    VStack(alignment: .leading, spacing: 4) {
      Text("HEALTH").font(.caption2.bold()).foregroundStyle(.secondary)
      ForEach(rows, id: \.tool) { row in
        HStack(spacing: 8) {
          LightDot(light: row.light)
          Text(row.tool.displayName)
          Spacer()
          Text(row.detail).foregroundStyle(.secondary).lineLimit(1)
        }
      }
    }
    .padding(.horizontal, 10).padding(.vertical, 4)
  }
}

/// A health row's dot.
struct LightDot: View {
  /// The dot's diameter, in points.
  static let diameter: CGFloat = 7

  let light: Light

  var body: some View {
    Circle().fill(color).frame(width: Self.diameter, height: Self.diameter)
  }

  /// Green, orange, or gray.
  private var color: Color {
    switch light {
    case .good: .green
    case .attention: .orange
    case .unknown, .pending: .gray
    }
  }
}

/// A clickable menu row, highlighted under the pointer like a menu item.
private struct MenuItem: View {
  let title: String
  var shortcut: Character?
  var enabled: Bool
  let action: () -> Void

  @State private var hovering = false
  @Environment(\.closeMenu) private var closeMenu

  init(
    title: String, shortcut: Character? = nil, enabled: Bool = true,
    action: @escaping () -> Void
  ) {
    self.title = title
    self.shortcut = shortcut
    self.enabled = enabled
    self.action = action
  }

  /// The title's color: white on the hover highlight, dimmed while disabled.
  private var titleColor: Color {
    if !enabled { return .secondary }
    return hovering ? .white : .primary
  }

  var body: some View {
    // Close first, as a menu does, so a window the item opens comes up on its own.
    Button {
      closeMenu()
      action()
    } label: {
      HStack {
        Text(title)
        Spacer()
        if let shortcut { Text(MenuText.shortcutLabel(shortcut)).foregroundStyle(.secondary) }
      }
      .padding(.horizontal, 10).padding(.vertical, 4)
      .contentShape(Rectangle())
      .foregroundStyle(titleColor)
      .background(
        RoundedRectangle(cornerRadius: 4).fill(
          hovering && enabled ? Color.accentColor : Color.clear))
    }
    .buttonStyle(.plain)
    .disabled(!enabled)
    .onHover { hovering = $0 }
    .modifier(Shortcut(key: shortcut))
  }
}

/// A Command-key shortcut, when the item has one.
private struct Shortcut: ViewModifier {
  let key: Character?

  func body(content: Content) -> some View {
    if let key {
      content.keyboardShortcut(KeyEquivalent(key), modifiers: .command)
    } else {
      content
    }
  }
}
