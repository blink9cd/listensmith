import Foundation
import Testing

@testable import SpotifyCore

private let validHexToken = String(repeating: "a1", count: 32)

private func writePrivateFile(_ data: Data, to url: URL) throws {
  try data.write(to: url)
  try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
}

private func makeTempLayout() throws -> (root: URL, paths: AdapterPaths) {
  let root = FileManager.default.temporaryDirectory
    .appendingPathComponent("spotify-config-tests-\(UUID().uuidString)")
  try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
  return (root, AdapterPaths(home: root))
}

@Test func configLoadsDefaultsAndValidatesPorts() throws {
  let (root, paths) = try makeTempLayout()
  defer { try? FileManager.default.removeItem(at: root) }

  // Missing config file yields default ports.
  let defaults = try AdapterConfig.load(from: paths.configFile)
  #expect(defaults.storePort == 47_831)
  #expect(defaults.relayPort == 47_832)
  #expect(defaults.storeSubmitURL.absoluteString == "http://127.0.0.1:47831/1/submit-listens")
  #expect(defaults.relaySubmitURL.absoluteString == "http://127.0.0.1:47832/1/submit-listens")

  // Valid custom config file.
  try FileManager.default.createDirectory(
    at: paths.configFile.deletingLastPathComponent(),
    withIntermediateDirectories: true
  )
  try Data(#"{"store_port": 48001, "relay_port": 48002}"#.utf8).write(to: paths.configFile)
  let custom = try AdapterConfig.load(from: paths.configFile)
  #expect(custom.storePort == 48_001)
  #expect(custom.relayPort == 48_002)

  // Out-of-bounds, privileged, or colliding ports fail validation.
  try Data(#"{"store_port": 0}"#.utf8).write(to: paths.configFile)
  #expect(throws: ConfigError.invalidPort(name: "store_port", value: 0)) {
    try AdapterConfig.load(from: paths.configFile)
  }

  try Data(#"{"store_port": 80}"#.utf8).write(to: paths.configFile)
  #expect(throws: ConfigError.invalidPort(name: "store_port", value: 80)) {
    try AdapterConfig.load(from: paths.configFile)
  }

  try Data(#"{"relay_port": 70000}"#.utf8).write(to: paths.configFile)
  #expect(throws: ConfigError.invalidPort(name: "relay_port", value: 70_000)) {
    try AdapterConfig.load(from: paths.configFile)
  }

  try Data(#"{"store_port": 48001, "relay_port": 48001}"#.utf8).write(to: paths.configFile)
  #expect(throws: ConfigError.invalidPort(name: "relay_port", value: 48_001)) {
    try AdapterConfig.load(from: paths.configFile)
  }

  try Data(#"{"unexpected_key": 1}"#.utf8).write(to: paths.configFile)
  #expect(throws: ConfigError.unknownKey("unexpected_key")) {
    try AdapterConfig.load(from: paths.configFile)
  }

  // Non-integer or malformed JSON fails cleanly.
  try Data(#"{"store_port": true}"#.utf8).write(to: paths.configFile)
  #expect(throws: ConfigError.invalidConfigJSON) {
    try AdapterConfig.load(from: paths.configFile)
  }
  try Data("not json".utf8).write(to: paths.configFile)
  #expect(throws: ConfigError.invalidConfigJSON) {
    try AdapterConfig.load(from: paths.configFile)
  }
}

@Test func configEnsuresDataDirectoriesAndLoadsToken() throws {
  let (root, paths) = try makeTempLayout()
  defer { try? FileManager.default.removeItem(at: root) }

  // ensureDataDirectories creates queue, refused, state, logs.
  try paths.ensureDataDirectories()
  for dir in [paths.queueDir, paths.refusedDir, paths.stateDir, paths.logsDir] {
    var isDir: ObjCBool = false
    #expect(FileManager.default.fileExists(atPath: dir.path, isDirectory: &isDir))
    #expect(isDir.boolValue)
  }

  // Missing, empty, and valid tokens.
  #expect(throws: ConfigError.missingToken) {
    try TokenLoader.load(from: paths.tokenFile)
  }
  try FileManager.default.createDirectory(
    at: paths.tokenFile.deletingLastPathComponent(),
    withIntermediateDirectories: true
  )
  try writePrivateFile(Data("   \n".utf8), to: paths.tokenFile)
  #expect(throws: ConfigError.emptyToken) {
    try TokenLoader.load(from: paths.tokenFile)
  }
  try writePrivateFile(Data("\(validHexToken)\n".utf8), to: paths.tokenFile)
  #expect(try TokenLoader.load(from: paths.tokenFile) == validHexToken)
  try writePrivateFile(Data(validHexToken.utf8), to: paths.tokenFile)
  #expect(try TokenLoader.load(from: paths.tokenFile) == validHexToken)
}

