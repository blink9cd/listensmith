import Foundation

/// The Monitor's names, version, and home-relative paths.
///
/// Each constant restates one key of `layout.json`, the file the Python installer reads;
/// `LayoutTests` fails when the two disagree, so the file stays the one source.
public enum Layout {
  /// The Monitor's version, the `version` key.
  public static let version = "1.0.1"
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
  /// The Applications folder, relative to the home folder, the `app_dir` key.
  public static let appDir = "Applications"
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
  /// The optional Apple Music adapter's launch agent plist, relative to the home folder.
  public static let appleMusicPlist = "Library/LaunchAgents/local.listensmith.apple-music.plist"
  /// The optional Apple Music adapter's app bundle, relative to the home folder.
  public static let appleMusicApp = "Applications/Listensmith Apple Music.app"
  /// The optional Spotify adapter's launch agent plist, relative to the home folder.
  public static let spotifyPlist = "Library/LaunchAgents/local.listensmith.spotify.plist"
  /// The optional Spotify adapter's runtime status snapshot, relative to the home folder.
  public static let spotifyStatusFile =
    "Library/Application Support/listensmith/spotify/state/status.json"
  /// The optional Podcasts adapter's launch agent plist, relative to the home folder.
  public static let podcastsPlist = "Library/LaunchAgents/local.listensmith.podcasts.plist"
  /// The optional Podcasts adapter's runtime status snapshot, relative to the home folder.
  public static let podcastsStatusFile =
    "Library/Application Support/listensmith/podcasts/state/status.json"
  /// The optional Podcasts adapter's app bundle, relative to the home folder.
  public static let podcastsAppBundle = "Applications/Listensmith Podcasts.app"
}

/// Every file and folder the Monitor reads, derived under one home folder.
///
/// The home is always given, never looked up here, so a test passes a folder of its own
/// and nothing reaches the real one.
public struct MonitorPaths: Equatable, Sendable {
  /// The data folder: the settings and logs.
  public let dataDir: URL
  /// The folder holding the installed app bundle.
  public let appDir: URL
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
  /// The optional Apple Music adapter's launch agent property list.
  public let appleMusicPlist: URL
  /// The optional Apple Music adapter's installed app bundle.
  public let appleMusicApp: URL
  /// The optional Spotify adapter's launch agent property list.
  public let spotifyPlist: URL
  /// The optional Spotify adapter's runtime status JSON snapshot.
  public let spotifyStatusFile: URL
  /// The optional Podcasts adapter's launch agent property list.
  public let podcastsPlist: URL
  /// The optional Podcasts adapter's runtime status JSON snapshot.
  public let podcastsStatusFile: URL
  /// The optional Podcasts adapter's installed app bundle.
  public let podcastsAppBundle: URL

  /// Every path, each under `home`.
  public init(home: URL) {
    dataDir = home.appendingPathComponent(Layout.dataDir, isDirectory: true)
    appDir = home.appendingPathComponent(Layout.appDir, isDirectory: true)
    settingsFile = home.appendingPathComponent(Layout.settingsFile)
    appBundle = appDir.appendingPathComponent(Layout.appName, isDirectory: true)
    signingConfig = home.appendingPathComponent(Layout.signingConfig)
    launchAgentsDir = home.appendingPathComponent(Layout.launchAgentsDir, isDirectory: true)
    launchAgentPlist = launchAgentsDir.appendingPathComponent("\(Layout.launchdLabel).plist")
    tokenFile = home.appendingPathComponent(Layout.tokenFile)
    appleMusicPlist = home.appendingPathComponent(Layout.appleMusicPlist)
    appleMusicApp = home.appendingPathComponent(Layout.appleMusicApp, isDirectory: true)
    spotifyPlist = home.appendingPathComponent(Layout.spotifyPlist)
    spotifyStatusFile = home.appendingPathComponent(Layout.spotifyStatusFile)
    podcastsPlist = home.appendingPathComponent(Layout.podcastsPlist)
    podcastsStatusFile = home.appendingPathComponent(Layout.podcastsStatusFile)
    podcastsAppBundle = home.appendingPathComponent(Layout.podcastsAppBundle, isDirectory: true)
  }
}
