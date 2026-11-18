// The Settings window: the two lyrics switches.
//
// Excluded from coverage as a real-host seam: it only binds two toggles to the controller,
// whose switches (`PreferencesBook`) and wording (`PreferencesText`) MonitorCore holds and
// tests.
import AppKit
import MonitorCore
import SwiftUI

/// Opens the one Preferences window, making it on first use.
@MainActor
final class PreferencesWindowController {
  /// The app's one controller.
  static let shared = PreferencesWindowController()
  /// The window's starting size.
  static let size = NSSize(width: 420, height: 140)

  private var window: NSWindow?

  /// Show the window over `state`, in front.
  func show(state: AppState) {
    let window = window ?? makeWindow(state: state)
    self.window = window
    window.makeKeyAndOrderFront(nil)
    NSApp.activate(ignoringOtherApps: true)
  }

  /// A window holding the switches. It is kept, not released, when closed, so showing it
  /// again reuses it.
  private func makeWindow(state: AppState) -> NSWindow {
    let window = NSWindow(
      contentRect: NSRect(origin: .zero, size: Self.size), styleMask: [.titled, .closable],
      backing: .buffered, defer: false)
    window.title = "\(Layout.displayName) \(PreferencesText.windowTitleSuffix)"
    window.isReleasedWhenClosed = false
    window.contentView = NSHostingView(rootView: PreferencesView(state: state))
    window.center()
    return window
  }
}

/// The two switches, redrawn on every change the controller reports, so each always shows
/// the stored value.
struct PreferencesView: View {
  @ObservedObject var state: AppState

  var body: some View {
    Form {
      Toggle(PreferencesText.showBarLine, isOn: barLine)
      Toggle(PreferencesText.showMenuLyrics, isOn: menuLyrics)
    }
    .formStyle(.grouped)
    .frame(minWidth: 360)
  }

  /// The menu-bar lyric line switch, read from and written to the controller.
  private var barLine: Binding<Bool> {
    Binding(
      get: { state.controller.preferences.showBarLine },
      set: { state.controller.setShowBarLine($0) })
  }

  /// The menu lyrics section switch, read from and written to the controller.
  private var menuLyrics: Binding<Bool> {
    Binding(
      get: { state.controller.preferences.showMenuLyrics },
      set: { state.controller.setShowMenuLyrics($0) })
  }
}
