/// The switches in Settings: the lyric line in the menu bar, the lyrics
/// box in the menu, the lyrics timing controls row, and global hotkeys. They live in the
/// app's own preferences, never in the settings file `monitor install` writes.
public struct MonitorPreferences: Equatable, Sendable {
  /// What a fresh install shows: no lyric line in the bar, the lyrics section and timing
  /// controls in the menu, and global hotkeys enabled.
  public static let defaults = MonitorPreferences(
    showBarLine: false, showMenuLyrics: true, showLyricsTiming: true, globalHotkeys: true,
    showFloatingStrip: false, keepInDock: true)

  /// Whether the current lyric line shows in the menu bar.
  public var showBarLine: Bool
  /// Whether the lyrics section shows in the menu.
  public var showMenuLyrics: Bool
  /// Whether the Lyrics timing controls row (Earlier / Later / Reset) shows in the menu.
  public var showLyricsTiming: Bool
  /// Whether the five system-wide keyboard shortcuts are registered.
  public var globalHotkeys: Bool
  /// Whether the floating desktop lyrics strip shows while a song with timed lyrics plays.
  public var showFloatingStrip: Bool
  /// Whether Monitor stays visible in the macOS Dock when all windows are closed.
  public var keepInDock: Bool

  /// Preferences from their six switches.
  public init(
    showBarLine: Bool, showMenuLyrics: Bool, showLyricsTiming: Bool = true,
    globalHotkeys: Bool = true, showFloatingStrip: Bool = false, keepInDock: Bool = true
  ) {
    self.showBarLine = showBarLine
    self.showMenuLyrics = showMenuLyrics
    self.showLyricsTiming = showLyricsTiming
    self.globalHotkeys = globalHotkeys
    self.showFloatingStrip = showFloatingStrip
    self.keepInDock = keepInDock
  }
}

/// The words the Settings switches use.
public enum PreferencesText {
  /// The switch for the lyric line in the menu bar.
  public static let showBarLine = "Show the current lyric line in the menu bar"
  /// The switch for the lyrics section in the menu.
  public static let showMenuLyrics = "Show the lyrics box in the menu"
  /// The switch for the Lyrics timing controls row in the menu.
  public static let showLyricsTiming = "Show lyrics timing controls"
  /// The switch for system-wide keyboard shortcuts.
  public static let globalHotkeys = "Global hotkeys"
  /// The switch for the floating desktop lyrics strip.
  public static let showFloatingStrip = "Show floating lyrics strip"
  /// The switch for keeping Monitor visible in the Dock when all windows are closed.
  public static let keepInDock = "Keep in Dock"
}

/// Where the preferences are kept: UserDefaults in the live layer, a dictionary in tests.
@MainActor
public protocol PreferenceStore: AnyObject {
  /// The value stored under `key`, or nil when it was never set.
  func bool(forKey key: String) -> Bool?
  /// Store `value` under `key`.
  func set(_ value: Bool, forKey key: String)
}

/// The store keys of the switches. They are a stored contract: renaming one forgets the
/// choice already made.
public enum PreferenceKey {
  /// The key of the menu-bar lyric line switch.
  public static let showBarLine = "showLyricLineInMenuBar"
  /// The key of the menu lyrics section switch.
  public static let showMenuLyrics = "showLyricsInMenu"
  /// The key of the menu lyrics timing controls switch.
  public static let showLyricsTiming = "showLyricsTimingControls"
  /// The key of the global hotkeys switch.
  public static let globalHotkeys = "globalHotkeysEnabled"
  /// The key of the floating desktop lyrics strip switch.
  public static let showFloatingStrip = "showFloatingLyricsStrip"
  /// The key of the Keep in Dock switch.
  public static let keepInDock = "keepInDock"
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

  /// A book reading all switches from `store`, falling back to the defaults per key.
  public init(store: any PreferenceStore) {
    self.store = store
    let defaults = MonitorPreferences.defaults
    current = MonitorPreferences(
      showBarLine: store.bool(forKey: PreferenceKey.showBarLine) ?? defaults.showBarLine,
      showMenuLyrics: store.bool(forKey: PreferenceKey.showMenuLyrics)
        ?? defaults.showMenuLyrics,
      showLyricsTiming: store.bool(forKey: PreferenceKey.showLyricsTiming)
        ?? defaults.showLyricsTiming,
      globalHotkeys: store.bool(forKey: PreferenceKey.globalHotkeys)
        ?? defaults.globalHotkeys,
      showFloatingStrip: store.bool(forKey: PreferenceKey.showFloatingStrip)
        ?? defaults.showFloatingStrip,
      keepInDock: store.bool(forKey: PreferenceKey.keepInDock) ?? defaults.keepInDock)
  }

  /// Turn the menu-bar lyric line on or off.
  public func setShowBarLine(_ value: Bool) {
    update(\.showBarLine, to: value, key: PreferenceKey.showBarLine)
  }

  /// Turn the menu lyrics section on or off.
  public func setShowMenuLyrics(_ value: Bool) {
    update(\.showMenuLyrics, to: value, key: PreferenceKey.showMenuLyrics)
  }

  /// Turn the menu lyrics timing controls row on or off.
  public func setShowLyricsTiming(_ value: Bool) {
    update(\.showLyricsTiming, to: value, key: PreferenceKey.showLyricsTiming)
  }

  /// Turn system-wide keyboard shortcuts on or off.
  public func setGlobalHotkeys(_ value: Bool) {
    update(\.globalHotkeys, to: value, key: PreferenceKey.globalHotkeys)
  }

  /// Turn the floating desktop lyrics strip on or off.
  public func setShowFloatingStrip(_ value: Bool) {
    update(\.showFloatingStrip, to: value, key: PreferenceKey.showFloatingStrip)
  }

  /// Turn Keep in Dock on or off.
  public func setKeepInDock(_ value: Bool) {
    update(\.keepInDock, to: value, key: PreferenceKey.keepInDock)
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
