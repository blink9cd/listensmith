import Foundation

/// The Monitor's names, version, and home-relative paths.
///
/// Each constant restates one key of `layout.json`, the file the Python installer reads;
/// `LayoutTests` fails when the two disagree, so the file stays the one source.
public enum Layout {
  /// The Monitor's version, the `version` key.
  public static let version = "0.4.0"
  /// The app's bundle identifier and log subsystem, the `bundle_id` key.
  public static let bundleID = "local.listensmith.monitor"
  /// The launch agent's label, the `launchd_label` key.
  public static let launchdLabel = "local.listensmith.monitor"
  /// The name the app shows, the `display_name` key.
  public static let displayName = "Listensmith Monitor"
  /// The app bundle's folder name, the `app_name` key.
  public static let appName = "Listensmith Monitor.app"
  /// The executable's file name, the `executable` key.
  public static let executable = "listensmith-monitor"
  /// The data folder, relative to the home folder, the `data_dir` key.
  public static let dataDir = "Library/Application Support/listensmith/monitor"
  /// The settings `monitor install` writes, relative to the home folder, the
  /// `settings_file` key.
  public static let settingsFile = "Library/Application Support/listensmith/monitor/settings.json"
  /// The signing setting, relative to the home folder, the `signing_config` key.
  public static let signingConfig = ".config/swift_gate/signing.toml"
  /// The LaunchAgents folder, relative to the home folder, the `launch_agents_dir` key.
  public static let launchAgentsDir = "Library/LaunchAgents"
  /// The store's write token, relative to the home folder, the `token_file` key: the
  /// store's `token_path`, which the Python suite holds the key equal to.
  public static let tokenFile = ".config/listensmith/token"
}

/// Every file and folder the Monitor reads, derived under one home folder.
///
/// The home is always given, never looked up here, so a test passes a folder of its own
/// and nothing reaches the real one.
public struct MonitorPaths: Equatable, Sendable {
  /// The data folder: the settings and the installed app.
  public let dataDir: URL
  /// The settings file the app reads at start.
  public let settingsFile: URL
  /// The installed app bundle.
  public let appBundle: URL
  /// The signing setting, outside every checkout.
  public let signingConfig: URL
  /// The LaunchAgents folder.
  public let launchAgentsDir: URL
  /// The launch agent's property list.
  public let launchAgentPlist: URL
  /// The store's write token, which a lyrics nudge carries (`TokenFile`).
  public let tokenFile: URL

  /// Every path, each under `home`.
  public init(home: URL) {
    dataDir = home.appendingPathComponent(Layout.dataDir, isDirectory: true)
    settingsFile = home.appendingPathComponent(Layout.settingsFile)
    appBundle = dataDir.appendingPathComponent(Layout.appName, isDirectory: true)
    signingConfig = home.appendingPathComponent(Layout.signingConfig)
    launchAgentsDir = home.appendingPathComponent(Layout.launchAgentsDir, isDirectory: true)
    launchAgentPlist = launchAgentsDir.appendingPathComponent("\(Layout.launchdLabel).plist")
    tokenFile = home.appendingPathComponent(Layout.tokenFile)
  }
}
