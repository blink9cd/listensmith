// What a tray's menu items do on the real host: open a file, quit, and ask before a
// switch-on.
//
// Excluded from coverage as a real-host seam: it only hands a file to NSWorkspace, asks a
// question in an alert, or ends the app. A tray's state takes the last two as seams, so its
// smoke tests never show an alert or quit.
import AppKit
import Foundation

/// A tray's menu actions. Each item closes the menu before calling one of these.
@MainActor
public enum MenuActions {
  /// The button that goes ahead with a switch-on.
  public static let switchOnButton = "Switch on"
  /// The button that drops it.
  public static let cancelButton = "Cancel"

  /// Open the file at `path`, a status page, in its default app.
  public static func open(_ path: String) {
    NSWorkspace.shared.open(URL(fileURLWithPath: path))
  }

  /// Quit; the launch agent leaves the app quit until the next login.
  public static func quit() {
    NSApp.terminate(nil)
  }

  /// Ask whether to switch the agent `name` on, `detail` saying what that starts. True on
  /// Switch on.
  public static func confirmSwitchOn(_ name: String, detail: String) -> Bool {
    let alert = NSAlert()
    alert.messageText = name
    alert.informativeText = detail
    alert.addButton(withTitle: switchOnButton)
    alert.addButton(withTitle: cancelButton)
    NSApp.activate(ignoringOtherApps: true)
    return alert.runModal() == .alertFirstButtonReturn
  }
}