@Test func statusStoreWritesSnakeCaseJsonAtomically() throws {
  let (root, paths) = try makeTempLayout()
  defer { try? FileManager.default.removeItem(at: root) }

  let store = StatusStore(statusFile: paths.statusFile)
  let status = AdapterStatus(
    running: true,
    automationState: .denied,
    spotifyRunning: true,
    queueDepth: 3,
    refusedCount: 1,
    droppedNotices: 2,
    lastStoreOkAt: 1_735_000_100.0,
    lastRelayOkAt: 1_735_000_200.0,
    lastError: "store unavailable",
    updatedAt: 1_735_000_300.0
  )
  try store.write(status)

  let raw = try Data(contentsOf: paths.statusFile)
  let json = try #require(try JSONSerialization.jsonObject(with: raw) as? [String: Any])
  #expect(json["running"] as? Bool == true)
  #expect(json["automation_state"] as? String == "denied")
  #expect(json["spotify_running"] as? Bool == true)
  #expect(json["queue_depth"] as? Int == 3)
  #expect(json["refused_count"] as? Int == 1)
  #expect(json["dropped_notices"] as? Int == 2)
  #expect(json["last_store_ok_at"] as? Double == 1_735_000_100.0)
  #expect(json["last_relay_ok_at"] as? Double == 1_735_000_200.0)
  #expect(json["last_error"] as? String == "store unavailable")
  #expect(json["updated_at"] as? Double == 1_735_000_300.0)

  #expect(try store.read() == status)

  // Refuses symlinks, directories, and oversized files on read.
  let link = root.appendingPathComponent("status-link.json")
  try FileManager.default.createSymbolicLink(at: link, withDestinationURL: paths.statusFile)
  #expect(throws: (any Error).self) { try StatusStore(statusFile: link).read() }
  #expect(throws: (any Error).self) { try StatusStore(statusFile: root).read() }
  let big = root.appendingPathComponent("status-big.json")
  try Data(repeating: 0x20, count: StatusStore.maxStatusBytes + 1).write(to: big)
  #expect(throws: (any Error).self) { try StatusStore(statusFile: big).read() }

  let queue = QueueStore(queueDir: paths.queueDir, refusedDir: paths.refusedDir)
  #expect(throws: (any Error).self) { try queue.read(link) }
  #expect(throws: (any Error).self) { try queue.read(root) }
  let empty = root.appendingPathComponent("empty.json")
  try Data().write(to: empty)
  #expect(try queue.read(empty) == Data())
}

