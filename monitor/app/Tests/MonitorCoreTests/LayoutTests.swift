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
  #expect(layout.count == 11)
  #expect(layout["version"] == Layout.version)
  #expect(layout["bundle_id"] == Layout.bundleID)
  #expect(layout["launchd_label"] == Layout.launchdLabel)
  #expect(layout["display_name"] == Layout.displayName)
  #expect(layout["app_name"] == Layout.appName)
  #expect(layout["executable"] == Layout.executable)
  #expect(layout["data_dir"] == Layout.dataDir)
  #expect(layout["settings_file"] == Layout.settingsFile)
  #expect(layout["signing_config"] == Layout.signingConfig)
  #expect(layout["launch_agents_dir"] == Layout.launchAgentsDir)
  #expect(layout["token_file"] == Layout.tokenFile)
}

@Test func everyPathSitsUnderTheGivenHome() {
  let home = URL(fileURLWithPath: "/home-for-test", isDirectory: true)
  let paths = MonitorPaths(home: home)
  let data = "/home-for-test/Library/Application Support/listensmith/monitor"
  #expect(paths.dataDir.path == data)
  #expect(paths.settingsFile.path == "\(data)/settings.json")
  #expect(paths.appBundle.path == "\(data)/Listensmith Monitor.app")
  #expect(paths.signingConfig.path == "/home-for-test/.config/swift_gate/signing.toml")
  #expect(paths.launchAgentsDir.path == "/home-for-test/Library/LaunchAgents")
  #expect(
    paths.launchAgentPlist.path
      == "/home-for-test/Library/LaunchAgents/local.listensmith.monitor.plist")
}
