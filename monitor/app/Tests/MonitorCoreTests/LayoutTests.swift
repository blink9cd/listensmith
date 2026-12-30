import Foundation
import Testing

@testable import MonitorCore

@Test func swiftConstantsMatchLayoutFile() throws {
  let here = URL(fileURLWithPath: #filePath)
  let layoutURL = here.deletingLastPathComponent().deletingLastPathComponent()
    .deletingLastPathComponent().deletingLastPathComponent()
    .appendingPathComponent("layout.json")
  let json =
    try JSONSerialization.jsonObject(with: Data(contentsOf: layoutURL)) as? [String: String]
  let layout = try #require(json)
  #expect(layout.count == 19)
  #expect(layout["version"] == Layout.version)
  #expect(layout["bundle_id"] == Layout.bundleID)
  #expect(layout["launchd_label"] == Layout.launchdLabel)
  #expect(layout["display_name"] == Layout.displayName)
  #expect(layout["app_name"] == Layout.appName)
  #expect(layout["executable"] == Layout.executable)
  #expect(layout["data_dir"] == Layout.dataDir)
  #expect(layout["app_dir"] == Layout.appDir)
  #expect(layout["settings_file"] == Layout.settingsFile)
  #expect(layout["signing_config"] == Layout.signingConfig)
  #expect(layout["launch_agents_dir"] == Layout.launchAgentsDir)
  #expect(layout["token_file"] == Layout.tokenFile)
  #expect(layout["apple_music_plist"] == Layout.appleMusicPlist)
  #expect(layout["apple_music_app"] == Layout.appleMusicApp)
  #expect(layout["spotify_plist"] == Layout.spotifyPlist)
  #expect(layout["spotify_status_file"] == Layout.spotifyStatusFile)
  #expect(layout["podcasts_plist"] == Layout.podcastsPlist)
  #expect(layout["podcasts_status_file"] == Layout.podcastsStatusFile)
  #expect(layout["podcasts_app_bundle"] == Layout.podcastsAppBundle)
}

@Test func everyPathSitsUnderTheGivenHome() {
  let home = URL(fileURLWithPath: "/home-for-test", isDirectory: true)
  let paths = MonitorPaths(home: home)
  let data = "/home-for-test/Library/Application Support/listensmith/monitor"
  #expect(paths.dataDir.path == data)
  #expect(paths.appDir.path == "/home-for-test/Applications")
  #expect(paths.settingsFile.path == "\(data)/settings.json")
  #expect(paths.appBundle.path == "/home-for-test/Applications/Listensmith Monitor.app")
  #expect(paths.signingConfig.path == "/home-for-test/.config/swift_gate/signing.toml")
  #expect(paths.launchAgentsDir.path == "/home-for-test/Library/LaunchAgents")
  #expect(
    paths.launchAgentPlist.path
      == "/home-for-test/Library/LaunchAgents/local.listensmith.monitor.plist")
  #expect(
    paths.appleMusicPlist.path
      == "/home-for-test/Library/LaunchAgents/local.listensmith.apple-music.plist")
  #expect(
    paths.appleMusicApp.path
      == "/home-for-test/Applications/Listensmith Apple Music.app")
  #expect(
    paths.spotifyPlist.path
      == "/home-for-test/Library/LaunchAgents/local.listensmith.spotify.plist")
  #expect(
    paths.spotifyStatusFile.path
      == "/home-for-test/Library/Application Support/listensmith/spotify/state/status.json")
  #expect(
    paths.podcastsPlist.path
      == "/home-for-test/Library/LaunchAgents/local.listensmith.podcasts.plist")
  #expect(
    paths.podcastsStatusFile.path
      == "/home-for-test/Library/Application Support/listensmith/podcasts/state/status.json")
  #expect(
    paths.podcastsAppBundle.path
      == "/home-for-test/Applications/Listensmith Podcasts.app")
}