@Test func configParsesAndValidatesOptionalDeviceFields() throws {
  let (root, paths) = try makeTempLayout()
  defer { try? FileManager.default.removeItem(at: root) }

  // Defaults omit device and deviceType.
  let defaults = try AdapterConfig.load(from: paths.configFile)
  #expect(defaults.device == nil)
  #expect(defaults.deviceType == nil)

  try FileManager.default.createDirectory(
    at: paths.configFile.deletingLastPathComponent(),
    withIntermediateDirectories: true
  )

  // Valid trimmed device and all five controlled device_type values.
  for deviceType in ["desktop", "laptop", "phone", "tablet", "other"] {
    let json = #"{"device": "  Studio Mac  ", "device_type": "\#(deviceType)"}"#
    try Data(json.utf8).write(to: paths.configFile)
    let loaded = try AdapterConfig.load(from: paths.configFile)
    #expect(loaded.device == "Studio Mac")
    #expect(loaded.deviceType == deviceType)
  }

  // Empty or whitespace-only values normalize to nil.
  try Data(#"{"device": "   ", "device_type": ""}"#.utf8).write(to: paths.configFile)
  let blank = try AdapterConfig.load(from: paths.configFile)
  #expect(blank.device == nil)
  #expect(blank.deviceType == nil)

  // Over-length (>64 chars) or multiline device is rejected cleanly.
  let tooLong = String(repeating: "a", count: 65)
  try Data(#"{"device": "\#(tooLong)"}"#.utf8).write(to: paths.configFile)
  #expect(throws: ConfigError.invalidDevice(tooLong)) {
    try AdapterConfig.load(from: paths.configFile)
  }

  try Data(#"{"device": "line1\nline2"}"#.utf8).write(to: paths.configFile)
  #expect(throws: ConfigError.invalidDevice("line1\nline2")) {
    try AdapterConfig.load(from: paths.configFile)
  }

  // Unknown device_type is rejected cleanly.
  try Data(#"{"device_type": "smartwatch"}"#.utf8).write(to: paths.configFile)
  #expect(throws: ConfigError.invalidDeviceType("smartwatch")) {
    try AdapterConfig.load(from: paths.configFile)
  }
}

@Test func configRefusesSymlinksNonRegularFilesAndOversizedConfigs() throws {
  let (root, _) = try makeTempLayout()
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
  let (root, _) = try makeTempLayout()
  defer { try? FileManager.default.removeItem(at: root) }

  let realToken = root.appendingPathComponent("real-token")
  try writePrivateFile(Data("\(validHexToken)\n".utf8), to: realToken)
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

  let openPermsToken = root.appendingPathComponent("open-token")
  try Data("\(validHexToken)\n".utf8).write(to: openPermsToken)
  try FileManager.default.setAttributes(
    [.posixPermissions: 0o644], ofItemAtPath: openPermsToken.path)
  #expect(throws: ConfigError.insecureToken) {
    try TokenLoader.load(from: openPermsToken)
  }

  let badHexToken = root.appendingPathComponent("bad-hex-token")
  for bad in [
    "short", String(repeating: "A", count: 64), "\(validHexToken)\n\n", " \(validHexToken)",
  ] {
    try writePrivateFile(Data(bad.utf8), to: badHexToken)
    #expect(throws: ConfigError.malformedToken) {
      try TokenLoader.load(from: badHexToken)
    }
  }

  let oversizedToken = root.appendingPathComponent("big-token")
  try writePrivateFile(
    Data(repeating: 0x61, count: TokenLoader.maxTokenBytes + 1),
    to: oversizedToken
  )
  #expect(throws: ConfigError.tokenTooLarge(maxBytes: TokenLoader.maxTokenBytes)) {
    try TokenLoader.load(from: oversizedToken)
  }

  let badUtf8 = root.appendingPathComponent("bad-utf8-token")
  try writePrivateFile(Data([0xFF, 0xFE, 0xFD]), to: badUtf8)
  #expect(throws: ConfigError.unreadableToken) {
    try TokenLoader.load(from: badUtf8)
  }

  let zeroByteToken = root.appendingPathComponent("zero-byte-token")
  try writePrivateFile(Data(), to: zeroByteToken)
  #expect(throws: ConfigError.emptyToken) {
    try TokenLoader.load(from: zeroByteToken)
  }
}

@Test func instanceLockAcquiresRefusesSecondHolderAndRefusesSymlink() throws {
  let (root, paths) = try makeTempLayout()
  defer { try? FileManager.default.removeItem(at: root) }

  guard case .acquired(let first) = InstanceLock.acquire(at: paths.lockFile) else {
    Issue.record("expected initial lock acquisition to succeed")
    return
  }
  withExtendedLifetime(first) {
    guard case .held = InstanceLock.acquire(at: paths.lockFile) else {
      Issue.record("expected second lock acquisition to report .held")
      return
    }
  }

  let linkLock = paths.stateDir.appendingPathComponent("link.lock")
  try FileManager.default.createSymbolicLink(at: linkLock, withDestinationURL: paths.lockFile)
  guard case .unopenable = InstanceLock.acquire(at: linkLock) else {
    Issue.record("expected symlink lock acquisition to report .unopenable")
    return
  }

  // Group-accessible lock file is refused.
  let openLock = paths.stateDir.appendingPathComponent("group-readable.lock")
  try Data().write(to: openLock)
  try FileManager.default.setAttributes([.posixPermissions: 0o644], ofItemAtPath: openLock.path)
  guard case .unopenable = InstanceLock.acquire(at: openLock) else {
    Issue.record("expected group-readable lock file to report .unopenable")
    return
  }

  // Group-accessible parent directory and symlinked dataDir are refused.
  let openDir = root.appendingPathComponent("open-dir", isDirectory: true)
  try FileManager.default.createDirectory(at: openDir, withIntermediateDirectories: true)
  try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: openDir.path)
  guard case .unopenable = InstanceLock.acquire(at: openDir.appendingPathComponent("adapter.lock"))
  else {
    Issue.record("expected group-accessible parent dir to report .unopenable")
    return
  }

  let symlinkedDataDir = root.appendingPathComponent("data-link")
  try FileManager.default.createSymbolicLink(at: symlinkedDataDir, withDestinationURL: openDir)
  let badPaths = AdapterPaths(
    configFile: paths.configFile,
    tokenFile: paths.tokenFile,
    dataDir: symlinkedDataDir
  )
  #expect(throws: (any Error).self) {
    try badPaths.ensureDataDirectories()
  }
}
