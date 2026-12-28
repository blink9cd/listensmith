import Foundation
import Testing

@testable import PodcastsCore

private func makeConfigTempDir(prefix: String) throws -> URL {
  let dir = FileManager.default.temporaryDirectory
    .appendingPathComponent("\(prefix)-\(UUID().uuidString)", isDirectory: true)
  try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
  return dir
}

@Test func configLoadsDefaultsOptionalFieldsAndDbPath() throws {
  let root = try makeConfigTempDir(prefix: "podcasts-config-defaults")
  defer { try? FileManager.default.removeItem(at: root) }

  let paths = AdapterPaths(home: root)
  #expect(paths.configFile.lastPathComponent == "podcasts.json")
  #expect(paths.watermarkFile.lastPathComponent == "watermark.json")
  #expect(paths.defaultDatabaseFile.lastPathComponent == "MTLibrary.sqlite")

  let defaults = try AdapterConfig.load(from: paths.configFile)
  #expect(defaults.storePort == 47_831)
  #expect(defaults.relayPort == 47_832)
  #expect(defaults.device == nil)
  #expect(defaults.deviceType == nil)
  #expect(defaults.dbPath == nil)
  #expect(defaults.transcriptMode == .lines)
  #expect(defaults.storeSubmitURL.absoluteString == "http://127.0.0.1:47831/1/submit-listens")
  #expect(defaults.relaySubmitURL.absoluteString == "http://127.0.0.1:47832/1/submit-listens")
  #expect(
    defaults.relaySupplementURL.absoluteString == "http://127.0.0.1:47832/1/now-playing-supplement"
  )
  #expect(
    defaults.resolvedDatabaseURL(defaultURL: paths.defaultDatabaseFile) == paths.defaultDatabaseFile
  )

  try FileManager.default.createDirectory(
    at: paths.configFile.deletingLastPathComponent(),
    withIntermediateDirectories: true
  )
  let customJSON = """
    {
      "store_port": 48001,
      "relay_port": 48002,
      "device": "  Desk Mac  ",
      "device_type": "desktop",
      "db_path": "  /tmp/custom-podcasts.sqlite  ",
      "transcript_mode": "  WORDS  "
    }
    """
  try Data(customJSON.utf8).write(to: paths.configFile)
  let custom = try AdapterConfig.load(from: paths.configFile)
  #expect(custom.storePort == 48_001)
  #expect(custom.relayPort == 48_002)
  #expect(custom.device == "Desk Mac")
  #expect(custom.deviceType == "desktop")
  #expect(custom.dbPath == "/tmp/custom-podcasts.sqlite")
  #expect(custom.transcriptMode == .words)
  #expect(
    custom.resolvedDatabaseURL(defaultURL: paths.defaultDatabaseFile).path
      == "/tmp/custom-podcasts.sqlite"
  )

  let encoded = try JSONEncoder().encode(custom)
  let decoded = try JSONDecoder().decode(AdapterConfig.self, from: encoded)
  #expect(decoded == custom)
}

@Test func configDeviceIdentityAndExplicitPaths() throws {
  let root = try makeConfigTempDir(prefix: "podcasts-config-explicit")
  defer { try? FileManager.default.removeItem(at: root) }

  let config = try AdapterConfig(device: "Desk Mac", deviceType: "desktop")
  #expect(config.deviceIdentity == DeviceIdentity(device: "Desk Mac", deviceType: "desktop"))

  let paths = AdapterPaths(
    configFile: root.appendingPathComponent("podcasts.json"),
    tokenFile: root.appendingPathComponent("token"),
    dataDir: root.appendingPathComponent("data")
  )
  #expect(paths.defaultDatabaseFile.lastPathComponent == "MTLibrary.sqlite")
}

@Test func configValidatesErrorsCreatesDirsAndLoadsToken() throws {
  let root = try makeConfigTempDir(prefix: "podcasts-config-validation")
  defer { try? FileManager.default.removeItem(at: root) }

  let paths = AdapterPaths(home: root)
  try FileManager.default.createDirectory(
    at: paths.configFile.deletingLastPathComponent(),
    withIntermediateDirectories: true
  )

  try Data(#"{"store_port": 0}"#.utf8).write(to: paths.configFile)
  #expect(throws: ConfigError.invalidPort(name: "store_port", value: 0)) {
    try AdapterConfig.load(from: paths.configFile)
  }

  try Data(#"{"relay_port": 70000}"#.utf8).write(to: paths.configFile)
  #expect(throws: ConfigError.invalidPort(name: "relay_port", value: 70_000)) {
    try AdapterConfig.load(from: paths.configFile)
  }

  let longDevice = String(repeating: "a", count: AdapterConfig.maxDeviceLength + 1)
  try Data(#"{"device": "\#(longDevice)"}"#.utf8).write(to: paths.configFile)
  #expect(throws: ConfigError.invalidDevice(longDevice)) {
    try AdapterConfig.load(from: paths.configFile)
  }

  #expect(throws: ConfigError.invalidDevice("Desk\nMac")) {
    _ = try AdapterConfig(device: "Desk\nMac")
  }

  try Data(#"{"device_type": "watch"}"#.utf8).write(to: paths.configFile)
  #expect(throws: ConfigError.invalidDeviceType("watch")) {
    try AdapterConfig.load(from: paths.configFile)
  }

  try Data("not-json".utf8).write(to: paths.configFile)
  #expect(throws: ConfigError.invalidConfigJSON) {
    try AdapterConfig.load(from: paths.configFile)
  }

  try paths.ensureDataDirectories()
  for dir in [paths.queueDir, paths.refusedDir, paths.stateDir, paths.logsDir] {
    var isDir: ObjCBool = false
    #expect(FileManager.default.fileExists(atPath: dir.path, isDirectory: &isDir))
    #expect(isDir.boolValue)
  }

  #expect(throws: ConfigError.missingToken) {
    try TokenLoader.load(from: paths.tokenFile)
  }
  try Data("  \n".utf8).write(to: paths.tokenFile)
  #expect(throws: ConfigError.emptyToken) {
    try TokenLoader.load(from: paths.tokenFile)
  }
  try Data("test-token-value\n".utf8).write(to: paths.tokenFile)
  #expect(try TokenLoader.load(from: paths.tokenFile) == "test-token-value")
}

