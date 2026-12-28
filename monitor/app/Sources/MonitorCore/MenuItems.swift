// The menu's items: each one's title, SF Symbol, and shortcut, and the groups the dividers
// separate. The words and the symbols are the owner's (2026-11-24).
import Foundation

/// One clickable item at the foot of the menu.
public enum MenuItemKind: CaseIterable, Sendable {
  /// Opens the live page in a native Dock window.
  case openPage
  /// Puts the page's address for another device on the pasteboard.
  case copyPageLink
  /// Opens the interactive liner notes review and override window.
  case linernotesReview
  /// Opens the store play editor and corrections window.
  case storePlayEdit
  /// Opens the year-in-review and date-range recap generator window.
  case recap
  /// Opens Listensmith Studio in a native Dock window.
  case studio
  /// Opens the full status window.
  case fullStatus
  /// Opens the in-app Setup & Doctor window.
  case setupDoctor
  /// Opens the Settings switches in place, under the item.
  case settings
  /// Quits the app.
  case quit

  /// The items in the order drawn when configured, one array per group; a divider sits
  /// between groups.
  public static let groups: [[MenuItemKind]] = [
    [.openPage, .copyPageLink],
    [.linernotesReview, .storePlayEdit, .recap, .studio],
    [.fullStatus, .setupDoctor, .settings],
    [.quit],
  ]

  /// The items drawn when unconfigured: Setup & Doctor prominently ahead of Settings and Quit.
  public static let unconfiguredGroups: [[MenuItemKind]] = [
    [.setupDoctor], [.settings], [.quit],
  ]

  /// The item's words.
  public var title: String {
    switch self {
    case .openPage: "Open Live Page"
    case .copyPageLink: "Copy Live Page Link"
    case .linernotesReview: "Liner Notes Review…"
    case .storePlayEdit: "Edit Store Plays…"
    case .recap: "Recap…"
    case .studio: "Open Studio"
    case .fullStatus: "Show Full Status…"
    case .setupDoctor: "Setup & Doctor…"
    case .settings: MenuText.preferencesItem
    case .quit: "Quit"
    }
  }

  /// The SF Symbol drawn before the title, a plain line glyph.
  public var symbol: String {
    switch self {
    case .openPage: "safari"
    case .copyPageLink: "link"
    case .linernotesReview: "text.book.closed"
    case .storePlayEdit: "slider.horizontal.3"
    case .recap: "chart.bar.doc.horizontal"
    case .studio: "rectangle.stack"
    case .fullStatus: "list.bullet.rectangle"
    case .setupDoctor: "stethoscope"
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
    case .linernotesReview: nil
    case .storePlayEdit: nil
    case .recap: nil
    case .studio: nil
    case .fullStatus: "s"
    case .setupDoctor: nil
    case .settings: ","
    case .quit: "q"
    }
  }
}
