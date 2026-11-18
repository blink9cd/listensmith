/// The two lyrics switches in Settings: the lyric line in the menu bar and the lyrics
/// section in the menu. They live in the app's own preferences, never in the settings file
/// `monitor install` writes.
public struct MonitorPreferences: Equatable, Sendable {
  /// What a fresh install shows: no lyric line in the bar, the lyrics section in the menu.
  public static let defaults = MonitorPreferences(showBarLine: false, showMenuLyrics: true)

  /// Whether the current lyric line shows in the menu bar.
  public var showBarLine: Bool
  /// Whether the lyrics section shows in the menu.
  public var showMenuLyrics: Bool

  /// Preferences from their two switches.
  public init(showBarLine: Bool, showMenuLyrics: Bool) {
    self.showBarLine = showBarLine
    self.showMenuLyrics = showMenuLyrics
  }
}

/// The words the Settings window uses.
public enum PreferencesText {
  /// The window's title follows the app's display name.
  public static let windowTitleSuffix = "Settings"
  /// The switch for the lyric line in the menu bar.
  public static let showBarLine = "Show the current lyric line in the menu bar"
  /// The switch for the lyrics section in the menu.
  public static let showMenuLyrics = "Show the lyrics box in the menu"
}

/// Where the preferences are kept: UserDefaults in the live layer, a dictionary in tests.
@MainActor
public protocol PreferenceStore: AnyObject {
  /// The value stored under `key`, or nil when it was never set.
  func bool(forKey key: String) -> Bool?
  /// Store `value` under `key`.
  func set(_ value: Bool, forKey key: String)
}

/// The store keys of the two switches. They are a stored contract: renaming one forgets the
/// choice already made.
public enum PreferenceKey {
  /// The key of the menu-bar lyric line switch.
  public static let showBarLine = "showLyricLineInMenuBar"
  /// The key of the menu lyrics section switch.
  public static let showMenuLyrics = "showLyricsInMenu"
}

/// The preferences as read from a store, kept current as the switches are flipped.
@MainActor
public final class PreferencesBook {
  /// Where the switches are read from and written to.
  private let store: any PreferenceStore
  /// The switches now, each from the store or its default when never set.
  public private(set) var current: MonitorPreferences
  /// Called after a switch actually changes, so the menu can redraw.
  public var onChange: (@MainActor () -> Void)?

  /// A book reading both switches from `store`, falling back to the defaults per key.
  public init(store: any PreferenceStore) {
    self.store = store
    let defaults = MonitorPreferences.defaults
    current = MonitorPreferences(
      showBarLine: store.bool(forKey: PreferenceKey.showBarLine) ?? defaults.showBarLine,
      showMenuLyrics: store.bool(forKey: PreferenceKey.showMenuLyrics)
        ?? defaults.showMenuLyrics)
  }

  /// Turn the menu-bar lyric line on or off.
  public func setShowBarLine(_ value: Bool) {
    update(\.showBarLine, to: value, key: PreferenceKey.showBarLine)
  }

  /// Turn the menu lyrics section on or off.
  public func setShowMenuLyrics(_ value: Bool) {
    update(\.showMenuLyrics, to: value, key: PreferenceKey.showMenuLyrics)
  }

  /// Write `value` to `key` and the switch at `path`, telling the listener; a value equal to
  /// the current one writes nothing and tells no one.
  private func update(
    _ path: WritableKeyPath<MonitorPreferences, Bool>, to value: Bool, key: String
  ) {
    guard current[keyPath: path] != value else { return }
    store.set(value, forKey: key)
    current[keyPath: path] = value
    onChange?()
  }
}
