// The menu's items: each one's title, SF Symbol, and shortcut, and the groups the dividers
// separate. The words and the symbols are the owner's (2026-11-24).
import Foundation

/// One clickable item at the foot of the menu.
public enum MenuItemKind: CaseIterable, Sendable {
  /// Opens the live page in the default browser.
  case openPage
  /// Puts the page's address for another device on the pasteboard.
  case copyPageLink
  /// Opens the full status window.
  case fullStatus
  /// Opens the Settings switches in place, under the item.
  case settings
  /// Quits the app.
  case quit

  /// The items in the order drawn, one array per group; a divider sits between groups, so
  /// the actions stand apart from the status and settings, and Quit from both.
  public static let groups: [[MenuItemKind]] = [
    [.openPage, .copyPageLink], [.fullStatus, .settings], [.quit],
  ]

  /// The item's words.
  public var title: String {
    switch self {
    case .openPage: "Open Live Page"
    case .copyPageLink: "Copy Live Page Link"
    case .fullStatus: "Show Full Status…"
    case .settings: MenuText.preferencesItem
    case .quit: "Quit"
    }
  }

  /// The SF Symbol drawn before the title, a plain line glyph.
  public var symbol: String {
    switch self {
    case .openPage: "safari"
    case .copyPageLink: "link"
    case .fullStatus: "list.bullet.rectangle"
    case .settings: "gearshape"
    case .quit: "power"
    }
  }

  /// Whether the item opens its content in place under itself, as the kit's Settings
  /// disclosure does, keeping the menu open; every other item closes the menu first.
  public var opensInPlace: Bool { self == .settings }

  /// The Command-key shortcut, when the item has one.
  public var shortcut: Character? {
    switch self {
    case .openPage: "o"
    case .copyPageLink: nil
    case .fullStatus: "s"
    case .settings: ","
    case .quit: "q"
    }
  }
}
