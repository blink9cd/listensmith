// The app: a menu-bar extra in the window style, and its glyph.
//
// Excluded from coverage as a real-host seam: SwiftUI and AppKit only.
import AppKit
import MonitorCore
import SwiftUI

import struct MenubarKitCore.BarState
import enum MenubarKitCore.LaunchContext
import enum MenubarKitViews.BarLabelDrawing
import struct MenubarKitViews.BarLabelImage

/// Listensmith Monitor: one menu-bar extra, plus a standalone window when reopened from
/// Spotlight or Applications so every control stays reachable when the menu bar is full.
public struct MonitorApp: App {
  @NSApplicationDelegateAdaptor(MonitorAppDelegate.self) private var appDelegate
  @StateObject private var state = AppState.live()

  /// The app, its state made and started on first use.
  public init() {}

  /// One menu-bar extra in the window style, its label the glyph, redrawn on each change.
  public var body: some Scene {
    MenuBarExtra {
      MenuView(state: state)
    } label: {
      // The kit's label sets the spoken words on the SwiftUI image too, since the menu bar
      // reads the view's label, not the image's description. The id reads `revision`,
      // tying the label to every change the controller reports.
      let model = state.controller.menu()
      BarLabelImage(image: Glyph.image(for: model), spoken: model.spokenLabel)
        .id(state.revision)
    }
    .menuBarExtraStyle(.window)
  }
}

/// Opens a standalone Monitor window hosting `MenuView` when the app is reopened from
/// Spotlight or Applications — keeping all controls and settings reachable even when a
/// crowded menu bar hides the status item behind the notch.
@MainActor
final class MonitorWindowController {
  /// The app's one controller.
  static let shared = MonitorWindowController()
  /// The window's starting size.
  static let size = NSSize(width: 380, height: 600)

  private var window: NSWindow?

  /// Show the Monitor window over `state`, in front.
  func show(state: AppState) {
    let window = window ?? makeWindow(state: state)
    self.window = window
    DockWindowCoordinator.shared.present(window)
  }

  /// A window holding `MenuView`. Kept, not released, when closed so reopening reuses it.
  private func makeWindow(state: AppState) -> NSWindow {
    let window = NSWindow(
      contentRect: NSRect(origin: .zero, size: Self.size),
      styleMask: [.titled, .closable, .resizable, .miniaturizable], backing: .buffered,
      defer: false)
    window.title = Layout.displayName
    window.isReleasedWhenClosed = false
    window.contentView = NSHostingView(
      rootView: MenuView(state: state, inWindow: true)
        .frame(minWidth: 340, minHeight: 420))
    window.center()
    return window
  }
}

/// Reopens the standalone Monitor window when the user launches the already-running app
/// from Spotlight or Applications.
final class MonitorAppDelegate: NSObject, NSApplicationDelegate {
  /// Live state wired by `AppState.live()`.
  @MainActor static weak var sharedState: AppState?

  /// Show the standalone Monitor window on interactive launch, staying quiet when started by
  /// `launchd`.
  @MainActor
  func applicationDidFinishLaunching(_ notification: Notification) {
    guard !LaunchContext.isLaunchAgent() else { return }
    if let state = Self.sharedState {
      MonitorWindowController.shared.show(state: state)
    }
  }

  /// Bring an already-open Dock window to the front on reopen, or open the standalone
  /// Monitor window when no Dock windows are open.
  @MainActor
  func applicationShouldHandleReopen(
    _ sender: NSApplication, hasVisibleWindows flag: Bool
  ) -> Bool {
    if DockWindowCoordinator.shared.reopenExistingWindow() {
      return true
    }
    if let state = Self.sharedState {
      MonitorWindowController.shared.show(state: state)
    }
    return true
  }
}

/// The menu-bar glyph: the family's menu-bar mark (`MenuMark`) as a template image, drawn in
/// code so no binary enters the repository, its guitar dimmed when nothing plays, with the
/// kit's orange dot (`BarLabelDrawing`) overlaid when something needs attention. Both can
/// show at once, and the current lyric line may follow them when switched on.
enum Glyph {
  /// The space between the glyph and the lyric line, in points.
  static let lineGap: CGFloat = 4
  /// The widest the lyric line draws, in points; a longer line is cut with an ellipsis.
  static let lineMaxWidth: CGFloat = 240
  /// The lyric line's opacity while it is dimmed (the track is held still).
  static let dimmedAlpha: CGFloat = 0.5

  /// The glyph for `model`: the guitar dimmed unless playing, with the dot when it needs
  /// attention, and followed by the lyric line when the model has one. Its description is
  /// the model's spoken label.
  static func image(for model: MenuModel) -> NSImage {
    let playing = model.playing
    if let line = model.barLine {
      return labeled(playing: playing, line: line, attention: model.attention)
    }
    // The Monitor shows no count, so the kit draws the bare glyph: a template until the dot
    // shows.
    return BarLabelDrawing.image(
      for: BarState(count: nil, dot: model.barDot),
      template: { Glyph.template(playing: playing) }, spoken: model.spokenLabel)
  }

  /// One image of the mark for `playing`, a gap, and `line` in its fixed slot (`BarLabel.swift`).
  /// A template the menu bar tints, unless `attention` adds the dot: then drawn in the label
  /// color, as the bare glyph with its dot is.
  ///
  /// The size never depends on the line: the slot is always `lineMaxWidth` wide and the
  /// font's own line height tall, so the menu bar does not jump as lines change: one fixed
  /// slot, never resized between lines or tracks.
  static func labeled(playing: Bool, line: BarLine, attention: Bool) -> NSImage {
    let glyph = template(playing: playing).size
    let font = lineFont
    let lineHeight = (font.ascender - font.descender + font.leading).rounded(.up)
    let size = NSSize(
      width: glyph.width + lineGap + lineMaxWidth, height: max(glyph.height, lineHeight))
    let dot = MenuModel.barDot(attention: attention)
    let image = NSImage(size: size, flipped: false) { rect in
      // Drawn at display time, so the label color follows the menu bar's appearance.
      let glyphRect = NSRect(
        x: rect.minX, y: rect.midY - glyph.height / 2, width: glyph.width, height: glyph.height)
      Glyph.template(playing: playing).draw(in: glyphRect)
      let slot = NSRect(
        x: glyphRect.maxX + Glyph.lineGap, y: rect.midY - lineHeight / 2,
        width: Glyph.lineMaxWidth, height: lineHeight)
      Glyph.drawSlot(line, in: slot)
      // The label draws its own content, so it takes the kit's tint and dot alone.
      if let dot { BarLabelDrawing.tintAndDot(rect, glyph: glyphRect, dot: dot) }
      return true
    }
    image.isTemplate = dot == nil
    image.accessibilityDescription = MenuModel.spokenLabel(barLine: line, attention: attention)
    return image
  }

  /// The menu-bar mark for the current state: a template image.
  static func template(playing: Bool) -> NSImage {
    MenuMark.image(playing: playing)
  }
}