@Test func configParsesTranscriptModeValuesAndRejectsUnknown() throws {
  let root = try makeConfigTempDir(prefix: "podcasts-config-transcript-mode")
  defer { try? FileManager.default.removeItem(at: root) }

  let configFile = root.appendingPathComponent("podcasts.json")
  for (raw, expected) in [
    ("lines", TranscriptMode.lines),
    ("words", TranscriptMode.words),
    ("off", TranscriptMode.off),
    ("   ", TranscriptMode.lines),
  ] {
    try Data(#"{"transcript_mode": "\#(raw)"}"#.utf8).write(to: configFile)
    let loaded = try AdapterConfig.load(from: configFile)
    #expect(loaded.transcriptMode == expected)
  }

  try Data(#"{"transcript_mode": "karaoke"}"#.utf8).write(to: configFile)
  #expect(throws: ConfigError.invalidTranscriptMode("karaoke")) {
    try AdapterConfig.load(from: configFile)
  }
}

@Test func configRefusesSymlinksNonRegularFilesAndOversizedConfigs() throws {
  let root = try makeConfigTempDir(prefix: "podcasts-config-bounded")
  defer { try? FileManager.default.removeItem(at: root) }

  let target = root.appendingPathComponent("real.json")
  try Data(#"{"store_port": 48001}"#.utf8).write(to: target)
  let symlink = root.appendingPathComponent("link.json")
  try FileManager.default.createSymbolicLink(at: symlink, withDestinationURL: target)
  #expect(throws: ConfigError.unreadableConfig) {
    try AdapterConfig.load(from: symlink)
  }

  let dirAsFile = root.appendingPathComponent("dir.json", isDirectory: true)
  try FileManager.default.createDirectory(at: dirAsFile, withIntermediateDirectories: true)
  #expect(throws: ConfigError.unreadableConfig) {
    try AdapterConfig.load(from: dirAsFile)
  }

  let oversized = root.appendingPathComponent("oversized.json")
  let padding = String(repeating: " ", count: AdapterConfig.maxConfigBytes)
  try Data("{\"store_port\": 48001\(padding)}".utf8).write(to: oversized)
  #expect(throws: ConfigError.configTooLarge(maxBytes: AdapterConfig.maxConfigBytes)) {
    try AdapterConfig.load(from: oversized)
  }

  let empty = root.appendingPathComponent("empty.json")
  try Data().write(to: empty)
  #expect(throws: ConfigError.invalidConfigJSON) {
    try AdapterConfig.load(from: empty)
  }
}

@Test func tokenLoaderRefusesSymlinksNonRegularInvalidUtf8AndOversizedFiles() throws {
  let root = try makeConfigTempDir(prefix: "podcasts-token-bounded")
  defer { try? FileManager.default.removeItem(at: root) }

  let realToken = root.appendingPathComponent("real-token")
  try Data("valid-token\n".utf8).write(to: realToken)
  let symlinkToken = root.appendingPathComponent("link-token")
  try FileManager.default.createSymbolicLink(at: symlinkToken, withDestinationURL: realToken)
  #expect(throws: ConfigError.unreadableToken) {
    try TokenLoader.load(from: symlinkToken)
  }

  let dirAsToken = root.appendingPathComponent("dir-token", isDirectory: true)
  try FileManager.default.createDirectory(at: dirAsToken, withIntermediateDirectories: true)
  #expect(throws: ConfigError.unreadableToken) {
    try TokenLoader.load(from: dirAsToken)
  }

  let oversizedToken = root.appendingPathComponent("big-token")
  try Data(repeating: 0x61, count: TokenLoader.maxTokenBytes + 1).write(to: oversizedToken)
  #expect(throws: ConfigError.tokenTooLarge(maxBytes: TokenLoader.maxTokenBytes)) {
    try TokenLoader.load(from: oversizedToken)
  }

  let badUtf8 = root.appendingPathComponent("bad-utf8-token")
  try Data([0xFF, 0xFE, 0xFD]).write(to: badUtf8)
  #expect(throws: ConfigError.unreadableToken) {
    try TokenLoader.load(from: badUtf8)
  }

  let zeroByteToken = root.appendingPathComponent("zero-byte-token")
  try Data().write(to: zeroByteToken)
  #expect(throws: ConfigError.emptyToken) {
    try TokenLoader.load(from: zeroByteToken)
  }
}
